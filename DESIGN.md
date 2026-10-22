# Design System

Derived from the three local pages (`dashboard.html`, `board.html`, `page.html`). The token block is copied verbatim into each file (single-file pages, no shared stylesheet).

## Overview

Quiet, native-feeling, Apple-adjacent. Mode: Operate. One accent blue, hairlines instead of shadows, one level of surface, SF system type with tabular numerals, real light and dark themes via `prefers-color-scheme`. The only translucent element is the sticky top bar (and the mobile tab bar). No external assets (CSP): system fonts, inline SVG, CSS only.

## Colors (light / dark)

| Token | Light | Dark | Use |
|---|---|---|---|
| bg | #f5f5f7 | #000000 | page canvas |
| surface | #ffffff | #1c1c1e | tables, lists, forms, dialogs |
| ink | #1d1d1f | #f5f5f7 | primary text |
| ink-2 | #5f5f66 | #a1a1a6 | secondary text, labels (>= 5:1) |
| ink-3 | #6e6e73 | #8e8e93 | placeholders, rank numbers, struck rows (>= 4.5:1) |
| line | rgba(0,0,0,.10) | rgba(255,255,255,.12) | hairlines |
| line-strong | rgba(0,0,0,.18) | rgba(255,255,255,.22) | table header rule, sticky-column edge |
| fill | rgba(120,120,128,.12) | rgba(120,120,128,.24) | controls, tags; hover .20 / .36 |
| accent | #0066cc | #3d9bff | links, sort arrow, focus ring, flag text |
| accent-fill | #0071e3 | #0a6ee0 | primary buttons, selected chip, "on the clock" hero (white text, >= 4.7:1) |
| accent-soft | rgba(0,113,227,.10) | rgba(10,132,255,.16) | selected rows, flag tags |
| good / bad | #17692d / #c4281f | #32d74b / #ff6961 | gaps, injuries, errors; each with a soft tint |
| row-mine | #eaf2fd | #10263e | the owner's team and players |

The accent is used for primary action, selection, focus and the single live state. Green and red only carry meaning (value gap, injury, error).

## Typography

Family: `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", system-ui, sans-serif`; mono only for code. `font-variant-numeric: tabular-nums` on the body. Fixed scale (no fluid type), 16px inputs on touch devices.

| Role | Size / weight |
|---|---|
| Draft hero figure | 34 / 700, tracking -.025em (28 on phones) |
| Chat empty heading | 26 / 700 |
| Verdict | 20 / 600 |
| Page and bar title | 17 / 600 |
| Body, table cells | 14 / 400-500 (chat 15 / 1.55) |
| Subheading, field label | 13 / 600 |
| Table header, notes, tags | 12 / 600 (notes 400) |
| Pos tag | 11 / 600 |

Prose measure capped at 72ch (chat) and 78ch (notes).

## Layout and spacing

4 / 8 / 12 / 16 / 24 / 28 scale. Content max-width 1400 (dashboard), 1480 (board), 780 (chat column). Page gutter 24, 16 on phones. Breakpoints: 1000 (board sidebar stacks), 760 and 700 (phone layouts). Tables scroll inside their own bordered container, with sticky header and a sticky name column (shadow edge appears only once scrolled). Phones: dashboard tab bar sticks, the top bar scrolls away; board toolbar is static.

## Shape and depth

Radii: 6 (tags), 8 (controls), 12 (surfaces), full (chips, send button). No resting shadows; surfaces are `surface` + 1px `line`. Only the modal dialog and the open mobile drawer have a soft, offset shadow.

## Components

- **Button** `.btn`: 32px (44px on coarse pointers), radius 8, fill background; `.prim` accent-fill with white text. Hover darkens fill, disabled 40% with not-allowed cursor.
- **Segmented control** `.seg`: fill track, selected segment is surface (light) or lifted fill (dark), `aria-pressed`.
- **Chip** `.chip`: pill filter, `aria-pressed`, selected uses accent-fill.
- **Inputs / select**: fill background, no border, radius 8, custom chevron; focus ring is a 2px accent outline.
- **Table**: 40px rows (52px on the board), 36px sticky header with sort buttons (`aria-sort`, CSS chevron), right-aligned numerals, hairline row rules, long text truncated with a title, clickable rows are focusable and respond to Enter and Space.
- **List rows** `ul.list`, `.pick`, `.item`: inside one surface, separated by hairlines, 44px minimum height.
- **Hero** (draft board): two cells, "On the clock" and "Your pick"; becomes accent-filled with a pulsing dot when it is the owner's turn.
- **Tags**: neutral, injury (bad), flag (accent), single line with ellipsis.
- **Empty / loading / error**: empty is a plain surface with guidance; loading is a skeleton plus status line; errors are a soft red row with the problem and, for a stale token, a Reload button.
- **Navigation**: underline tab bar (dashboard), back link plus title bar (board), chat list sidebar (chat; drawer on phones).

## Motion

150-200ms ease-out on color and background only; skeleton and live-dot pulses; everything disabled under `prefers-reduced-motion`.

## Do

- Keep one accent and one level of surface; let hairlines do the separating.
- Put filters directly above the table they scope.
- Align numerals right and keep them tabular.

## Don't

- No gradients, nested cards, side-stripe borders, emoji as icons, decorative shadows or glass beyond the sticky bar.
- No external fonts, scripts or images.
