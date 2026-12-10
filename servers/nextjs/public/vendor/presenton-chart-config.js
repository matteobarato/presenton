// Browser entry shared by the editor's shadow root and captured HTML scenes.
window.presentonLoadChartFonts = async function loadChartFonts() {
  if (!document.fonts) return;
  await Promise.all([400, 600, 700].map(weight => document.fonts.load(`${weight} 16px Manrope`)));
};

window.presentonPrepareTemplateChartConfig = function prepareTemplateChartConfig(config) {
  const options = config.options ??= {};
  Object.assign(options, { animation: false, responsive: false, maintainAspectRatio: false });
  const compact = new Intl.NumberFormat("en", { notation: "compact" });

  function numeric(raw) {
    return Number(raw?.y ?? raw?.value ?? raw?.data ?? raw);
  }
  function format(value) {
    if (!Number.isFinite(value)) return "";
    return Math.abs(value) >= 1000 ? compact.format(value) : String(Math.round(value * 10) / 10);
  }

  for (const scale of Object.values(options.scales ?? {})) {
    for (const ticks of [scale.ticks, scale.r?.ticks]) {
      if (!ticks?.presentonFormat) continue;
      ticks.callback = value => Number.isFinite(Number(value)) ? format(Number(value)) : String(value);
      delete ticks.presentonFormat;
    }
  }
  for (const dataset of config.data?.datasets ?? []) {
    const radius = dataset.presentonBarRadius;
    if (!radius) continue;
    const size = Number.isFinite(Number(radius.radius)) ? Number(radius.radius) : 7;
    dataset.borderRadius = context => {
      const positive = numeric(context.raw) >= 0;
      const left = radius.horizontal && !positive;
      const right = radius.horizontal && positive;
      const top = !radius.horizontal && positive;
      const bottom = !radius.horizontal && !positive;
      return {
        topLeft: left || top ? size : 0, topRight: right || top ? size : 0,
        bottomLeft: left || bottom ? size : 0, bottomRight: right || bottom ? size : 0,
      };
    };
    delete dataset.presentonBarRadius;
  }
  const labels = options.plugins?.datalabels;
  if (labels) {
    labels.formatter = raw => format(numeric(raw));
    const position = labels.presentonPosition ?? "top";
    const outsideColor = labels.presentonOutsideColor || labels.color || "#475467";
    // A label drawn on a bar or slice takes white or dark text, whichever reads better on its fill.
    labels.color = context => {
      if (position === "outside") return outsideColor;
      const type = String(context.chart.getDatasetMeta(context.datasetIndex)?.type ?? "");
      if (!["bar", "pie", "doughnut", "polarArea"].includes(type)) return outsideColor;
      const fill = context.dataset?.backgroundColor;
      return contrastTextColor(Array.isArray(fill) ? fill[context.dataIndex] : fill, outsideColor);
    };
    delete labels.presentonOutsideColor;
    delete labels.presentonPosition;
  }
};

function parseColor(color) {
  if (typeof color !== "string") return null;
  const hex = color.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
  if (hex) {
    const raw = hex[1].length === 3 ? [...hex[1]].map(ch => ch + ch).join("") : hex[1];
    const value = Number.parseInt(raw, 16);
    return [(value >> 16) & 255, (value >> 8) & 255, value & 255, 1];
  }
  const rgb = color.match(/^rgba?\(([^)]+)\)$/i);
  if (!rgb) return null;
  const channels = rgb[1].split(",").map(part => Number(part.trim()));
  if (channels.length < 3 || channels.slice(0, 3).some(Number.isNaN)) return null;
  const clamp = (value, max) => Math.min(Math.max(value, 0), max);
  return [clamp(channels[0], 255), clamp(channels[1], 255), clamp(channels[2], 255),
    clamp(Number.isFinite(channels[3]) ? channels[3] : 1, 1)];
}

function luminance(channels) {
  const [r, g, b] = channels.map(channel => {
    const value = channel / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return r * 0.2126 + g * 0.7152 + b * 0.0722;
}

function contrastTextColor(fill, fallback) {
  const color = parseColor(fill);
  if (!color) return fallback;
  // A translucent fill is seen over the white slide.
  const background = luminance(color.slice(0, 3).map(channel => channel * color[3] + 255 * (1 - color[3])));
  const contrast = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  return contrast(background, 1) >= contrast(background, luminance([16, 24, 40])) ? "#FFFFFF" : "#101828";
}
