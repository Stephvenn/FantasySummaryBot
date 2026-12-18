"""Posts to a Discord channel through a webhook (no bot or hosting needed)."""

from __future__ import annotations

import re
import time
from typing import Callable

import requests
from urllib3.exceptions import MaxRetryError

from ..net import client

LIMIT = 2000  # Discord's max characters per message
MAX_MESSAGES = 8
API = "https://discord.com/api/v10"
WEBHOOK_RE = re.compile(r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+$")


class DiscordError(RuntimeError):
    pass


FENCE = "```"


def _size(text: str) -> int:
    """A message's length as Discord may count it: in UTF-16 units, where an emoji can count as two. Never under the
    character count, so a chunk that fits by this measure fits either way."""
    return len(text.encode("utf-16-le")) // 2


def _units(text: str) -> list[str]:
    """The paragraphs a message may be split between: a code block (blank lines and all) is one unit, and a heading stays
    with the paragraph or table under it."""
    units: list[str] = []
    for part in text.split("\n\n"):
        last = units[-1] if units else ""
        if units and (last.count(FENCE) % 2 or (last.lstrip().startswith("#") and "\n" not in last.strip())):
            units[-1] = f"{last}\n\n{part}"
        else:
            units.append(part)
    return units


def _split_lines(text: str, limit: int) -> list[str]:
    """One unit too long for a message, cut between lines. A code block cut in two is closed and reopened, so each message
    renders on its own."""
    step = limit // 2 - 8  # a line longer than a message is cut so each piece fits even if every character counts as two
    lines = [line[i : i + step] for line in text.split("\n") for i in range(0, max(len(line), 1), step)]
    chunks: list[str] = []
    current, inside = "", False
    for line in lines:
        after = inside != line.lstrip().startswith(FENCE)
        candidate = f"{current}\n{line}" if current else line
        if _size(candidate) + (len(FENCE) + 1 if after else 0) > limit and current:
            chunks.append(current + (f"\n{FENCE}" if inside else ""))
            candidate = f"{FENCE}\n{line}" if inside else line
        current, inside = candidate, after
    return chunks + [current]


def split_message(text: str, limit: int = LIMIT) -> list[str]:
    """Pack text into chunks <= limit, splitting between paragraphs, never inside a code block or right after a heading."""
    if _size(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for unit in _units(text):
        candidate = f"{current}\n\n{unit}" if current else unit
        if _size(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        pieces = [unit] if _size(unit) <= limit else _split_lines(unit, limit)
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


def _never_sent(e: requests.RequestException) -> bool:
    """Whether the post certainly never reached Discord, so sending it again can't double-post."""
    # requests raises ConnectionError for a connection dropped after the body went out too; only urllib3 giving up
    # on opening the connection (MaxRetryError on a POST) means nothing was sent.
    return isinstance(e, requests.ConnectionError) and bool(e.args) and isinstance(e.args[0], MaxRetryError)


def messages_for(text: str) -> list[str]:
    """The messages `text` goes out as: split to fit, and cut with a note past the cap."""
    chunks = split_message(text)
    if len(chunks) > MAX_MESSAGES:
        chunks = chunks[:MAX_MESSAGES]
        last = chunks[-1][:-40] if _size(chunks[-1]) > LIMIT - 40 else chunks[-1]
        chunks[-1] = last + (f"\n{FENCE}" if last.count(FENCE) % 2 else "") + "\n\n*(post truncated)*"
    return chunks


def post_to_discord(
    webhook_url: str,
    text: str,
    username: str | None = None,
    avatar_url: str | None = None,
    sleep=time.sleep,
    start: int = 0,
    on_sent: Callable[[int, dict], None] | None = None,
) -> None:
    """Send `text` as one or more messages from message `start` on, calling `on_sent(n, message)` once the first n have
    gone out, with the message's `id` and `channel_id` (empty if Discord sent none back)."""
    webhook_url = webhook_url.strip()
    validate_webhook(webhook_url)
    chunks = messages_for(text)

    for i, chunk in enumerate(chunks[start:], start):
        # ?wait=true makes Discord answer with the posted message instead of an empty 204.
        r = _send(f"{webhook_url}?wait=true", {"content": chunk}, username, avatar_url, f"message {i + 1}/{len(chunks)}", sleep)
        if on_sent:
            on_sent(i + 1, _posted(r))


def _posted(r: requests.Response) -> dict:
    try:
        body = r.json()
        return {"id": str(body["id"]), "channel_id": str(body["channel_id"])}
    except (ValueError, KeyError, TypeError):
        return {}


def _send(webhook_url: str, payload: dict, username: str | None, avatar_url: str | None, what: str, sleep=time.sleep) -> requests.Response:
    # allowed_mentions: no @everyone/@here/user/role pings, whatever the AI or team names contain.
    payload = {**payload, "allowed_mentions": {"parse": []}}
    if username:
        payload["username"] = username[:80]
    if avatar_url:
        payload["avatar_url"] = avatar_url
    for attempt in range(5):
        try:
            r = client("discord").post(webhook_url, json=payload)
        except requests.RequestException as e:
            # The exception text includes the URL (and token); report only the type.
            if attempt == 4 or not _never_sent(e):
                raise DiscordError(f"network error posting to Discord: {type(e).__name__}") from None
            sleep(2**attempt)
            continue
        if r.status_code == 429:
            sleep(min(_retry_after(r), 60) + 0.5)
            continue
        if r.status_code >= 500:
            # Discord may have posted it before failing, so sending it again could post it twice.
            raise DiscordError(f"Discord had a server error on {what}: HTTP {r.status_code}; not resending it")
        if r.status_code >= 400:
            raise DiscordError(f"Discord rejected the post: HTTP {r.status_code} (check the webhook still exists)")
        if r.headers.get("X-RateLimit-Remaining") == "0":
            sleep(float(r.headers.get("X-RateLimit-Reset-After", 1)))
        return r
    raise DiscordError(f"gave up posting {what} after repeated rate limits/errors")


def post_poll(webhook_url: str, question: str, answers: list[str], hours: int, username: str | None = None,
              avatar_url: str | None = None, sleep=time.sleep) -> dict:
    """Post a one-choice poll and return where it went: channel and message ids, and each answer's id in order."""
    webhook_url = webhook_url.strip()
    validate_webhook(webhook_url)
    poll = {"question": {"text": question[:300]}, "answers": [{"poll_media": {"text": a}} for a in answers],
            "duration": hours, "allow_multiselect": False}
    m = _send(f"{webhook_url}?wait=true", {"poll": poll}, username, avatar_url, "a poll", sleep).json()
    return {"channel_id": m["channel_id"], "message_id": m["id"], "answer_ids": [a["answer_id"] for a in m["poll"]["answers"]]}


def bot_id(token: str) -> str:
    r = client("discord").get(f"{API}/users/@me", headers={"Authorization": f"Bot {token}"})
    if r.status_code >= 400:
        raise DiscordError(f"Discord refused the bot token: HTTP {r.status_code}")
    return r.json()["id"]


def channel_messages(token: str, channel_id: str, after: int) -> list[dict]:
    """Every message in a channel after the given message id (needs a bot that can read the channel)."""
    out: list[dict] = []
    while True:
        r = client("discord").get(f"{API}/channels/{channel_id}/messages", headers={"Authorization": f"Bot {token}"},
                                  params={"limit": 100, "after": after})
        if r.status_code >= 400:
            raise DiscordError(f"Discord refused the channel's messages: HTTP {r.status_code}")
        page = r.json()
        out += page
        if len(page) < 100:
            return out
        after = max(int(m["id"]) for m in page)


def poll_votes(token: str, channel_id: str, message_id: str, answer_ids: list[int]) -> dict[int, list[str]]:
    """The Discord user ids that picked each answer (needs a bot that can read the channel); ids survive a rename."""
    out: dict[int, list[str]] = {}
    for answer_id in answer_ids:
        users: list[str] = []
        after = None
        while True:
            r = client("discord").get(f"{API}/channels/{channel_id}/polls/{message_id}/answers/{answer_id}",
                                      headers={"Authorization": f"Bot {token}"}, params={"limit": 100, **({"after": after} if after else {})})
            if r.status_code >= 400:
                raise DiscordError(f"Discord refused the poll votes: HTTP {r.status_code} (is the bot in the server, with Read Message History?)")
            page = r.json().get("users") or []
            users += [u["id"] for u in page]
            if len(page) < 100:
                break
            after = page[-1]["id"]
        out[answer_id] = users
    return out


def reaction_count(token: str, channel_id: str, message_id: str) -> int:
    """How many reactions a message has in all, summed over its emoji (needs a bot that can read the channel)."""
    r = client("discord").get(f"{API}/channels/{channel_id}/messages/{message_id}", headers={"Authorization": f"Bot {token}"})
    if r.status_code >= 400:
        raise DiscordError(f"Discord refused the message's reactions: HTTP {r.status_code} (is the bot in the server, with Read Message History?)")
    return sum(int(x.get("count", 0)) for x in r.json().get("reactions") or [])
