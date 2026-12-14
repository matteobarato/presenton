#!/usr/bin/env python3
"""PDF side of the PDF → Template V2 loop: extract a PDF's style, compare it with rendered
layouts, and gate the verify loop.

Run with the FastAPI virtualenv (pdfplumber, Pillow and numpy live there) in isolated mode:

    PY="servers/fastapi/.venv/bin/python -I"
    $PY pdftpl.py extract <file.pdf> --out <run>/extract [--max-pages 40]
    $PY pdftpl.py compare <run>/extract/pages <render_dir> --map <run>/map.json --out <dir>
    $PY pdftpl.py gate --validate v.json --render report.json --compare compare.json \
                       --scorecard scorecard.json [--min 4] [--min-metric 55]

extract writes, all in 1280x720 stage pixels (pages that are not 16:9 are fitted and centred
on a canvas filled with the page's corner colour; `pages.json` records scale and offset):
    pages/page-NN.png    one render per page
    pages.json           per page: text blocks (text, bbox, font, weight, size_px, colour,
                         line height), filled shapes, image boxes, scanned flag
    style.json           fonts (PDF name → family, weight, italic, vendored match), type
                         scale, page palette, text colours
    designs.json         pages grouped by visual structure (a hint: confirm by looking)
    contact-sheet.png    every page, labelled with its page number and design group

compare reads map.json ({"<layout_id>": <page number> | null, ...}; null = gap-fill) and, for each pair, the page PNG
and `<render_dir>/<layout_id>__sample.png`. It writes `<layout_id>.png` (PDF | render | ΔE
heat map), `compare-sheet.png` and `compare.json` with colour, structure and palette scores
(0-100) per pair. The numbers are a guardrail; the reviewer's scorecard decides.

gate exits 0 only when the validator found no errors, the renderer measured no issues,
the scorecard covers every rendered layout with every score >= --min, and every compared
pair scores >= --min-metric overall.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

STAGE_W, STAGE_H = 1280, 720
REPO = Path(__file__).resolve().parents[4]
VENDOR = REPO / "frontend" / "public" / "vendor" / "fonts"

# Common PDF font families that ship under another name in vendor/fonts.
FONT_ALIASES = {
    "arial": "liberation", "helvetica": "liberation", "helveticaneue": "liberation",
    "timesnewroman": "liberation", "times": "liberation", "couriernew": "liberation",
    "courier": "liberation", "calibri": "carlito", "cambria": "caladea",
    "sourcesanspro": "sourcesans3", "sourceserifpro": "sourceserif4",
}
WEIGHTS = [("extralight", 200), ("ultralight", 200), ("semibold", 600), ("demibold", 600),
           ("extrabold", 800), ("ultrabold", 800), ("thin", 100), ("hairline", 100),
           ("light", 300), ("book", 400), ("regular", 400), ("normal", 400), ("medium", 500),
           ("bold", 700), ("black", 900), ("heavy", 900)]


# ------------------------------------------------------------------ colour helpers

def to_hex(rgb) -> str:
    r, g, b = (int(round(max(0, min(255, c)))) for c in rgb[:3])
    return f"#{r:02X}{g:02X}{b:02X}"


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def pdf_color_hex(c) -> str | None:
    """pdfplumber colour (gray, RGB or CMYK tuple in 0..1) → hex. Patterns return None."""
    if c is None:
        return None
    if isinstance(c, (int, float)):
        c = (c,)
    try:
        vals = [float(v) for v in c]
    except (TypeError, ValueError):
        return None
    if len(vals) == 1:
        return to_hex([vals[0] * 255] * 3)
    if len(vals) == 3:
        return to_hex([v * 255 for v in vals])
    if len(vals) == 4:
        cc, m, y, k = vals
        return to_hex([255 * (1 - cc) * (1 - k), 255 * (1 - m) * (1 - k), 255 * (1 - y) * (1 - k)])
    return None


def rgb_to_lab(arr: np.ndarray) -> np.ndarray:
    """sRGB uint8/float array (..., 3) → CIE Lab (D65)."""
    c = np.asarray(arr, dtype=np.float64) / 255.0
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = c @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def delta_e(a, b) -> float:
    return float(np.linalg.norm(rgb_to_lab(np.array(a)) - rgb_to_lab(np.array(b))))


def palette_of(img: Image.Image, n: int = 8) -> list[tuple[str, float]]:
    """Dominant colours with their coverage share, merged when closer than ΔE 6."""
    small = img.convert("RGB").resize((320, 180), Image.BILINEAR)
    q = small.quantize(colors=n, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()
    counts = sorted(q.getcolors(), reverse=True)
    total = sum(c for c, _ in counts)
    out: list[list] = []
    for count, idx in counts:
        rgb = tuple(pal[idx * 3: idx * 3 + 3])
        for entry in out:
            if delta_e(entry[0], rgb) < 6:
                entry[1] += count
                break
        else:
            out.append([rgb, count])
    return [(to_hex(rgb), cnt / total) for rgb, cnt in sorted(out, key=lambda e: -e[1])]


def merge_weighted(colors: list[tuple[str, float]], limit: int = 12, thr: float = 8) -> list[dict]:
    merged: list[list] = []
    for hx, w in sorted(colors, key=lambda e: -e[1]):
        rgb = hex_rgb(hx)
        for m in merged:
            if delta_e(m[0], rgb) < thr:
                m[1] += w
                break
        else:
            merged.append([rgb, w])
    total = sum(w for _, w in merged) or 1
    return [{"hex": to_hex(rgb), "share": round(w / total, 4)} for rgb, w in merged[:limit]]


# ------------------------------------------------------------------ fonts

def parse_font(pdf_name: str) -> dict:
    name = re.sub(r"^[A-Z]{6}\+", "", pdf_name or "")
    parts = re.split(r"[-,]", name, maxsplit=1)
    base = parts[0]
    style = parts[1] if len(parts) > 1 else ""
    low = (style or base).lower()
    weight = 400
    for key, w in WEIGHTS:
        if key in low:
            weight = w
            break
    # Weight words glued onto the family ("MontserratBold") when there is no style part.
    if not style:
        for key, _w in WEIGHTS:
            if base.lower().endswith(key) and len(base) > len(key):
                base = base[: -len(key)]
                break
    italic = bool(re.search(r"italic|oblique", name, re.I))
    family = re.sub(r"(MT|PS|Std|Pro)$", "", base) if base not in ("SourceSansPro", "SourceSerifPro") else base
    family_spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", family).strip()
    key = re.sub(r"[^a-z0-9]", "", family.lower())
    return {"pdf_name": name, "family": family_spaced, "weight": weight, "italic": italic,
            "vendored": vendored_dir(key)}


def vendored_dir(key: str) -> str | None:
    if not VENDOR.is_dir():
        return None
    key = FONT_ALIASES.get(key, key)
    for d in VENDOR.glob("*/*"):
        if d.is_dir() and re.sub(r"[^a-z0-9]", "", d.name.lower()) == key:
            return str(d.relative_to(REPO))
    return None


# ------------------------------------------------------------------ extract

def render_page(pdf: Path, number: int, w_pt: float, h_pt: float, out: Path) -> dict:
    scale = min(STAGE_W / w_pt, STAGE_H / h_pt)
    rw, rh = max(1, round(w_pt * scale)), max(1, round(h_pt * scale))
    ox, oy = (STAGE_W - rw) / 2, (STAGE_H - rh) / 2
    with tempfile.TemporaryDirectory() as tmp:
        stem = Path(tmp) / "p"
        subprocess.run(["pdftoppm", "-f", str(number), "-l", str(number), "-png", "-singlefile",
                        "-scale-to-x", str(rw), "-scale-to-y", str(rh), str(pdf), str(stem)],
                       check=True, capture_output=True)
        page_img = Image.open(f"{stem}.png").convert("RGB")
        page_img.load()
    canvas = Image.new("RGB", (STAGE_W, STAGE_H), page_img.getpixel((0, 0)))
    canvas.paste(page_img, (int(ox), int(oy)))
    canvas.save(out)
    return {"scale": scale, "offset": [ox, oy], "fitted": rw != STAGE_W or rh != STAGE_H}


def text_blocks(page, scale: float, ox: float, oy: float) -> tuple[list[dict], list[tuple[str, float]], dict]:
    words = page.extract_words(extra_attrs=["fontname", "size", "non_stroking_color"],
                               keep_blank_chars=False, use_text_flow=True)
    lines: list[dict] = []
    for w in words:
        color = pdf_color_hex(w.get("non_stroking_color")) or "#000000"
        last = lines[-1] if lines else None
        if (last and last["fontname"] == w["fontname"] and abs(last["size"] - w["size"]) < 0.5
                and abs(last["top"] - w["top"]) < w["size"] * 0.5 and 0 <= w["x0"] - last["x1"] < w["size"] * 1.5):
            last["text"] += " " + w["text"]
            last["x1"], last["bottom"] = w["x1"], max(last["bottom"], w["bottom"])
        else:
            lines.append({"text": w["text"], "x0": w["x0"], "x1": w["x1"], "top": w["top"],
                          "bottom": w["bottom"], "fontname": w["fontname"], "size": w["size"], "color": color})
    # Lines of the same style stacked closely become one paragraph block.
    blocks: list[dict] = []
    for ln in lines:
        b = blocks[-1] if blocks else None
        gap = ln["top"] - b["bottom"] if b else None
        if (b and b["fontname"] == ln["fontname"] and abs(b["size"] - ln["size"]) < 0.5 and b["color"] == ln["color"]
                and 0 <= gap < ln["size"] * 0.9 and ln["x0"] < b["x1"] and ln["x1"] > b["x0"]):
            b["text"] += "\n" + ln["text"]
            b["pitches"].append(ln["top"] - b["last_top"])
            b["last_top"] = ln["top"]
            b["x0"], b["x1"], b["bottom"] = min(b["x0"], ln["x0"]), max(b["x1"], ln["x1"]), ln["bottom"]
        else:
            blocks.append({**ln, "pitches": [], "last_top": ln["top"]})
    fonts: dict[str, dict] = {}
    colors: list[tuple[str, float]] = []
    out = []
    for b in blocks:
        f = fonts.setdefault(b["fontname"], parse_font(b["fontname"]))
        chars = len(b["text"])
        colors.append((b["color"], chars))
        lh = (sum(b["pitches"]) / len(b["pitches"]) / b["size"]) if b["pitches"] else None
        out.append({
            "text": b["text"],
            "bbox": [round(ox + b["x0"] * scale), round(oy + b["top"] * scale),
                     round((b["x1"] - b["x0"]) * scale), round((b["bottom"] - b["top"]) * scale)],
            "font": f["family"], "weight": f["weight"], "italic": f["italic"],
            "size_px": round(b["size"] * scale, 1), "color": b["color"],
            "line_height": round(lh, 2) if lh else None,
        })
    return out, colors, fonts


def shapes(page, scale: float, ox: float, oy: float) -> tuple[list[dict], list[dict], int, list]:
    area = page.width * page.height
    rects, fills = [], []
    for r in page.rects:
        fill = pdf_color_hex(r.get("non_stroking_color")) if r.get("fill") else None
        stroke = pdf_color_hex(r.get("stroking_color")) if r.get("stroke") else None
        w, h = r["x1"] - r["x0"], r["bottom"] - r["top"]
        if fill:
            fills.append((fill, w * h * scale * scale))
        if (fill or stroke) and (w * h >= area * 0.0015 or (stroke and max(w, h) > page.width * 0.1)):
            rects.append({"bbox": [round(ox + r["x0"] * scale), round(oy + r["top"] * scale),
                                   round(w * scale), round(h * scale)], "fill": fill, "stroke": stroke,
                          "_a": w * h})
    rects.sort(key=lambda r: -r["_a"])
    for r in rects:
        r.pop("_a")
    images = [{"bbox": [round(ox + i["x0"] * scale), round(oy + i["top"] * scale),
                        round((i["x1"] - i["x0"]) * scale), round((i["bottom"] - i["top"]) * scale)]}
              for i in page.images]
    return rects[:60], images, len(page.curves) + len(page.lines), fills


def signature(img: Image.Image) -> np.ndarray:
    g = img.convert("L").filter(ImageFilter.GaussianBlur(4)).resize((48, 27), Image.BILINEAR)
    return np.asarray(g, dtype=np.float64) / 255.0


def cmd_extract(a) -> int:
    import pdfplumber

    pdf = Path(a.pdf).resolve()
    out = Path(a.out)
    (out / "pages").mkdir(parents=True, exist_ok=True)
    if not shutil.which("pdftoppm"):
        print("pdftoppm (poppler-utils) is required", file=sys.stderr)
        return 2
    pages_out, page_colors, text_colors, shape_fills, sizes = [], [], [], [], {}
    fonts_all: dict[str, dict] = {}
    font_use: dict[str, int] = {}
    font_sizes: dict[str, set] = {}
    sigs = []
    with pdfplumber.open(str(pdf)) as doc:
        n = min(len(doc.pages), a.max_pages)
        if len(doc.pages) > n:
            print(f"note: PDF has {len(doc.pages)} pages, extracting the first {n} (--max-pages)")
        for i in range(n):
            page = doc.pages[i]
            png = out / "pages" / f"page-{i + 1:02d}.png"
            geo = render_page(pdf, i + 1, float(page.width), float(page.height), png)
            s, (ox, oy) = geo["scale"], geo["offset"]
            blocks, tcolors, fonts = text_blocks(page, s, ox, oy)
            rects, images, vectors, fills = shapes(page, s, ox, oy)
            shape_fills += fills
            img = Image.open(png)
            pal = palette_of(img)
            page_colors += pal
            text_colors += tcolors
            fonts_all.update(fonts)
            for bl in blocks:
                face = (bl["font"], bl["weight"], bl["italic"])
                font_use[face] = font_use.get(face, 0) + len(bl["text"])
                sizes[bl["size_px"]] = sizes.get(bl["size_px"], 0) + len(bl["text"])
                font_sizes.setdefault(face, set()).add(bl["size_px"])
            sigs.append(signature(img))
            pages_out.append({
                "page": i + 1, "png": str(png), "size_pt": [round(float(page.width), 1), round(float(page.height), 1)],
                "scale": round(s, 4), "offset": [round(ox, 1), round(oy, 1)], "fitted": geo["fitted"],
                "scanned": not blocks, "palette": [{"hex": h, "share": round(w, 4)} for h, w in pal],
                "text_blocks": blocks, "shapes": rects, "images": images, "vector_paths": vectors,
            })

    # Group pages by blurred structure; the representative is the first page of a group.
    groups: list[dict] = []
    for idx, sig in enumerate(sigs):
        for g in groups:
            if float(np.mean(np.abs(sigs[g["representative"] - 1] - sig))) < a.group_threshold:
                g["pages"].append(idx + 1)
                break
        else:
            groups.append({"design": f"d{len(groups) + 1}", "representative": idx + 1, "pages": [idx + 1]})
    page_design = {p: g["design"] for g in groups for p in g["pages"]}

    fonts = []
    seen = set()
    for f in fonts_all.values():
        k = (f["family"], f["weight"], f["italic"])
        if k in seen:
            continue
        seen.add(k)
        fonts.append({**f, "chars": font_use.get(k, 0),
                      "sizes_px": sorted(font_sizes.get(k, set()), reverse=True)})
    fonts.sort(key=lambda f: -f["chars"])
    style = {
        "source": pdf.name, "pages": len(pages_out),
        "page_size_pt": pages_out[0]["size_pt"] if pages_out else None,
        "non_16_9": any(p["fitted"] for p in pages_out),
        "scanned_pages": [p["page"] for p in pages_out if p["scanned"]],
        "fonts": fonts,
        "type_scale_px": [{"size_px": k, "chars": v} for k, v in sorted(sizes.items(), key=lambda e: -e[0])],
        "palette": merge_weighted(page_colors),
        "text_colors": merge_weighted(text_colors, limit=8),
        # Every filled vector rectangle, by painted area: catches small accents (rules,
        # bars, chips) that the pixel palette averages away.
        "shape_fills": merge_weighted(shape_fills, limit=12, thr=3),
    }
    (out / "pages.json").write_text(json.dumps(pages_out, indent=1, ensure_ascii=False))
    (out / "style.json").write_text(json.dumps(style, indent=1, ensure_ascii=False))
    (out / "designs.json").write_text(json.dumps(groups, indent=1))
    contact_sheet([(Path(p["png"]), f"p{p['page']} · {page_design[p['page']]}") for p in pages_out],
                  out / "contact-sheet.png")
    print(f"{len(pages_out)} page(s), {len(groups)} design group(s), {len(fonts)} font face(s)")
    for f in fonts[:8]:
        print(f"  font {f['family']} {f['weight']}{' italic' if f['italic'] else ''}"
              f" → {f['vendored'] or 'not vendored'}")
    print("  palette " + " ".join(f"{c['hex']}({c['share']:.0%})" for c in style["palette"][:8]))
    print("  shape fills " + " ".join(c["hex"] for c in style["shape_fills"][:10]))
    print("  text colours " + " ".join(c["hex"] for c in style["text_colors"][:6]))
    if style["scanned_pages"]:
        print(f"  scanned (no text layer): pages {style['scanned_pages']} — read them from the images")
    if style["non_16_9"]:
        print("  pages are not 16:9: fitted and centred on the stage (see references/style-mapping.md)")
    print(f"wrote {out}/pages.json style.json designs.json contact-sheet.png pages/")
    return 0


# ------------------------------------------------------------------ compare

def ssim(a: np.ndarray, b: np.ndarray, k: int = 7) -> float:
    def box(x):
        c = np.cumsum(np.cumsum(np.pad(x, ((1, 0), (1, 0))), 0), 1)
        return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    ma, mb = box(a), box(b)
    va, vb, cov = box(a * a) - ma ** 2, box(b * b) - mb ** 2, box(a * b) - ma * mb
    s = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma ** 2 + mb ** 2 + c1) * (va + vb + c2))
    return float(s.mean())


def palette_distance(pa, pb) -> float:
    def one_way(x, y):
        return sum(w * min(delta_e(hex_rgb(h), hex_rgb(h2)) for h2, _ in y) for h, w in x) / (sum(w for _, w in x) or 1)
    return (one_way(pa, pb) + one_way(pb, pa)) / 2


def compare_pair(page_png: Path, render_png: Path) -> tuple[dict, Image.Image]:
    a = Image.open(page_png).convert("RGB").resize((STAGE_W, STAGE_H))
    b = Image.open(render_png).convert("RGB").resize((STAGE_W, STAGE_H))
    blur = lambda im: im.filter(ImageFilter.GaussianBlur(3)).resize((160, 90), Image.BILINEAR)
    de_map = np.linalg.norm(rgb_to_lab(np.asarray(blur(a))) - rgb_to_lab(np.asarray(blur(b))), axis=-1)
    color = max(0.0, 100 - float(de_map.mean()) * 2.5)
    ga = np.asarray(a.convert("L").resize((320, 180), Image.BILINEAR), dtype=np.float64)
    gb = np.asarray(b.convert("L").resize((320, 180), Image.BILINEAR), dtype=np.float64)
    structure = max(0.0, ssim(ga, gb)) * 100
    pd = palette_distance(palette_of(a, 6), palette_of(b, 6))
    palette = max(0.0, 100 - pd * 3)
    overall = 0.4 * color + 0.3 * structure + 0.3 * palette
    metrics = {"overall": round(overall, 1), "color": round(color, 1), "structure": round(structure, 1),
               "palette": round(palette, 1), "mean_delta_e": round(float(de_map.mean()), 2),
               "palette_delta_e": round(pd, 2)}
    # Side-by-side: PDF | render | heat map of ΔE over the page in grey.
    pw, ph = 640, 360
    heat = np.clip(de_map / 40.0, 0, 1)
    heat_img = Image.fromarray((np.stack([heat, np.zeros_like(heat), np.zeros_like(heat)], -1) * 255).astype("uint8"))
    heat_img = heat_img.resize((pw, ph), Image.BILINEAR)
    base = a.convert("L").convert("RGB").resize((pw, ph))
    overlay = Image.blend(base, heat_img, 0.55)
    sheet = Image.new("RGB", (pw * 3 + 20, ph + 28), "white")
    for i, (im, label) in enumerate([(a.resize((pw, ph)), "PDF page"), (b.resize((pw, ph)), "render"),
                                     (overlay, f"colour diff (dE), overall {metrics['overall']}")]):
        sheet.paste(im, (i * (pw + 10), 28))
        ImageDraw.Draw(sheet).text((i * (pw + 10) + 4, 8), label, fill="black")
    return metrics, sheet


def cmd_compare(a) -> int:
    pages, renders, out = Path(a.pages), Path(a.renders), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mapping = json.loads(Path(a.map).read_text())
    results, sheets, missing = [], [], []
    gap_fill = [lid for lid, page in mapping.items() if page is None]
    for layout, page in mapping.items():
        if page is None:  # gap-fill layout: style-only review, no source page
            continue
        page_png = pages / f"page-{int(page):02d}.png"
        render_png = renders / f"{layout}__sample.png"
        if not page_png.exists() or not render_png.exists():
            missing.append(layout)
            results.append({"layout": layout, "page": page, "error": "missing page or render png"})
            continue
        metrics, sheet = compare_pair(page_png, render_png)
        sheet_path = out / f"{layout}.png"
        sheet.save(sheet_path)
        sheets.append((sheet_path, f"{layout} ← p{page}"))
        results.append({"layout": layout, "page": int(page), **metrics, "png": str(sheet_path)})
    scored = [r for r in results if "overall" in r]
    summary = {"pairs": results, "gap_fill": gap_fill,
               "mean_overall": round(sum(r["overall"] for r in scored) / len(scored), 1) if scored else None}
    (out / "compare.json").write_text(json.dumps(summary, indent=1))
    if sheets:
        stack(sheets, out / "compare-sheet.png")
    for r in sorted(scored, key=lambda r: r["overall"]):
        print(f"  {r['overall']:5.1f}  {r['layout']} ← p{r['page']}  (colour {r['color']}, structure "
              f"{r['structure']}, palette {r['palette']})")
    for m in missing:
        print(f"  missing  {m}: no page PNG or no {m}__sample.png")
    if gap_fill:
        print(f"  gap-fill (no page, reviewer only): {', '.join(gap_fill)}")
    print(f"mean overall {summary['mean_overall']} · wrote {out}/compare.json compare-sheet.png")
    return 1 if missing else 0


# ------------------------------------------------------------------ gate

def cmd_gate(a) -> int:
    reasons = []
    v = json.loads(Path(a.validate).read_text())
    errs = [i for i in v.get("items", []) if i.get("level") == "error"]
    reasons += [f"validator: {e['layout']}: {e['message']}" for e in errs[:20]]
    rep = json.loads(Path(a.render).read_text())
    rendered = []
    for r in rep.get("results", []):
        if r.get("variant") == "sample":
            rendered.append(r["layout"])
        reasons += [f"render {r['layout']} [{r['variant']}]: {i}" for i in r.get("issues", [])]
    card = json.loads(Path(a.scorecard).read_text())
    scored = {}
    for entry in card.get("layouts", []):
        scored[entry.get("layout")] = entry
        for dim, s in (entry.get("scores") or {}).items():
            if not isinstance(s, (int, float)) or s < a.min:
                reasons.append(f"review {entry.get('layout')}: {dim} = {s} (< {a.min})")
    for lid in rendered:
        if lid not in scored:
            reasons.append(f"review: layout {lid} was rendered but not scored")
    for dim, s in ((card.get("overall") or {}).get("scores") or {}).items():
        if not isinstance(s, (int, float)) or s < a.min:
            reasons.append(f"review overall: {dim} = {s} (< {a.min})")
    if a.compare:
        cmp = json.loads(Path(a.compare).read_text())
        for p in cmp.get("pairs", []):
            if "error" in p:
                reasons.append(f"compare {p['layout']}: {p['error']}")
            elif p["overall"] < a.min_metric:
                reasons.append(f"compare {p['layout']} ← p{p['page']}: overall {p['overall']} (< {a.min_metric})")
    if reasons:
        print("FAIL:")
        for r in reasons:
            print(f"  - {r}")
        return 1
    print(f"PASS: validator clean, 0 render issues, every layout reviewed >= {a.min}, "
          f"every compared pair >= {a.min_metric}")
    return 0


# ------------------------------------------------------------------ sheets

def contact_sheet(items: list[tuple[Path, str]], dest: Path, cols: int = 4) -> None:
    tw, th, pad = 320, 180, 24
    rows = (len(items) + cols - 1) // cols or 1
    sheet = Image.new("RGB", (cols * (tw + 10) + 10, rows * (th + pad + 10) + 10), "white")
    d = ImageDraw.Draw(sheet)
    for i, (png, label) in enumerate(items):
        x, y = 10 + (i % cols) * (tw + 10), 10 + (i // cols) * (th + pad + 10)
        d.text((x, y + 4), label, fill="black")
        sheet.paste(Image.open(png).convert("RGB").resize((tw, th)), (x, y + pad))
    sheet.save(dest)


def stack(items: list[tuple[Path, str]], dest: Path, width: int = 1200) -> None:
    ims = []
    for png, _ in items:
        im = Image.open(png).convert("RGB")
        ims.append(im.resize((width, round(im.height * width / im.width))))
    sheet = Image.new("RGB", (width, sum(i.height + 8 for i in ims)), "white")
    y = 0
    for im in ims:
        sheet.paste(im, (0, y))
        y += im.height + 8
    sheet.save(dest)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pdftpl.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest="cmd", required=True)
    p = s.add_parser("extract")
    p.add_argument("pdf")
    p.add_argument("--out", required=True)
    p.add_argument("--max-pages", type=int, default=40)
    p.add_argument("--group-threshold", type=float, default=0.06,
                   help="mean blurred-grey difference under which two pages share a design")
    p.set_defaults(fn=cmd_extract)
    p = s.add_parser("compare")
    p.add_argument("pages", help="extract/pages directory")
    p.add_argument("renders", help="render_layouts.mjs --out directory")
    p.add_argument("--map", required=True, help='JSON {"layout_id": page_number}')
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_compare)
    p = s.add_parser("gate")
    p.add_argument("--validate", required=True, help="validate_layout.py --json output")
    p.add_argument("--render", required=True, help="render_layouts.mjs report.json")
    p.add_argument("--scorecard", required=True, help="reviewer scorecard JSON")
    p.add_argument("--compare", help="compare.json (optional guardrail)")
    p.add_argument("--min", type=int, default=4)
    p.add_argument("--min-metric", type=float, default=55)
    p.set_defaults(fn=cmd_gate)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
