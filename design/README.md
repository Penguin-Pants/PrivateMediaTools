# Shared design

The look of all Private Media Tools. The launcher uses it now. The five tools do not use it yet.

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

## Use in a page

```html
<meta name="color-scheme" content="dark">
<link rel="stylesheet" href="design/theme.css">
```

The Content Security Policy of the page must allow `style-src 'self'` and `font-src 'self'`.

The font files come from the npm packages `@fontsource-variable/inter` and `@fontsource/rajdhani`.
