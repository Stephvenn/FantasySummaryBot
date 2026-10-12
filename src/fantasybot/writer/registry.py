"""AI writers by config name. Each module provides available(), write(system, user, model, temperature) and DEFAULT_MODEL."""

from __future__ import annotations

from . import claude_code, gemini

WRITERS = {"claude": claude_code, "gemini": gemini}
