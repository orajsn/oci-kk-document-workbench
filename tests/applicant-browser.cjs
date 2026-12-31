/* Runs against a new, temporary local practice database. No external endpoints. */
"use strict";
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const cwd = path.resolve(__dirname, "..");
const temp = fs.mkdtempSync(path.join(os.tmpdir(), "kk-practice-test-"));
let server;

async function start() {
  server = spawn(process.env.PYTHON || "python", ["-B", "run_local.py", "--data-dir", temp, "--port", "0"],
    {cwd, windowsHide: true, stdio: ["ignore", "pipe", "inherit"]});
  return new Promise((resolve,reject) => {
    const timer = setTimeout(() => reject(Error("Startup timed out")), 15000);
    server.once("exit", () => { clearTimeout(timer); reject(Error("Server exited")); });
    server.once("error", err => { clearTimeout(timer); reject(err); });
    let output = "";
    server.stdout.on("data", chunk => {
      output += chunk.toString();
      const m = output.match(/http:\/\/127\.0\.0\.1:[0-9]+/);
      if (m) { clearTimeout(timer); resolve(new URL(m[0]).origin); }
    });
  });
}
async function stop() {
  if (!server || server.exitCode !== null || server.signalCode !== null) return;
  const exit = once(server, "exit");
  server.kill();
  await exit;
}
async function open(browser, origin, width) {
  const ctx = await browser.newContext({ viewport: {width, height: 980}, serviceWorkers:"block" });
  const page = await ctx.newPage();
  page.setDefaultTimeout(7000);
  const errors = [];
  page.on("pageerror", err => errors.push(err.message));
  await ctx.route("**/*", route => {
    if (new URL(route.request().url()).origin === origin) return route.continue();
    errors.push("Unexpected outbound request");
    return route.abort();
  });
  const fit = async () => assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  return {ctx, page, errors, fit};
}
async function exercise(browser) {
  let base = await start();
  const {ctx, page, errors, fit} = await open(browser,base,1366);
  await page.goto(base+"/");
  await page.locator("#applicant-nav").waitFor();
  await page.goto(base+"/cross");
  await page.locator("#process").click();
  await page.locator('[data-ref="KK-05"]').click();
  await page.locator("#show-card").click();
  await page.waitForFunction(() => document.getElementById("slip").naturalWidth>0);
  await page.locator("#close").click();
  await page.locator('input[value="correct_application"]').check();
  await page.locator("#save").click();
  await page.locator("#receipt").waitFor();
  await page.locator("#original").click();
  assert.ok(await page.locator("#handoff").isHidden());
  await page.locator("#latest").click();
  assert.ok(await page.locator("#handoff").isVisible());
  await fit();
  await page.goto(base+"/matching/replay");
  await page.locator("#results").waitFor();
  assert.equal(await page.locator("tbody tr").count(),12);
  await page.goto(base+"/matching");
  await page.locator("#matching-start").click();
  await page.locator("#submit-simulation").click();
  await page.locator('[data-ref="APP-002"]').click();
  await page.locator("#record").waitFor();
  for(const [row, value] of [[1,"0000000405800201"],[2,"0000000506800202"]]) {
    await page.locator('button[data-row="'+row+'"]').click();
    await page.locator("#correct-nik").click();
    await page.locator("#corrected-nik").fill(value);
    await page.locator("#save-correction").click();
    await page.waitForFunction(n => document.querySelector('#case-picker [data-row="'+n+'"]')?.getAttribute('aria-pressed')==="true"
      && !document.getElementById("decision-history").hidden && !document.getElementById("refresh").disabled, row);
    assert.equal(await page.locator("#match-status").getAttribute("data-status"), row===1?"review":"ready");
  }
  await fit();
  const link = new URL(page.url());
  assert.deepEqual(errors,[]);
  await ctx.close();
  await stop();
  base = await start();
  const phone = await open(browser,base,390);
  await phone.page.goto(base+link.pathname+link.search);
  await phone.page.locator("#decision-history").waitFor();
  assert.equal(await phone.page.locator("#match-status").getAttribute("data-status"),"ready");
  await phone.fit();
  await phone.page.goto(base+"/cross?case=KK-05");
  await phone.page.locator("#receipt").waitFor();
  assert.match(await phone.page.locator("#stamp").innerText(),/Version 2/i);
  await phone.fit();
  await phone.page.locator("#jump").selectOption("KK-11");
  assert.ok(await phone.page.locator("#handoff").isHidden());
  assert.ok(await phone.page.locator("#review").isVisible());
  assert.deepEqual(phone.errors,[]);
  await phone.ctx.close();
  console.log("Desktop and phone checks passed, including both saved decisions after restart.");
}
(async()=>{
  let browser;
  try {
    browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_PATH||undefined});
    await exercise(browser);
  } finally {
    await stop();
    if(browser) await browser.close();
    if(path.dirname(temp)===os.tmpdir() && path.basename(temp).startsWith("kk-practice-test-"))
      fs.rmSync(temp,{recursive:true,force:true,maxRetries:3,retryDelay:200});
  }
})().catch(e=>{ console.error(e); process.exitCode=1; });
