"""Writes the post with Google Gemini (free tier: https://aistudio.google.com/apikey).

Rate limits: the free tier allows only a handful of requests per minute and a daily
cap. Pacing and the per-run cap come from net.budget ("gemini"); 429s wait out the
per-minute window, and a used-up daily quota fails fast so the next writer is tried.
"""

from __future__ import annotations

import os
import time

from ..net import budget
from .common import WriterError, redact

DEFAULT_MODEL = "gemini-flash-latest"
RATE_LIMIT_WAIT = 65.0  # a 429 means this minute's quota is gone; wait for the next window


def available() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


def write(system: str, user: str, model: str, temperature: float = 0.9, sleep=time.sleep, client=None) -> str:
    from google import genai
    from google.genai import errors, types

    client = client or genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(timeout=120_000))
    config = types.GenerateContentConfig(
        system_instruction=system,
        temperature=temperature,
        max_output_tokens=8192,  # generous (thinking models spend some of this) but bounded
    )
    last_err = "unknown error"
    for attempt in range(3):
        budget.spend("gemini", sleep)  # raises net.BudgetExceeded at the per-run cap
        try:
            resp = client.models.generate_content(model=model, contents=user, config=config)
            if resp.text and resp.text.strip():
                return resp.text.strip()
            last_err = "empty response"
        except errors.APIError as e:
            last_err = f"HTTP {e.code}: {e.message}"
            if e.code == 429:
                if "day" in str(e).lower():  # daily quota: retrying today won't help
                    break
                sleep(RATE_LIMIT_WAIT)
                continue
            if e.code in (400, 401, 403, 404):  # bad key/model/request: retrying won't help
                break
        except Exception as e:  # network errors, timeouts
            last_err = f"{type(e).__name__}: {e}"
        sleep(5 * (attempt + 1))
    raise WriterError(redact(f"Gemini failed: {last_err}"))
