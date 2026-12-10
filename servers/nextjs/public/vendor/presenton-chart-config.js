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
    delete labels.presentonOutsideColor;
    delete labels.presentonPosition;
  }
};
