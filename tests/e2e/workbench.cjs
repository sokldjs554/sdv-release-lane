// End-to-end check of the workbench in a real browser: node tests/e2e/workbench.cjs http://127.0.0.1:8000 shots/
const { chromium } = require("playwright");
const { mkdirSync } = require("node:fs");

async function main() {
  const [base, shots = "shots"] = process.argv.slice(2);
  mkdirSync(shots, { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
  const errors = [];
  // The one expected failure is the refused deploy (HTTP 409), which the browser also logs.
  page.on("console", (m) => m.type() === "error" && !m.text().includes("status of 409") && errors.push(m.text().slice(0, 200)));
  page.on("pageerror", (e) => errors.push(`page: ${e.message}`));
  const expect = (ok, what) => { if (!ok) throw new Error(`expected ${what}`); console.log("ok  ", what); };
  const text = (selector) => page.locator(selector).first().innerText();

  await page.goto(base);
  await page.waitForSelector(".track");
  expect((await page.locator(".lane-item").count()) === 13, "13 prepared lanes");
  expect((await text(".mode")).includes("실시간 실행"), "live mode badge");
  await page.screenshot({ path: `${shots}/1-patch.png`, fullPage: true });

  // A seeded wrong fix: build and unit tests pass, the lane holds it, and the evidence names the wrong value.
  await page.click('[data-act="source"][data-id="C07/converts-everything"]');
  await page.waitForSelector(".diffv .add");
  await page.click('[data-act="go-verify"]');
  await page.check('[data-change="env"][data-id="vss6.1+kdb0.7.2"]');
  await page.click('[data-act="run"]');
  await page.waitForSelector(".verdicts", { timeout: 90000 });
  expect((await text(".answer")).includes("배포할 수 없습니다"), "wrong fix is held");
  expect((await text(".verdict:first-child .d")) === "승인", "build + unit tests alone would approve it");
  expect((await text(".evid .two")).includes("service_in_km"), "evidence shows the failing field");
  expect((await text(".stamp")).includes("방금 이 서버에서 실행"), "result is marked as executed live");
  await page.screenshot({ path: `${shots}/2-held.png`, fullPage: true });

  // The reference fix on the same lane is approved; results differ per vehicle combination.
  await page.click('.tabs [data-id="patch"]');
  await page.click('[data-act="source"][data-id="C07/reference"]');
  await page.click('[data-act="go-verify"]');
  await page.click('[data-act="run"]');
  await page.waitForSelector(".answer.approve", { timeout: 90000 });
  expect((await page.locator(".half.fail").count()) > 0, "old vehicle still fails with the new-contract fix");
  await page.screenshot({ path: `${shots}/3-approved.png`, fullPage: true });

  // Release: bench, approval bound to evidence, deploy, duplicate request.
  await page.click('.tabs [data-id="release"]');
  await page.waitForSelector(".steps");
  await page.click('[data-act="provision"]');
  await page.waitForSelector(".steps li.done");
  await page.click('[data-act="deploy"]');
  await page.waitForSelector(".steps .err");
  expect((await text(".steps .err")).includes("승인"), "deploy without approval is refused");
  await page.click('[data-act="approve"]');
  await page.waitForFunction(() => document.querySelector('[data-act="approve"]')?.disabled);
  await page.click('[data-act="deploy"]');
  await page.waitForSelector(".steps .answer.approve");
  await page.click('[data-act="redeploy"]');
  await page.waitForFunction(() => document.querySelector(".steps .answer")?.innerText.includes("같은 요청 키"));
  expect(true, "duplicate request is replayed, not re-run");
  await page.screenshot({ path: `${shots}/4-release.png`, fullPage: true });

  await page.click('[data-view="ledger"]');
  await page.waitForSelector(".page table");
  expect((await text(".page .tag")).includes("온전"), "ledger chain intact");
  await page.click('[data-view="experiments"]');
  await page.waitForSelector(".kpis");
  await page.screenshot({ path: `${shots}/5-experiments.png`, fullPage: true });

  expect(errors.length === 0, `no console errors ${JSON.stringify(errors)}`);
  await browser.close();
}

main().catch((error) => { console.error(error); process.exit(1); });
