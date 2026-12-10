#!/usr/bin/env node
// HTML -> PDF (A4 가로) 변환과 넘침 검사.
//   node render_pdf.cjs <in.html> <out.pdf>
// 표준 출력에 JSON 한 줄: {"pages": N, "overflow": [{"page": 7, "dy": 23, "dx": 0}], "missingFonts": [...]}
// .body 영역을 넘친 쪽만 overflow 에 담긴다. 넘친 쪽은 내용을 줄이거나 두 쪽으로 나눠야 한다.
const path = require('path');
const { chromium } = require('playwright');

(async () => {
  const [inp, outp] = process.argv.slice(2);
  if (!inp || !outp) {
    console.error('usage: render_pdf.cjs in.html out.pdf');
    process.exit(2);
  }
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.goto('file://' + path.resolve(inp), { waitUntil: 'networkidle' });
  await page.evaluate(() => document.fonts.ready);
  const report = await page.evaluate(() => {
    const out = [];
    const pages = [...document.querySelectorAll('.page')];
    pages.forEach((pg, i) => {
      for (const b of pg.querySelectorAll('.fit')) {
        const dy = b.scrollHeight - b.clientHeight;
        const dx = b.scrollWidth - b.clientWidth;
        if (dy > 2 || dx > 2) out.push({ page: i + 1, dy, dx });
      }
    });
    const loaded = [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family);
    return { pages: pages.length, overflow: out, fonts: [...new Set(loaded)] };
  });
  await page.pdf({
    path: outp,
    width: '297mm',
    height: '210mm',
    printBackground: true,
    margin: { top: 0, right: 0, bottom: 0, left: 0 },
    preferCSSPageSize: true,
  });
  await browser.close();
  console.log(JSON.stringify(report));
})().catch(e => {
  console.error(e);
  process.exit(1);
});
