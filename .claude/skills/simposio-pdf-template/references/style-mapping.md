# PDF style → Template V2 theme, fonts and geometry

How to turn `extract/style.json` and `extract/pages.json` into a template's `theme`,
`fonts` and layout geometry. Template field reference: `simposio-templates`
`references/element-model.md`.

## 1. Coordinates
`pages.json` is already in **stage pixels** (1280×720), the same space as layout
`position`/`size`. Copy bboxes `[x, y, w, h]` straight into elements. Snap to
whole pixels and to the page's own alignment lines (if three blocks start at
x=78, 80, 81, use 80 for all).

Pages that aren't 16:9 (`style.json → non_16_9: true`) are scaled to fit and
centred; each page records `scale`, `offset` and `fitted`. The letterbox bands
are not part of the design. Either extend the background to the full stage, or
reflow the content to use the extra width (A4 portrait reports usually need a
real redesign into a 16:9 composition that keeps the type, colours and devices).
Say which you did in the report.

## 2. Colours → theme roles
Inputs: `palette` (pixel area, whole deck), `shape_fills` (vector rectangles by
area, which catches thin rules, bars and chips the pixel palette averages away),
`text_colors` (by character count).

| Theme role | Pick |
|---|---|
| `background` | the largest page-area colour (usually `palette[0]`) |
| `background_text` | the most-used text colour on that background |
| `primary` | the strongest non-neutral brand colour: a large band or panel, or the dominant accent. Saturation and use beat raw area. |
| `primary_text` | the text colour used on `primary` surfaces; if there's none, `#FFFFFF` or the background text, whichever has contrast ≥ 4.5:1 |
| `card` | the fill of cards or panels that sit on the background (often white or a light tint) |
| `stroke` | the colour of hairlines, dividers and card borders; fallback: a mid neutral between background and text |
| `graph_0..9` | accents in order of use (`primary` first, then other brand colours from `shape_fills`/`text_colors`), then tints and shades of them until there are 10 distinct entries |

Rules:
- Use the exact hex values from the PDF, never "close enough" ones. Snap
  anti-aliasing noise (e.g. `#1C2A42` vs `#1B2A41`) to the value in `shape_fills`
  or `text_colors`, which come from the vector data.
- Colours used in layouts that aren't a theme role (a second accent, a tint) are
  fine as literal hex, but keep the set small and reuse them consistently.
- Check text contrast against whatever is behind it.
- CMYK and spot colours are converted naively; if a colour looks off against the
  page PNG, trust the pixels.

## 3. Fonts
`style.json → fonts[]` lists each face (`family`, `weight`, `italic`,
`chars`, `sizes_px`, `vendored`). The face with the most characters at the
smaller sizes is the body font; the one used at the largest sizes is the
heading font. Two families at most, as in the PDF.

Resolve each family in this order:
1. **Vendored** (`vendored` is set): the app already ships it under
   `frontend/public/vendor/fonts/<category>/<dir>/`. Copy the needed TTFs into the
   template's `static/`.
2. **Same Google Font**: if the PDF font is on Google Fonts, use its css2 URL
   (`https://fonts.googleapis.com/css2?family=Name:wght@400;700&display=swap`),
   as `modern` and `general` do.
3. **Closest substitute** (brand fonts, commercial fonts, `SomeBrandFont`): pick by
   classification (geometric/grotesque/humanist sans, transitional/old-style serif,
   slab, display), x-height and width, compared against the page PNG. Prefer a
   vendored one. Record `PDF font → substitute` for the report.

Wire it like the bundled templates:
- Static TTFs use **weight-named families**, the `studio` convention:
  `"fonts": {"Lato": "static/Lato Regular.ttf", "Lato Bold": "static/Lato Bold.ttf"}`,
  then text uses `family: "Lato Bold"` with `bold: false`. Variable fonts
  (`Name[wght].ttf`) are a single file; use `family: "Name"` with `bold: true`
  instead. Don't mix the two styles in one template.
- `theme.fonts.textFont = {name, url}` points at the body font.
- Font sizes: take them from `sizes_px` (already stage px). Keep the PDF's ladder;
  don't invent in-between sizes.
- `line_height`: use the block's measured `line_height` when present (multi-line
  blocks); otherwise 1.2 for headings, 1.4 for body.
- Letter spacing and all-caps: look at the page PNG; pdfplumber doesn't report them.

## 4. Shapes and devices (native only)
Recreate everything with native elements; never crop or embed raster images
from the PDF.
- Filled rectangles in `shapes[]` → `container` (with `border_radius` when the
  corners are rounded in the PNG) or a `vector` polygon.
- Lines, rules, underlines → thin `container`s or a 2-point `vector` with `stroke`.
- Curves, blobs, arcs, wave dividers (`vector_paths` > 0 and visible in the PNG) →
  `vector` with `curve: {type: "smooth"}` or `shape: "ellipse"`.
- Photos (`images[]` bboxes) → a content `image` element at that bbox with a
  `prompt`, so generation fills it; never the PDF's own photo.
- Logos and complex art → a simplified vector mark or wordmark text, or leave it
  out. List each approximation in the report.
- Gradients: use the dominant colour, or stacked translucent containers.
