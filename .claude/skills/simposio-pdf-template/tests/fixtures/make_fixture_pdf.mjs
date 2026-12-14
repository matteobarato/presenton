#!/usr/bin/env node
// Build tests/fixtures/brand.pdf: a 4-page 1280x720 "brand deck" with a known palette and a
// vendored font (Lato Bold + Regular), used by test_pdftpl.py and the eval.
//
//   node .claude/skills/simposio-pdf-template/tests/fixtures/make_fixture_pdf.mjs [out.pdf]
//
// Known values the tests assert: background #F5F1E8, ink #1B2A41, accent #E4572E,
// secondary #2A9D8F, card #FFFFFF. Pages 1 and 4 share one design (cover), 2 and 3 differ.
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '../../../../..');
const req = createRequire(path.join(REPO, 'frontend', 'package.json'));
const pw = await import(pathToFileURL(req.resolve('playwright')).href);
const chromium = pw.chromium ?? pw.default?.chromium;
const out = path.resolve(process.argv[2] ?? path.join(HERE, 'brand.pdf'));
const LATO = path.join(REPO, 'frontend/public/vendor/fonts/sans_serif/lato');
const font = (f) => `data:font/ttf;base64,${fs.readFileSync(path.join(LATO, f)).toString('base64')}`;

const cover = (title, sub) => `
<section class="page cover">
  <div class="band"></div>
  <h1>${title}</h1>
  <p class="sub">${sub}</p>
  <div class="rule"></div>
</section>`;

const html = `<!doctype html><html><head><style>
@font-face { font-family: 'Lato'; font-weight: 400; src: url(${font('Lato-Regular.ttf')}); }
@font-face { font-family: 'Lato'; font-weight: 700; src: url(${font('Lato-Bold.ttf')}); }
@page { size: 1280px 720px; margin: 0; }
* { margin: 0; box-sizing: border-box; }
body { font-family: 'Lato'; color: #1B2A41; }
.page { width: 1280px; height: 720px; position: relative; background: #F5F1E8; overflow: hidden; page-break-after: always; }
.cover .band { position: absolute; left: 0; top: 0; width: 420px; height: 720px; background: #1B2A41; }
.cover h1 { position: absolute; left: 480px; top: 220px; width: 720px; font-size: 64px; font-weight: 700; line-height: 1.1; }
.cover .sub { position: absolute; left: 480px; top: 420px; width: 640px; font-size: 24px; line-height: 1.4; }
.cover .rule { position: absolute; left: 480px; top: 380px; width: 120px; height: 8px; background: #E4572E; }
.bullets h2, .cards h2 { position: absolute; left: 80px; top: 64px; font-size: 44px; font-weight: 700; }
.bullets .accent { position: absolute; left: 80px; top: 132px; width: 80px; height: 6px; background: #E4572E; }
.bullets ul { position: absolute; left: 80px; top: 190px; width: 640px; font-size: 26px; line-height: 1.6; padding-left: 28px; }
.bullets .side { position: absolute; right: 0; top: 0; width: 400px; height: 720px; background: #2A9D8F; }
.cards .row { position: absolute; left: 80px; top: 200px; display: flex; gap: 40px; }
.cards .card { width: 346px; height: 380px; background: #FFFFFF; border-top: 10px solid #E4572E; padding: 32px; }
.cards .card b { display: block; font-size: 56px; font-weight: 700; color: #2A9D8F; }
.cards .card span { display: block; margin-top: 16px; font-size: 22px; line-height: 1.4; }
</style></head><body>
${cover('Northwind Field Report 2026', 'How regional crews cut response times by a third in twelve months')}
<section class="page bullets">
  <h2>What changed this year</h2><div class="accent"></div>
  <ul><li>Crews dispatched from three regional hubs</li><li>Live map of open work orders</li>
  <li>Spare parts staged before the season</li><li>Weekly review of every late job</li></ul>
  <div class="side"></div>
</section>
<section class="page cards">
  <h2>Results at a glance</h2>
  <div class="row">
    <div class="card"><b>-34%</b><span>Average response time across all regions</span></div>
    <div class="card"><b>92%</b><span>Jobs closed on the first visit</span></div>
    <div class="card"><b>4.7</b><span>Customer rating out of five</span></div>
  </div>
</section>
${cover('Thank you', 'Questions and next steps for the 2027 rollout')}
</body></html>`;

const browser = await chromium.launch();
const page = await browser.newPage();
await page.setContent(html, { waitUntil: 'load' });
await page.evaluate(() => document.fonts.ready);
await page.pdf({ path: out, width: '1280px', height: '720px', printBackground: true });
await browser.close();
console.log(`wrote ${out}`);
