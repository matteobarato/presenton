import { createHash } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { GET as loadSvg } from "@/app/api/update-svg/route";
import { slideKind } from "@/shared/slide-renderer/lib/slide-kind";
import { buildSmartExportFrame } from "@/shared/slide-renderer/lib/smart-html";

import {
  hasTemplateV2RenderableUi,
  templateV2BackgroundHtml,
  templateV2AnimationTargets,
  templateV2AvatarLayersHtmlFragments,
  templateV2ChartScripts,
  templateV2UiHasChart,
  templateV2UiToHtmlFragment,
  TEMPLATE_V2_HTML_HEIGHT,
  TEMPLATE_V2_HTML_WIDTH,
} from "@/lib/template-v2-json-to-html";

/**
 * Template-v2 slides as standalone HTML fragments, for the animated video
 * render. The HTML is produced by the same generator the PDF export uses, so
 * the last frame of every slide's entrance animation is the slide exactly as
 * it exports. Every top-level element is wrapped in a `data-hf-el` layer and
 * described in `elements`, which is what the animation plan targets.
 *
 * Slides without a renderable `ui` come back with `html: null`; the video
 * service renders those as still frames instead.
 *
 * A slide with content layered over its video placeholder also comes with
 * `avatar_layers`: the slide split at the placeholder, so the avatar can play
 * between the two halves. Null for every other slide.
 */

function getFastApiBaseUrl(): string {
  const internal = process.env.FAST_API_INTERNAL_URL?.trim();
  if (internal) {
    return internal.replace(/\/+$/, "");
  }

  const configured = process.env.NEXT_PUBLIC_FAST_API?.trim();
  if (configured) {
    return configured.replace(/\/+$/, "");
  }

  return "http://127.0.0.1:8000";
}

type PresentationPayload = {
  fonts?: unknown;
  theme?: unknown;
  slides?: Array<Record<string, unknown>>;
};

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  const { id } = await context.params;
  if (!id) {
    return NextResponse.json(
      { detail: "Missing presentation id" },
      { status: 400 }
    );
  }

  // Authorization is FastAPI's: the caller's cookie is forwarded as-is, and
  // without one the presentation fetch is only allowed when auth is off.
  const exportCookie = request.headers.get("x-export-cookie")?.trim();

  let presentation: PresentationPayload;
  try {
    const response = await fetch(
      `${getFastApiBaseUrl()}/api/v1/ppt/presentation/${id}`,
      {
        method: "GET",
        headers: exportCookie ? { Cookie: exportCookie } : {},
        cache: "no-store",
      }
    );
    if (!response.ok) {
      return new NextResponse(await response.text(), {
        status: response.status,
        headers: {
          "Content-Type":
            response.headers.get("content-type") ?? "application/json",
          "Cache-Control": "no-store",
        },
      });
    }
    presentation = (await response.json()) as PresentationPayload;
  } catch (error) {
    console.error("[video-composition] Failed to fetch presentation", error);
    return NextResponse.json(
      { detail: "Failed to fetch presentation data" },
      { status: 500 }
    );
  }

  return NextResponse.json(composeSlides(presentation, "animation-planning"), { headers: { "Cache-Control": "no-store" } });
}

/** Compile the input snapshot already read by the authenticated FastAPI job. */
export async function POST(request: NextRequest) {
  const snapshot = (await request.json()) as PresentationPayload;
  if (!snapshot || !Array.isArray(snapshot.slides)) {
    return NextResponse.json({ detail: "Missing slide snapshot" }, { status: 400 });
  }
  const composition = composeSlides(snapshot, "capture");
  const icons = new Map<string, string>();
  async function materialize(html: string | null, slideIndex: number) {
    if (!html) return html;
    const references = new Set(Array.from(html.matchAll(/src="(\/api\/update-svg\?[^"]+)"/g), (match) => match[1]));
    for (const reference of references) {
      if (!icons.has(reference)) {
        const path = reference.replaceAll("&amp;", "&");
        const response = await loadSvg(new Request(new URL(path, request.url)));
        if (!response.ok) throw new Error(`Slide ${slideIndex + 1}: SVG icon could not be loaded`);
        icons.set(reference, `data:image/svg+xml;base64,${Buffer.from(await response.arrayBuffer()).toString("base64")}`);
      }
      html = html.replaceAll(`src="${reference}"`, `src="${icons.get(reference)}"`);
    }
    return html;
  }

  try {
    for (const [index, slide] of composition.slides.entries()) {
      slide.html = await materialize(slide.html, index);
      if (slide.avatar_layers) {
        const below = await materialize(slide.avatar_layers.below, index);
        const above = await materialize(slide.avatar_layers.above, index);
        if (below && above) slide.avatar_layers = { below, above };
      }
    }
  } catch (error) {
    return NextResponse.json({ detail: error instanceof Error ? error.message : "Could not load a slide icon" }, { status: 422 });
  }
  return NextResponse.json(composition, { headers: { "Cache-Control": "no-store" } });
}

function composeSlides(presentation: PresentationPayload, purpose: "animation-planning" | "capture") {
  const slides = [...(presentation.slides ?? [])].sort(
    (a, b) => Number(a.index ?? 0) - Number(b.index ?? 0)
  );
  let hasChart = false;
  const renderedSlides = slides.map((slide) => {
    const ui = slide.ui;
    const kind = slideKind(slide);
    const smart = kind === "smart";
    const renderable = !smart && hasTemplateV2RenderableUi(ui);
    const options = { fonts: presentation.fonts, theme: presentation.theme, annotateElements: true };
    let html = renderable ? templateV2UiToHtmlFragment(ui, options) : null;
    if (purpose === "capture" && !html) {
      if (smart) html = buildSmartExportFrame(slide.html_content as string, options);
      else if (kind === "blank" || kind === "template") html = templateV2BackgroundHtml(ui);
    }
    const elements = renderable ? templateV2AnimationTargets(ui) : [];
    const legacyHtml = elements.some(({ kind }) => kind === "video")
      ? templateV2UiToHtmlFragment(ui, { ...options, legacyAnimationAnnotations: true })
      : null;
    if (renderable && templateV2UiHasChart(ui)) hasChart = true;
    return {
      id: slide.id ?? null,
      index: slide.index ?? null,
      html,
      animatable: renderable,
      elements,
      legacy_html_hash: legacyHtml ? createHash("sha256").update(legacyHtml).digest("hex") : null,
      avatar_layers: renderable ? templateV2AvatarLayersHtmlFragments(ui, options) : null,
    };
  });

  return {
    width: TEMPLATE_V2_HTML_WIDTH,
    height: TEMPLATE_V2_HTML_HEIGHT,
    chart_scripts: hasChart ? templateV2ChartScripts() : null,
    slides: renderedSlides,
  };
}
