"""Posts to a Discord channel through a webhook (no bot or hosting needed).

Rate limits: Discord allows ~5 requests / 2s per webhook and ~30 messages / minute
per channel. Pacing and the per-run cap come from net.client("discord"); on top of
that we honor the X-RateLimit headers and back off on 429s.

Security: the webhook URL *is* the credential (anyone with it can post), so it
is never included in errors or logs.
"""

from __future__ import annotations

import re
import time

import requests

from ..net import client

LIMIT = 2000  # Discord's max characters per message
MAX_MESSAGES = 8  # hard cap per report so a runaway AI response can't flood the channel
WEBHOOK_RE = re.compile(r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+$")


class DiscordError(RuntimeError):
    pass


def split_message(text: str, limit: int = LIMIT, seps: tuple[str, ...] = ("\n\n", "\n")) -> list[str]:
    """Pack text into chunks <= limit, splitting on paragraphs, then lines, then hard cuts."""
    if len(text) <= limit:
        return [text]
    if not seps:
        return [text[i : i + limit] for i in range(0, len(text), limit)]
    sep, finer = seps[0], seps[1:]
    chunks: list[str] = []
    current = ""
    for part in text.split(sep):
        candidate = f"{current}{sep}{part}" if current else part
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        pieces = split_message(part, limit, finer)  # part alone may still be too long
        chunks += pieces[:-1]
        current = pieces[-1]
    if current:
        chunks.append(current)
    return chunks


def validate_webhook(url: str) -> None:
    """Only ever send league data to Discord itself."""
    if not WEBHOOK_RE.match(url.strip()):
        raise DiscordError("webhook URL doesn't look like a Discord webhook (https://discord.com/api/webhooks/<id>/<token>)")


def _retry_after(r: requests.Response) -> float:
    try:
        return float(r.json().get("retry_after", 1))
    except ValueError:  # Cloudflare-level 429s come back as HTML
        return float(r.headers.get("Retry-After", 5))


def post_to_discord(
    webhook_url: str,
    text: str,
    username: str | None = None,
    avatar_url: str | None = None,
    sleep=time.sleep,
) -> None:
    webhook_url = webhook_url.strip()
    validate_webhook(webhook_url)
    chunks = split_message(text)
    if len(chunks) > MAX_MESSAGES:
        chunks = chunks[:MAX_MESSAGES]
        chunks[-1] = chunks[-1][: LIMIT - 40] + "\n\n*(post truncated)*"

    for i, chunk in enumerate(chunks):
        # allowed_mentions: no @everyone/@here/user/role pings, whatever the AI or team names contain.
        payload = {"content": chunk, "allowed_mentions": {"parse": []}}
        if username:
            payload["username"] = username[:80]
        if avatar_url:
            payload["avatar_url"] = avatar_url
        for attempt in range(5):
            try:
                r = client("discord").post(webhook_url, json=payload)
            except requests.RequestException as e:
                # The exception text includes the URL (and token); report only the type.
                if attempt == 4:
                    raise DiscordError(f"network error posting to Discord: {type(e).__name__}") from None
                sleep(2**attempt)
                continue
            if r.status_code == 429:
                sleep(min(_retry_after(r), 60) + 0.5)
                continue
            if r.status_code >= 500:
                sleep(2**attempt)
                continue
            if r.status_code >= 400:
                raise DiscordError(f"Discord rejected the post: HTTP {r.status_code} (check the webhook still exists)")
            # Proactively wait out the bucket if we've used it up.
            if r.headers.get("X-RateLimit-Remaining") == "0":
                sleep(float(r.headers.get("X-RateLimit-Reset-After", 1)))
            break
        else:
            raise DiscordError(f"gave up posting message {i + 1}/{len(chunks)} after repeated rate limits/errors")
