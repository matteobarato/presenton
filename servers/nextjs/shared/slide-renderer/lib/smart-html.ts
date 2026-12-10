import { CHART_BROWSER_SCRIPT_URL, CHART_DATALABELS_SCRIPT_URL } from './chart-browser'
import { TAILWIND_BROWSER_SCRIPT_URL } from './tailwind-browser'
import { cssVarDeclarations, themeCssVars } from './theme'
import { templateV2FontFaceCss } from './template-v2-json-to-html'

// Same config as the old SmartHtmlSlide.tsx.
const SANITIZE_CONFIG = {
  USE_PROFILES: { html: true, svg: true, svgFilters: true },
  FORBID_TAGS: ['base', 'embed', 'form', 'iframe', 'link', 'meta', 'object', 'script', 'style'],
  FORBID_ATTR: ['autofocus', 'contenteditable', 'srcdoc'],
  ALLOW_DATA_ATTR: true,
}

/**
 * The old hook re-ran every script. Here only scripts that mention Chart are
 * re-run; the backend's normalize_smart_slide_html already strips non-chart
 * scripts, so this is a defensive narrowing.
 */
function chartScripts(html: string): string[] {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  return Array.from(doc.querySelectorAll('script'))
    .map((script) => script.textContent?.trim() ?? '')
    .filter((code) => code !== '' && /\bChart\b/.test(code))
}

// Runs inside the sandboxed iframe. `document` is a view that reports
// readyState "complete" and replays DOMContentLoaded listeners, like the old
// scoped-document wrapper did.
const CHART_RUNNER = `
(function () {
  var sources = window.__PRESENTON_SMART_CHARTS__ || [];
  if (!sources.length) return;
  async function run() {
    try { await window.presentonFontsReady; } catch { return; }
    document.body.getBoundingClientRect();
    await document.fonts.ready;
    if (!window.Chart) { window.__PRESENTON_SMART_ERROR__ = "Chart.js failed to load"; return; }
    if (window.ChartDataLabels) window.Chart.register(window.ChartDataLabels);
    var real = document;
    var scoped = new Proxy(real, {
      get: function (target, key) {
        if (key === 'readyState') return 'complete';
        if (key === 'addEventListener') {
          return function (type, listener, options) {
            if (type === 'DOMContentLoaded' && typeof listener === 'function') {
              queueMicrotask(function () { listener.call(real, new Event('DOMContentLoaded')); });
              return;
            }
            return real.addEventListener(type, listener, options);
          };
        }
        var value = Reflect.get(target, key, target);
        return typeof value === 'function' ? value.bind(target) : value;
      }
    });
    sources.forEach(function (code) {
      try {
        new Function('document', 'Chart', 'ChartDataLabels', code)(scoped, window.Chart, window.ChartDataLabels);
      } catch (error) {
        window.__PRESENTON_SMART_ERROR__ = String(error);
      }
    });
    requestAnimationFrame(function () {
      document.querySelectorAll('canvas').forEach(function (canvas) {
        var chart = window.Chart.getChart(canvas);
        if (!chart) return;
        chart.update('none');
        canvas.dataset.presentonChartRendered = 'true';
      });
    });
  }
  if (document.readyState === 'complete') run();
  else window.addEventListener('load', run);
})();
`

function embedJson(value: unknown): string {
  return JSON.stringify(value)
    .replace(/</g, '\\u003c')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029')
}

type SmartOptions = { fonts?: unknown; theme?: unknown; parentFonts?: boolean }

function smartDocument(body: string, opts: SmartOptions, purifier = ''): string {
  const vars = cssVarDeclarations(themeCssVars(opts.theme))
  const css = templateV2FontFaceCss(opts.fonts, opts.theme)
  // An opaque sandbox cannot fetch authenticated fonts from the page origin.
  // The host supplies its declared fonts; blob URLs live only in this frame.
  const fonts = opts.parentFonts ? `<script>
window.presentonFontsReady = new Promise((resolve, reject) => {
  function receive(event) {
    if (event.source !== parent || !event.data?.presentonFontResponse) return;
    window.removeEventListener('message', receive);
    if (event.data.error) { reject(new Error(event.data.error)); return; }
    let css = ${embedJson(css)};
    for (const [url, blob] of event.data.fonts) css = css.split('url("' + url + '")').join('url("' + URL.createObjectURL(blob) + '")');
    const style = document.createElement('style');
    style.textContent = css;
    document.head.append(style);
    resolve();
  }
  window.addEventListener('message', receive);
  parent.postMessage({ presentonFontRequest: true }, '*');
});
window.presentonFontsReady.catch(() => {});
</script>` : `<style>${css.replaceAll('</style', '<\\/style')}</style>`
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=1280, initial-scale=1">
${fonts}
${purifier}<script src="${TAILWIND_BROWSER_SCRIPT_URL}"></script>
<script src="${CHART_BROWSER_SCRIPT_URL}"></script>
<script src="${CHART_DATALABELS_SCRIPT_URL}"></script>
<style>
:root{${vars}}
html,body{width:1280px;height:720px;min-width:1280px;min-height:720px;margin:0;overflow:hidden;background:#fff}
*{box-sizing:border-box}
</style>
</head>
<body>${body}<script>${CHART_RUNNER}</script>
<script>
window.addEventListener('load', async function () {
  try {
    await window.presentonFontsReady;
    document.body.getBoundingClientRect();
    await document.fonts.ready;
    await Promise.all(Array.from(document.images, image => image.decode()));
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const font = Array.from(document.fonts).find(face => face.status === 'error');
    if (font) throw new Error('Font could not be loaded: ' + font.family);
    if (window.__PRESENTON_SMART_ERROR__) throw new Error(window.__PRESENTON_SMART_ERROR__);
    parent.postMessage({ presentonSmartReady: true }, '*');
  } catch (error) {
    parent.postMessage({ presentonSmartReady: false, error: String(error) }, '*');
  }
});
</script></body>
</html>`
}

export function buildSmartSrcdoc(
  html: string,
  opts: SmartOptions,
  sanitize: (html: string, config: typeof SANITIZE_CONFIG) => string,
): string {
  return smartDocument(
    sanitize(html, SANITIZE_CONFIG) +
    `<script>window.__PRESENTON_SMART_CHARTS__=${embedJson(chartScripts(html))}</script>`,
    opts,
  );
}

function escapeMarkup(html: string): string {
  return html.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
}

/** Server markup is sanitized in its own browser frame using the preview's policy. */
export function buildSmartExportFrame(html: string, opts: SmartOptions): string {
  const boot = `<textarea hidden id="presenton-smart-source">${escapeMarkup(html)}</textarea><script>
    try {
      const element = document.getElementById('presenton-smart-source');
      const raw = element.value;
      element.remove();
      const parsed = new DOMParser().parseFromString(raw, 'text/html');
      window.__PRESENTON_SMART_CHARTS__ = Array.from(parsed.querySelectorAll('script'))
        .map(script => script.textContent.trim()).filter(code => /\\bChart\\b/.test(code));
      document.body.insertAdjacentHTML('afterbegin', DOMPurify.sanitize(raw, ${embedJson(SANITIZE_CONFIG)}));
    } catch (error) {
      window.__PRESENTON_SMART_ERROR__ = String(error);
    }
  </script>`;
  const doc = smartDocument(boot, opts, '<script src="/vendor/dompurify/purify.min.js"></script>');
  return `<iframe data-presenton-smart sandbox="allow-scripts" srcdoc="${escapeMarkup(doc)}" style="display:block;width:1280px;height:720px;border:0"></iframe>`;
}
