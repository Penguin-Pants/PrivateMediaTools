---
name: Local Video Pixelator design spec
status: approved 2026-12-22
version: 0.3
scope: local-video-pixelator-index.html
basis: Rules 1 to 13 come from the current page and merge near-duplicate values. Rules 14 to 18 come from ../.agents/conventions.md (WCAG AA).
colors:
  page: "#f5f6fa"
  surface: "#ffffff"
  stage: "#141722"
  text: "#1b2031"
  text-muted: "#626b80"
  text-on-stage: "#ffffff"
  text-muted-on-stage: "#bfc2d4"
  border: "#dfe2eb"
  border-divider: "#e6e8ef"
  accent: "#6146e8"
  accent-hover: "#5135d4"
  accent-text: "#5235cc"
  accent-tint: "#eeeaff"
  accent-mark: "#8266fa"
  ok-text: "#287253"
  ok-surface: "#e8f7ef"
  ok-dot: "#23a56f"
  danger-text: "#b23939"
  warn-mark: "#b86e00"
  canvas-box: "#bcffb5"
  faces: ["#6146e8", "#0b7a75", "#c2185b", "#1565c0", "#2e7d32", "#8e24aa", "#0080ab", "#b71c1c", "#455a64", "#d0349f", "#1b2a6b", "#558000", "#6d4c5b", "#008a60"]
  stage-glow: "#292943"
  stage-dots: "#303348"
  backdrop: "#12142199"
  logo-light: "#bcb0ff"
  illustration: ["#8278cb", "#c1b6ff", "#9281ed", "#ebe6ff", "#55429f", "#7860ed", "#ab9aff"]
typography:
  family: '"Segoe UI", Arial, sans-serif'
  mono: 'ui-monospace, Consolas, monospace'
  body: 14px
  h1: visually hidden (class `sr`), for screen readers only
  brand: 23px
  h2: 15px
  h2-empty-state: 21px
  control: 13px
  small: 12px
  mono-size: 12px
  weights: [400, 600, 750]
  letter-spacing: negative tracking only on brand and headings, from -1px to -0.25px
spacing: [4, 5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 22, 23, 32]
radius:
  control: 9px
  card: 16px
  dialog: 14px
  badge: 6px
  mark: 4px
  pill: 20px
shadow:
  card: "0 3px 8px #1b203106"
icons:
  size: 18px
  stroke: 1.8px
  style: outline, currentColor, round caps and joins
---

# Local Video Pixelator design spec

This spec describes the page as built, with near-duplicate values merged into one token each. The owner approved it on 2026-12-22. Version 0.2 adds values the first audit found undefined and darkens `warn-mark` to meet rule 14. Version 0.3 adds the face colors and the hidden `h1` from the face tracks layout. Only rules in this file count as requirements.

Scope: `local-video-pixelator-index.html`. The repository has no `src/` folder.

## Color

1. Use only the tokens in the front matter. Do not add a new hex value in CSS or JavaScript without adding a token here.
2. Accent (`accent`) marks the one primary action in a view. Hover uses `accent-hover`.
3. Status colors carry meaning. `ok-*` means offline and safe. `danger-text` means error. `warn-mark` means a problem span on the timeline.
4. Do not use color as the only signal. Pair color with text or an icon. Each face track uses one color from `faces`, in order, together with its face number. From face 15 on, `faceColor()` calculates the color. Face colors never use amber, which is reserved for `warn-mark`.
5. Decor tokens (`stage-*`, `backdrop`, `logo-light`, `illustration`) are for decoration only. Do not use them for text or controls.

## Typography

6. Use the sizes and weights in the front matter. Use `mono` only for time, frame and numeric output.
7. One `h1` per page. The `h1` "Video workspace" is visually hidden so that 14 face rows fit at 1366 x 869. Section titles use `h2`. Do not skip levels.
8. Muted text uses `text-muted` on light surfaces and `text-muted-on-stage` on the dark stage.

## Layout, shape and depth

9. Use the spacing scale in the front matter for padding, margin and gap.
10. Cards and the side panel use `radius.card`, a 1px `border` and `shadow.card`. Buttons use `radius.control`. Badges use `radius.badge`. Dialogs use `radius.dialog`.
11. Use no other shadow. Separate stacked sections with a 1px `border-divider` line.

## Components

12. Buttons have three kinds: default (white, 1px border), primary (`accent` fill, white text) and icon-only (no border). Every icon-only button has an `aria-label`.
13. Icons are inline SVG outline icons that use `currentColor`. Do not use emoji or text glyphs as icons.

## Accessibility (from the engineering conventions)

14. Text contrast is at least 4.5:1. Large text and interface parts are at least 3:1.
15. Every interactive element has a visible focus indicator with at least 3:1 contrast. Do not remove the default outline without a replacement.
16. Use native controls (`button`, `input`, `label`, `dialog`). Every input has a programmatic label.
17. Every action has a keyboard path. The video canvas has a text or keyboard alternative for adding and removing boxes where the design allows it.
18. Motion respects `prefers-reduced-motion`. Status changes use `role="status"` or `role="alert"`.
