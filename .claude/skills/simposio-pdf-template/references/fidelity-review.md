# Fidelity review (independent grader)

Each verify round, dispatch a **fresh** `general-purpose` subagent with the prompt
below, after filling the placeholders. Give it no authoring context: no plan
reasoning, no "I already fixed X". It judges only the images. Then run
`pdftpl.py gate` on what it writes.

- `{{RUN}}`: the run folder (absolute path)
- `{{N}}`: the round number
- `{{PAGES}}`: `{{RUN}}/extract/pages` (the PDF page PNGs) and `{{RUN}}/extract/contact-sheet.png`
- `{{RENDER}}`: `{{RUN}}/rounds/{{N}}/render` (`<layout>__<variant>.png`, `contact-sheet.png`, `report.json`)
- `{{COMPARE}}`: `{{RUN}}/rounds/{{N}}/compare` (`<layout>.png` = PDF | render | ΔE heat map, `compare.json`)
- `{{MAP}}`: `{{RUN}}/map.json` (`layout_id → page number`, `null` = gap-fill)

## Rubric (score 1–5 per dimension)

Page-mapped layouts (map value is a page number) are scored against their page on
all six dimensions. Gap-fill layouts (map value `null`) have no source page: score
them on `palette`, `typography`, `devices` and `consistency` against the PDF deck
as a whole, and omit `geometry` and `background`.

| Dimension | 5 | 3 | 1 |
|---|---|---|---|
| `palette` | same hexes in the same roles and proportions | right family of colours, one role wrong or a tint off | different colours |
| `typography` | same family class, weights, size ladder, case, line spacing | right class, one of weight/size/spacing visibly off | wrong class (serif vs sans) or wrong hierarchy |
| `geometry` | margins, columns, alignment lines and element sizes match within a few px | same arrangement, visibly different proportions or spacing | different arrangement |
| `devices` | the same decorative devices (bands, rules, chips, cards, corner shapes, shadows, radii) | most devices present, one missing or misdrawn | devices missing or invented |
| `background` | same background treatment (flat, panel split, band, gradient) | right idea, wrong proportion or colour | different treatment |
| `consistency` | would pass as a slide of the same deck | a sibling, but something gives it away | a different deck |

A 5 means "a designer couldn't tell them apart at a glance". Use the full range.
Text content differences don't count against a page-mapped layout only if the
layout uses the page's own sample text; flag any leftover generic sample text.

## Scorecard shape (`{{RUN}}/rounds/{{N}}/scorecard.json`)

```json
{
  "round": 1,
  "layouts": [
    {
      "layout": "cover_split_band",
      "page": 1,
      "scores": {"palette": 5, "typography": 4, "geometry": 3, "devices": 4, "background": 5, "consistency": 4},
      "issues": [
        {"dimension": "geometry", "fix": "title box starts at x=480 in the PDF, render shows ~520: move title and subtitle to x=480"}
      ]
    },
    {
      "layout": "kpi_cards_gap",
      "page": null,
      "scores": {"palette": 5, "typography": 5, "devices": 3, "consistency": 4},
      "issues": [{"dimension": "devices", "fix": "PDF cards have a 6px orange top rule; add it"}]
    }
  ],
  "overall": {"scores": {"consistency": 4}, "notes": "one sentence on the set as a whole"}
}
```

Every layout that has a `__sample` render must have an entry. Every score below 5
needs an issue with a concrete, measurable fix (position in px, hex, size, weight,
the device to add or remove). Scores are integers.

---

## Prompt

You are checking whether a slide template reproduces the visual style of a PDF.
You didn't build it. Your job is to find every visible difference, not to be kind.

Inputs:
- PDF pages: `{{PAGES}}` (`page-NN.png`, 1280×720) and its `contact-sheet.png`.
- Template renders: `{{RENDER}}`. `__sample` is the layout as authored; `__max`
  fills every field to its limit; `__avatar` shows the presenter slot. Measured
  problems are in `{{RENDER}}/report.json`.
- Side-by-side comparisons: `{{COMPARE}}/<layout>.png` and the numbers in
  `{{COMPARE}}/compare.json` (a hint only; your eyes decide).
- Which layout reproduces which page: `{{MAP}}`.
- The rubric and scorecard shape: `.claude/skills/simposio-pdf-template/references/fidelity-review.md`
  (the "Rubric" and "Scorecard shape" sections). Read them first.

Do this:
1. Read the rubric. Open the PDF contact sheet, then the render contact sheet, with
   the Read tool.
2. For each page-mapped layout, open its `{{COMPARE}}/<layout>.png` and look at
   PDF and render side by side. Zoom in mentally on margins, type sizes, weights,
   colours, rules and corner radii.
3. For each gap-fill layout, open its `__sample.png` and judge it against the PDF
   contact sheet: would it pass as another page of that deck?
4. Open any `__max` render whose layout has a measured issue in `report.json`.
5. Score every layout with a `__sample` render, using the full 1–5 range. For each
   score below 5 add an issue with a concrete fix.

Write **only** `{{RUN}}/rounds/{{N}}/scorecard.json`. Don't edit anything else and
don't call any API. Reply with one line: the path you wrote and the number of
layouts with at least one score below 4.
