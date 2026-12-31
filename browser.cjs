// Optional check for the static gallery. Production pages use no JavaScript.
const { chromium, firefox, webkit } = require("playwright");
const { pathToFileURL } = require("node:url");
const { resolve } = require("node:path");
const assert = require("node:assert/strict");
async function check(engine) {
  const browser = await engine.launch(
    engine === chromium && process.env.CHROME_CHANNEL
      ? { channel: process.env.CHROME_CHANNEL }
      : {},
  );
  try {
    const page = await browser.newPage({
      javaScriptEnabled: false,
      viewport: { width: 1200, height: 977 },
    });
    page.setDefaultTimeout(5000);
    const requests = [];
    page.on("request", (r) => {
      if (/^https?:/.test(r.url())) requests.push(r.url());
    });
    await page.goto(pathToFileURL(resolve("index.html")).href);
    const $ = (s) => page.locator(s);
    assert.equal(await $("tbody tr").count(), 4);
    assert.equal(await $("tbody tr").first().locator("td").nth(1).innerText(), "0");
    assert.equal(await $(".state.match").count(), 1);
    assert.match(await $(".recipe").innerText(), /force_not_null/);
    if (process.env.SAVE_PREVIEW && engine === chromium)
      await page.screenshot({ path: "preview.png" });
    console.log("PASS three-line reproduction and verified SQL");
    for (const width of [320, 412, 760, 1400]) {
      await page.setViewportSize({ width, height: 860 });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    await $("summary").first().click();
    assert.equal(await $("details[open]").count(), 2);
    console.log("PASS small screens and native disclosures with scripts off");
    for (const [link, target, phrase] of [
      ["Changed decimals", "decimals.html", "changed columns 2"],
      ["Wider records", "wider.html", "No verified query"],
      ["Late quote", "late.html", "21001"],
    ]) {
      await page.getByRole("link", { name: link }).click();
      await page.waitForURL(pathToFileURL(resolve(target)).href);
      assert.ok((await $("body").innerText()).includes(phrase));
    }
    await page.getByRole("link", { name: "Lost rows" }).click();
    await page.waitForURL(pathToFileURL(resolve("index.html")).href);
    assert.deepEqual(requests, []);
    console.log("PASS four-page navigation, offline examples and no HTTP requests");
  } finally {
    await browser.close();
  }
}
(async () => {
  for (const engine of [chromium, firefox, webkit]) {
    console.log(engine.name());
    await check(engine);
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
