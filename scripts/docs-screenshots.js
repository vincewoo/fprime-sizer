// Regenerate the report screenshots used by the GitHub Pages guide (docs/assets/img).
//
//   node scripts/docs-screenshots.js
//
// Needs Playwright with Chromium. Reads examples/ref-undersized-report.html.
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const root = path.resolve(__dirname, "..");
const report = "file://" + path.join(root, "examples", "ref-undersized-report.html");
const dir = path.join(root, "docs", "assets", "img");

// Screenshots are saved as WebP (about half the size of PNG); Chromium does the encoding.
async function shot(page, encoder, name) {
  const png = await page.screenshot();
  const b64 = await encoder.evaluate(async (src) => {
    const img = new Image();
    img.src = "data:image/png;base64," + src;
    await img.decode();
    const c = document.createElement("canvas");
    c.width = img.naturalWidth; c.height = img.naturalHeight;
    c.getContext("2d").drawImage(img, 0, 0);
    return c.toDataURL("image/webp", 0.88).split(",")[1];
  }, png.toString("base64"));
  fs.writeFileSync(path.join(dir, name + ".webp"), Buffer.from(b64, "base64"));
}

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 });
  const encoder = await browser.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  for (const tab of ["overview", "queues", "buffers", "comqueue", "rategroups", "tables", "about"]) {
    await page.goto(report + "#" + tab);
    await page.waitForTimeout(300);
    await shot(page, encoder, tab);
  }
  // Topology: wait for the layout, then select CdhCore.health so the side panel is filled.
  await page.goto(report + "#graph");
  await page.waitForTimeout(2500);
  await page.fill("#g-search", "CdhCore.health");
  await page.waitForTimeout(800);
  await shot(page, encoder, "graph");
  // Topology with the Errors highlight on. Leave the page first: a hash-only goto keeps the search above.
  await page.goto("about:blank");
  await page.goto(report + "#graph");
  await page.waitForTimeout(2500);
  await page.click('#g-sev [data-sev="error"]');
  await page.waitForTimeout(800);
  await shot(page, encoder, "graph-errors");
  // Paths: the uplink to FileUplink, which carries pool and queue findings.
  await page.goto(report + "#paths/" + encodeURIComponent("uplink:Ref.comDriver:FileHandling.fileUplink"));
  await page.waitForTimeout(300);
  await page.evaluate(() => { const l = document.querySelector(".lane-wrap"); l.scrollLeft = l.scrollWidth; });
  await shot(page, encoder, "paths");
  // The unmodified Ref report, for its card on the landing and examples pages.
  await page.goto("file://" + path.join(root, "examples", "ref-report.html") + "#overview");
  await page.waitForTimeout(300);
  await shot(page, encoder, "ref-overview");
  // Dark theme overview of the undersized report.
  await page.goto(report + "#overview");
  await page.click("#theme-btn");
  await page.waitForTimeout(300);
  await shot(page, encoder, "overview-dark");
  await browser.close();
  if (errors.length) { console.error(errors); process.exit(1); }
  console.log("screenshots written to docs/assets/img");
})();
