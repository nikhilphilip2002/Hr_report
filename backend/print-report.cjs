const { chromium } = require("playwright-core");

async function print() {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  const { html, footer } = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_PATH || undefined,
    headless: true,
  });
  try {
    const page = await browser.newPage({ javaScriptEnabled: false });
    await page.route("**/*", (route) => route.abort());
    await page.setContent(html, { waitUntil: "load" });
    const pdf = await page.pdf({
      format: "A4",
      printBackground: true,
      displayHeaderFooter: true,
      // Pages are full-bleed so chapter header bands reach the edges; the bottom margin holds the footer.
      margin: { top: "0", right: "0", bottom: "12mm", left: "0" },
      headerTemplate: "<span></span>",
      footerTemplate: footer,
    });
    await new Promise((resolve, reject) =>
      process.stdout.write(pdf, (error) => (error ? reject(error) : resolve())),
    );
  } finally {
    await browser.close();
  }
}

print().catch(() => {
  process.stderr.write("The report could not be printed with Chromium.\n");
  process.exitCode = 1;
});
