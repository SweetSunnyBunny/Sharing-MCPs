# 🕯️ The pictures on these pages

These are the little pictures that dress the README pages: the candlelit banner at the top, the string of fairy lights between sections, the seven toolbox labels, and the signs that say where each piece runs. We call the look **Candlelit Cottage**: fairy lights, candles on a pink gingham tablecloth, and a few white daisies resting beside them.

Every one is a small SVG drawn by hand in code for this collection. There are no photos, no fonts to download, no scripts and no links to anywhere else, so they work the same in a downloaded copy as they do on GitHub. The lights twinkle slowly and the candle flames sway a little; if your computer asks for less motion, they stay still.

## What's here

| Picture | What it is |
| --- | --- |
| `banner-night.svg`, `banner-dusk.svg` | The big banner on the main page. Night is for dark mode, dusk is for light mode. |
| `banner-studio-night.svg`, `banner-studio-dusk.svg` | The banner on the Studio piece's page. |
| `banner-template-night.svg`, `banner-template-dusk.svg` | A blank-ish banner ("Your Piece") to copy for another piece's page. |
| `divider.svg` | The string of fairy lights used between sections. One picture works on both light and dark pages. |
| `toolbox-01-home.svg` … `toolbox-07-skills.svg` | The seven toolbox labels. |
| `sign-computer.svg`, `sign-cloud.svg`, `sign-reading.svg` | The three signs: runs on your computer, lives in your cloud, just reading. |
| `tiny-computer.svg`, `tiny-cloud.svg`, `tiny-reading.svg` | The same three signs as tiny round icons, for tables. |

## How the night and dusk pair works

GitHub tells a page whether its reader uses light or dark mode, and a `<picture>` can choose for them:

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/banner-night.svg">
  <img src="assets/banner-dusk.svg" width="100%" alt="Sharing MCPs: a toybox of pieces for building a home for your AI companions">
</picture>
```

The `img` line is the one everyone gets if their viewer doesn't understand `<picture>`, so it always shows something. From a page inside a toolbox, start the path with `../assets/`; from a page inside a piece, `../../assets/`. Every picture needs real words in its `alt`, so someone listening with a screen reader hears what the picture says.

## Changing a colour or a word

The pictures are made by [`scripts/make_readme_pictures.py`](../scripts/make_readme_pictures.py). The words and colours sit near the top of that file. Change them, then, from the main `Sharing-MCPs` folder:

```powershell
py -3.11 scripts\make_readme_pictures.py
```

It redraws everything in this folder. To make a banner for another piece in the same style:

```powershell
py -3.11 scripts\make_readme_pictures.py --banner photos "Photos" "your companion makes pictures" "with your own account" --icon create
```

That writes `banner-photos-night.svg` and `banner-photos-dusk.svg` here. Open them in a browser and look at them, in both, before you use them.

If you keep the collection's file check, add any new or changed pictures to `SETUP_MANIFEST.json` afterwards (see [scripts/README.md](../scripts/README.md)).

[← Back to all toolboxes](../README.md)
