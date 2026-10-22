# Product

## What it is

A personal fantasy-sports assistant. One person (the owner) manages leagues on ESPN and Sleeper and runs this app on their own computer, served from 127.0.0.1. It shows rankings, rosters, standings and odds, analyses trades, plans drafts, runs a live draft board for non-NFL leagues, and has a chat that can read league data (never write to it).

## Users and moments

One user. They open it during live moments: a draft clock ticking, a trade offer in their inbox, a lineup deadline. Attention is split with another window (the draft room, ESPN, Sleeper). Sessions are short and urgent, or long and exploratory (a rankings deep dive before a trade).

## Mode

Operate. Dashboards, tables and tools. Scanability, consistency, native expectations and precision outrank expression.

## What matters

- Fast scanning of dense data: rankings, rosters, odds, ADP and value gaps.
- Trust in the numbers: every figure is labeled, aligned and sourced (model vs market); nothing is rounded or decorated into ambiguity.
- Zero friction: no setup, no modals for ordinary tasks, state that survives refresh, clear recovery when the server restarted or a request failed.
- Draft board focal point: who is on the clock and how many picks until the owner's pick. Everything else is secondary to that sentence.
- Dashboard focal point: the table being worked with, with its filters directly above it.

## Design brief (owner's words)

"Looks nice, not vibe coded and similar to the Apple design language."

Interpretation: restrained, precise, typographic, native-feeling. System font stack (SF on Mac), tabular numerals, a single accent, hairlines instead of shadows, generous but efficient spacing, real light and dark mode, translucent sticky bars used sparingly, accessible contrast and focus states, reduced motion respected.

## Anti-references

Generic AI-dashboard tells: gradient text, nested cards, glassmorphism everywhere, emoji as icons, side-stripe borders, hero-metric tiles, neon-on-black, decorative motion.

## Constraints

- Single-file HTML pages with inline CSS and JS, served by a stdlib Python server; strict CSP (no external fonts, scripts, images or CDNs; inline SVG and CSS only).
- Server placeholders `__TOKEN__` and `__LEAGUES__` must stay literal.
- Usable at 375px, 768px and 1280px+; tables scroll inside their own container.
- Team names can be very long or contain apostrophes and emoji; truncate with a title, never break the layout.
