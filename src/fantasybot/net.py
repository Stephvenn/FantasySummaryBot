"""Shared plumbing for every outside service: pacing, retries, per-run call budgets and a disk cache.

Every network call in the bot (Sleeper, ESPN, Gemini, Discord) goes through
`client(name)` or `budget`, so limits are enforced in one place and each run
ends with a usage summary.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "FantasySummaryBot (+https://github.com/Stephvenn/FantasySummaryBot)"

# Seconds between calls, and max calls per run. Overridable via `limits:` in config.yaml.
DEFAULT_LIMITS: dict[str, dict[str, float]] = {
    "sleeper": {"min_interval": 0.1, "max_calls": 300},  # Sleeper allows 1000/min
    "espn": {"min_interval": 1.0, "max_calls": 150},  # unpublished; be polite
    "gemini": {"min_interval": 10.0, "max_calls": 25},  # free tier: a few/min, capped per day
    "claude": {"min_interval": 5.0, "max_calls": 60},  # Claude Code on your subscription; counts toward plan limits
    "discord": {"min_interval": 2.5, "max_calls": 60},  # 30 msgs/min per channel
    "fantasycalc": {"min_interval": 2.0, "max_calls": 10},  # dynasty values; one call per format per day
    "nflverse": {"min_interval": 0.5, "max_calls": 80},  # player model data (GitHub release files); past seasons cached forever
}


SECRET_ENV_PREFIXES = ("DISCORD_WEBHOOK", "ESPN_S2", "ESPN_SWID", "GEMINI_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")


def redact(text: str) -> str:
    """Scrub every configured secret from text before it's printed or raised."""
    for key, value in os.environ.items():
        if key.startswith(SECRET_ENV_PREFIXES) and len(value) >= 8:
            text = text.replace(value, "***")
    return text


def env_without_secrets(keep: tuple[str, ...] = ()) -> dict[str, str]:
    """A copy of the environment for child processes, minus every secret not in `keep`."""
    return {k: v for k, v in os.environ.items() if k in keep or not k.startswith(SECRET_ENV_PREFIXES)}


class BudgetExceeded(RuntimeError):
    pass


class Throttle:
    """Guarantees at least `min_interval` seconds between calls (thread-safe)."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last = float("-inf")
        self._lock = threading.Lock()

    def wait(self, sleep: Callable[[float], Any] = time.sleep) -> None:
        with self._lock:
            delay = self._last + self.min_interval - time.monotonic()
            if delay > 0:
                sleep(delay)
            self._last = time.monotonic()


class Budget:
    """Counts calls per service for this run and refuses to exceed the configured cap."""

    def __init__(self, limits: dict[str, dict[str, float]] | None = None):
        self.configure(limits or {})

    def configure(self, overrides: dict[str, dict[str, float]]) -> None:
        self.limits = {k: {**v, **overrides.get(k, {})} for k, v in DEFAULT_LIMITS.items()}
        self.throttles = {k: Throttle(v["min_interval"]) for k, v in self.limits.items()}
        self.used: Counter[str] = Counter()
        self.cache_hits: Counter[str] = Counter()

    def new_run(self) -> None:
        """Start counting afresh (a long-running process, like the chat, counts per message). Throttles carry on."""
        self.used.clear()
        self.cache_hits.clear()

    def spend(self, service: str, sleep: Callable[[float], Any] = time.sleep) -> None:
        cap = self.limits[service]["max_calls"]
        if self.used[service] >= cap:
            raise BudgetExceeded(f"{service}: hit the per-run limit of {int(cap)} calls (raise limits.{service}.max_calls in config.yaml)")
        self.throttles[service].wait(sleep)
        self.used[service] += 1

    def summary(self) -> str:
        parts = []
        for k in DEFAULT_LIMITS:
            if self.used[k] or self.cache_hits[k]:
                hits = f", {self.cache_hits[k]} from cache" if self.cache_hits[k] else ""
                parts.append(f"{k} {self.used[k]}/{int(self.limits[k]['max_calls'])}{hits}")
        return "API usage this run: " + (", ".join(parts) or "none")


budget = Budget()


class ServiceClient:
    """A requests session for one service: throttled, budgeted, retried on 429/5xx."""

    def __init__(self, service: str):
        self.service = service
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        retry = Retry(
            total=4,
            backoff_factor=2,  # 2s, 4s, 8s...
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET",),  # never auto-retry POSTs (could double-post)
            respect_retry_after_header=True,
        )
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def get(self, url: str, **kwargs) -> requests.Response:
        budget.spend(self.service)
        kwargs.setdefault("timeout", 30)
        return self.session.get(url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        budget.spend(self.service)
        kwargs.setdefault("timeout", 30)
        return self.session.post(url, **kwargs)

    def get_json(self, url: str) -> Any:
        r = self.get(url)
        r.raise_for_status()
        return r.json()


_clients: dict[str, ServiceClient] = {}


def client(service: str) -> ServiceClient:
    if service not in _clients:
        _clients[service] = ServiceClient(service)
    return _clients[service]


def write_json_atomic(path: Path, obj: Any, **dump_kwargs) -> None:
    """Write via a temp file + rename, so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, **dump_kwargs))
    tmp.replace(path)


DAILY = 20 * 3600  # max_age for data refetched about once a day (Sleeper asks that its players list be fetched at most daily)


class DiskCache:
    """JSON file cache. Entries remember when they were saved; `max_age=None` means forever."""

    def __init__(self, root: str | Path = ".cache"):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_.-]+", "_", key)[:80]
        return self.root / f"{safe}-{hashlib.sha1(key.encode()).hexdigest()[:8]}.json"

    def get(self, key: str, max_age: float | None = None) -> Any:
        try:
            entry = json.loads(self._path(key).read_text())
        except (OSError, ValueError):
            return None
        if max_age is not None and time.time() - entry.get("saved_at", 0) > max_age:
            return None
        return entry.get("value")

    def put(self, key: str, value: Any) -> None:
        write_json_atomic(self._path(key), {"saved_at": time.time(), "value": value})

    def get_or_fetch(self, key: str, fetch: Callable[[], Any], max_age: float | None = None, service: str = "") -> Any:
        value = self.get(key, max_age)
        if value is not None:
            if service:
                budget.cache_hits[service] += 1
            return value
        value = fetch()
        self.put(key, value)
        return value
