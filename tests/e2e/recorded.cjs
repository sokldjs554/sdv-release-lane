// Check the recorded demo (static files only): node tests/e2e/recorded.cjs http://127.0.0.1:8080 shots/
const { chromium } = require("playwright");
const { mkdirSync } = require("node:fs");

async function main() {
  const [base, shots = "shots"] = process.argv.slice(2);
  mkdirSync(shots, { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
  const errors = [];
  // The page first asks for a live server; a static host answers 404 and the page falls back to files.
  page.on("console", (m) => m.type() === "error" && !m.text().includes("status of 404") && errors.push(m.text().slice(0, 200)));
  page.on("pageerror", (e) => errors.push(`page: ${e.message}`));
  const missing = [];
  page.on("response", (r) => r.status() >= 400 && !r.url().includes("/api/") && missing.push(r.url()));
  const expect = (ok, what) => { if (!ok) throw new Error(`expected ${what}`); console.log("ok  ", what); };
  const text = (selector) => page.locator(selector).first().innerText();

  await page.goto(base);
  await page.waitForSelector(".track");
  expect((await page.locator(".lane-item").count()) === 14, "14 prepared lanes");
  expect((await text(".mode")).includes("기록 재생"), "recorded mode badge");

  await page.click('[data-act="lane"][data-id="C07"]');
  await page.click('[data-act="source"][data-id="C07/converts-everything"]');
  await page.waitForSelector(".diffv .add");
  await page.click('[data-act="go-verify"]');
  expect((await text('[data-act="run"]')).includes("기록 보기"), "the button says it opens a record, not a run");
  await page.click('[data-act="run"]');
  await page.waitForSelector(".verdicts");
  expect((await text(".answer")).includes("배포할 수 없습니다"), "recorded run of the wrong fix is held");
  expect((await text(".stamp")).includes("저장된 결과"), "result is marked as stored, not executed");
  const before = await page.locator(".cell .half").count();
  await page.check('[data-change="env"][data-id="vss6.1+kdb0.7.2"]');
  await page.check('[data-change="env"][data-id="vss4.0+kdb0.4.4"]');
  await page.waitForFunction((n) => document.querySelectorAll(".cell .half").length === n, before + 4);
  expect((await page.locator(".cell .half").count()) === before + 4, "choosing more combinations shows their recorded results");
  await page.screenshot({ path: `${shots}/r1-verify.png`, fullPage: true });

  await page.click('[data-act="tab"][data-id="patch"]');
  await page.click('[data-act="source"][data-id="C07/reference"]');
  await page.waitForSelector(".diffv .add");
  await page.click('[data-act="go-verify"]');
  await page.click('[data-act="run"]');
  await page.waitForSelector(".verdicts");
  expect((await text(".answer")).includes("배포할 수 있습니다"), "a different patch shows a different recorded result");

  await page.click('[data-act="tab"][data-id="release"]');
  await page.waitForFunction(() => document.body.innerText.includes("자동 복구"), null, { timeout: 10000 }).catch(() => {});
  expect((await page.locator("body").innerText()).includes("자동 복구"), "recorded release story shows the rollback");
  await page.screenshot({ path: `${shots}/r2-release.png`, fullPage: true });

  await page.click('[data-view="experiments"]');
  await page.waitForSelector("table");
  await page.screenshot({ path: `${shots}/r3-experiments.png`, fullPage: true });
  await page.click('[data-view="ledger"]');
  await page.waitForFunction(() => document.body.innerText.includes("해시 사슬"), null, { timeout: 10000 }).catch(() => {});
  await page.screenshot({ path: `${shots}/r4-ledger.png`, fullPage: true });
  expect((await page.locator("body").innerText()).includes("해시 사슬 온전함"), "recorded ledger chain intact");
  expect(missing.length === 0, `no missing files ${JSON.stringify(missing.slice(0, 3))}`);
  expect(errors.length === 0, `no console errors ${JSON.stringify(errors)}`);
  await browser.close();
}

main().catch((error) => { console.error("FAILED:", error.message); process.exit(1); });
