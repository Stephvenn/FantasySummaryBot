"""Posts to a Discord channel through a webhook (no bot or hosting needed).

Rate limits: Discord allows ~5 requests / 2s per webhook and ~30 messages / minute
per channel. We pace at >=2.5s per message, honor the X-RateLimit headers, and
back off on 429s.

Security: the webhook URL *is* the credential (anyone with it can post), so it
is never included in errors or logs.
"""

from __future__ import annotations

import re
import time

import requests

LIMIT = 2000  # Discord's max characters per message
MAX_MESSAGES = 8  # hard cap per report so a runaway AI response can't flood the channel
MIN_INTERVAL = 2.5  # seconds between messages => at most 24/min, under the 30/min channel limit
_last_post = 0.0  # pacing is global so back-to-back leagues/backfill posts share it
WEBHOOK_RE = re.compile(r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+$")


class DiscordError(RuntimeError):
    pass


def split_message(text: str, limit: int = LIMIT) -> list[str]:
    """Split on paragraph, then line, then hard boundaries so each chunk fits."""
    chunks: list[str] = []
    current = ""
    for para in text.split("\n\n"):
        piece = para if not current else "\n\n" + para
        if len(current) + len(piece) <= limit:
            current += piece
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(para) <= limit:
            current = para
            continue
        for line in para.split("\n"):
            piece = line if not current else "\n" + line
            if len(current) + len(piece) <= limit:
                current += piece
                continue
            if current:
                chunks.append(current)
            while len(line) > limit:
                chunks.append(line[:limit])
                line = line[limit:]
            current = line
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
    global _last_post
    webhook_url = webhook_url.strip()
    validate_webhook(webhook_url)
    chunks = split_message(text)
    if len(chunks) > MAX_MESSAGES:
        chunks = chunks[:MAX_MESSAGES]
        chunks[-1] = chunks[-1][: LIMIT - 40] + "\n\n*(post truncated)*"

    for i, chunk in enumerate(chunks):
        wait = _last_post + MIN_INTERVAL - time.monotonic()
        if wait > 0:
            sleep(wait)
        _last_post = time.monotonic()
        # allowed_mentions: no @everyone/@here/user/role pings, whatever the AI or team names contain.
        payload = {"content": chunk, "allowed_mentions": {"parse": []}}
        if username:
            payload["username"] = username[:80]
        if avatar_url:
            payload["avatar_url"] = avatar_url
        for attempt in range(5):
            try:
                r = requests.post(webhook_url, json=payload, timeout=30)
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
