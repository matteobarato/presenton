import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../..', import.meta.url));
const requireFrontend = createRequire(path.join(root, 'frontend/package.json'));
const requireVite = createRequire(requireFrontend.resolve('vite'));
const { build } = requireVite('esbuild');
const dir = process.argv[2];
if (!dir) throw new Error('Pass the directory for render fixtures');
await mkdir(dir, { recursive: true });
const renderer = path.join(root, 'servers/nextjs/shared/slide-renderer/lib');
const [{templateV2UiToHtmlFragment, templateV2ChartScripts}, {buildSmartExportFrame}] = await Promise.all(['template-v2-json-to-html', 'smart-html'].map(async entry => {
  const b = await build({ entryPoints: [path.join(renderer, entry + '.ts')], nodePaths: [path.join(root, 'frontend/node_modules')], bundle: true, write: false, platform: 'node', format: 'esm' });
  return import('data:text/javascript;base64,' + Buffer.from(b.outputFiles[0].contents).toString('base64'));
}));
const ui = { elements: [
  { type: 'container', position: { x: 100, y: 80 }, size: { width: 566.86, height: 155 },
    fill: { color: '#EDF2FC', opacity: 1 }, padding: { left: 27.2, right: 27, top: 20, bottom: 18 },
    child: { type: 'text', font: { family: 'Arial', size: 24, color: '#111111' },
        runs: [{ text: 'Il testo lungo di questa card deve andare a capo nello stesso punto della preview e del video, lasciando completamente visibile il riquadro a destra.' }] } },
  { type: 'container', position: { x: 679, y: 80 }, size: { width: 180, height: 155 }, fill: { color: '#5180CC', opacity: 1 } },
  { type: 'chart', chartType: 'bar', position: { x: 100, y: 295 }, size: { width: 400, height: 180 },
    categories: ['A', 'B'], series: [{ name: 'Values', values: [1234, 4200] }] },
]};
const smart = '<div style="width:1280px;height:720px;background:#ca4444"><h1 style="font:400 36px Arial">Smart</h1></div>';
await writeFile(path.join(dir, 'slides.json'), JSON.stringify({ chart_scripts: templateV2ChartScripts(), slides: [ {html: templateV2UiToHtmlFragment(ui,{annotateElements:true})}, {html: buildSmartExportFrame(smart,{})} ] }));

if (process.env.HYPERFRAMES_BROWSER_PATH) {
  const { chromium } = requireFrontend('@playwright/test');
  const { createServer } = requireFrontend('vite');
  const server = await createServer({
    root: path.join(root, 'frontend'),
    configFile: path.join(root, 'frontend/vite.config.ts'),
    server: { host: '127.0.0.1', port: 0, hmr: false },
    plugins: [{
      name: 'parity-slide-view',
      resolveId(id) { if (id === '/parity-entry.ts') return path.join(root, 'frontend/parity-entry.ts'); },
      load(id) {
        if (id !== path.join(root, 'frontend/parity-entry.ts')) return;
        return `
          import { createApp } from 'vue';
          import SlideView from '/src/render/SlideView.vue';
          import { i18n } from '/src/i18n/index.ts';
          import '/src/styles/base.css';
          const slides = ${JSON.stringify([{ id: 'template', ui }, { id: 'smart', html_content: smart }])};
          createApp(SlideView, {
            slide: slides[Number(location.search.slice(1))], scale: 1,
            onRendered: () => { window.parityReady = true; },
            onError: message => { window.parityError = message; },
          }).use(i18n).mount('#slide');
        `;
      },
      configureServer(vite) {
        vite.middlewares.use('/parity.html', (_request, response) => {
          response.setHeader('content-type', 'text/html');
          response.end('<!doctype html><style>body{margin:0}</style><div id="slide"></div><script type="module" src="/parity-entry.ts"></script>');
        });
      },
    }],
  });
  let browser;
  try {
    await server.listen();
    browser = await chromium.launch({ executablePath: process.env.HYPERFRAMES_BROWSER_PATH });
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
    page.on('pageerror', error => console.error(error));
    for (const [index, filename] of ['preview.png', 'preview-smart.png'].entries()) {
      await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/parity.html?${index}`);
      await page.waitForFunction(() => window.parityReady || window.parityError);
      const error = await page.evaluate(() => window.parityError);
      if (error) throw new Error(error);
      const frame = index === 1 ? page.frames().find(item => item.parentFrame()) : page.mainFrame();
      await frame.evaluate(async () => {
        const faces = await document.fonts.load('24px Arial');
        if (!faces.some(face => face.status === 'loaded')) throw new Error('Arial font did not load');
      });
      if (index === 0) {
        const chart = page.locator('canvas[data-presenton-chart-rendered="true"]');
        if (await chart.count() !== 1) throw new Error('Template chart did not render');
      }
      await page.screenshot({path: path.join(dir, filename)});
    }
  } finally {
    await browser?.close();
    await server.close();
  }
}
