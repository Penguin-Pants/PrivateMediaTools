# Shared design

The look of all Private Media Tools. The launcher uses these files directly. Each tool must work without the launcher, so each tool has its own copy.

| File | Purpose |
| --- | --- |
| `theme.css` | Fonts, colors, spacing and the base components |
| `logo.svg` | The logo of the software. Do not recolor, crop or redraw it. |
| `fonts/` | Inter and Rajdhani, with their licenses (SIL Open Font License 1.1) |

## Rules

1. Dark only. There is no light theme. The page stays dark if Windows or the browser is set to light.
2. Use the `--ui-*` tokens. Do not put color values in a page.
3. Magenta marks the main action. Text on magenta is dark.
4. Show each status with words. Color alone is not sufficient.
5. Text has a contrast of 4.5:1 or more. Control borders and focus rings have 3:1 or more.
6. Buttons and fields are at least 44 px high. Each control works with the keyboard and shows a focus ring.
7. Load no fonts or files from the network.
8. Show the link **Back to launcher** (class `back`) at the top of every screen of a tool. See [the way back to the launcher](../docs/job-format.md#the-way-back-to-the-launcher).

## Use in a page

```html
<meta name="color-scheme" content="dark">
<link rel="stylesheet" href="design/theme.css">
```

The Content Security Policy of the page must allow `style-src 'self'` and `font-src 'self'`.

## Copies in the tools

1. Change `design/` only. Do not change a copy.
2. Run `python3 scripts/sync-design.py`. It updates every copy.
3. To add a tool, add one line to `FOLDERS` or `INLINE` in that script and run it. `FOLDERS` is for an exact copy of `theme.css` and `fonts/`. `INLINE` is for a page that must stay one file. Put `/* design/theme.css: start */` and `/* design/theme.css: end */` on two lines in its `<style>`.

The "Design checks" workflow fails if a copy differs from `design/`.

The font files come from the npm packages `@fontsource-variable/inter` and `@fontsource/rajdhani`.
