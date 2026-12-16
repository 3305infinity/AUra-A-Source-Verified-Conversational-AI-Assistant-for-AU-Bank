# AUra brand assets

Canonical brand assets for the AUra assistant. Kept **outside** `Cook_GPT-main/` so that
Phase 0's "do not alter the existing application" constraint still holds — nothing here is
wired into the Cook_GPT app.

## Files

| File | Notes |
|---|---|
| `aura-logo.png` | Primary horizontal lockup. 2172 × 724, **RGBA with a transparent background**. |

## Palette — sampled from the asset, not guessed

Values below are the exact modal pixel colours of each colour family in `aura-logo.png`.

| Role | Hex | RGB | Where it appears |
|---|---|---|---|
| Deep purple (primary) | `#4C0E4F` | 76, 14, 79 | "AU" wordmark, darker side of the speech bubble |
| Mid purple (secondary) | `#702177` | 112, 33, 119 | "ra" wordmark, lighter side of the bubble |
| Orange (accent) | `#F68025` | 246, 128, 37 | Outer bubble arc, motion ticks, underline swoosh |
| Bubble dots / knockout | `#FFFFFF` | 255, 255, 255 | The three dots — these are **transparent**, not white |

## Accessibility — measured, and there is one trap

WCAG 2.1 contrast ratios, computed against white and near-black (`#0F0F14`):

| Colour | On white | On near-black |
|---|---|---|
| `#4C0E4F` deep purple | **14.16** — AAA | 1.35 — fails |
| `#702177` mid purple | **9.66** — AAA | 1.98 — fails |
| `#F68025` orange | **2.61 — fails** | **7.31** — AAA |

**The orange is not a text colour on light backgrounds.** At 2.61:1 it fails even AA-large
(3.0). Use it for fills, borders, icons, focus rings and chart marks — never for body text,
link text or small labels on white. If an orange-toned text treatment is needed on light UI,
darken it until it clears 4.5:1 and keep `#F68025` for the graphic elements only.

Both purples are AAA on white and unusable on dark. A dark theme therefore needs its own
tints rather than these values reused — do not simply invert the background.

## Transparency note

The three dots inside the speech bubble are **holes in the alpha channel**, not white pixels.
On a dark or coloured surface the background will show through them. If the logo must sit on
a non-white surface, either composite it onto a white rounded container first, or produce a
dark-theme variant with the dots filled explicitly.

## Still needed before the frontend is built

- SVG version — this is a raster asset, so it will soften when scaled up. The SVG is the one
  that should actually ship.
- Icon-only mark (the bubble alone), square, for favicon / app icon / the embeddable widget
  launcher.
- Favicon set (16, 32, 180, 192, 512 px) and a maskable PWA icon.
- Dark-theme variant, per the transparency and contrast notes above.
- Clear-space and minimum-size rules.

## Where this gets used

Per `Cook_GPT-main/audit/MIGRATION_MAP.md`, the AUra React + TypeScript frontend is **Phase 6**.
These values belong in the Tailwind theme at that point. Nothing consumes them yet, and
nothing should until Phase 1 has landed authentication and tenant isolation.
