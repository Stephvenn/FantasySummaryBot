"""AI writers by config name."""

from __future__ import annotations

from . import claude_code, gemini

WRITERS = {"claude": claude_code, "gemini": gemini}
