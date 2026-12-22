// Playwright regression harness. Browser writes stay on the disposable localhost instance.
const { chromium } = require("playwright");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const pass = "Practicum-QA-2026!";
const base = "http://127.0.0.1:18080";
const runId = process.env.QA_RUN_ID || "manual";
assert.match(runId, /^[A-Za-z0-9_-]+$/);
const logdir = path.join(__dirname, "runs", "retest", runId);
fs.mkdirSync(logdir, { recursive: true });

async function run(suite, test, options = {}) {
  const b = await chromium.launch({ channel: process.env.QA_BROWSER || "msedge", headless: true });
  const report = { browser: b.version(), started: new Date(), checks: [], errors: [], calls: [] };
  const sessions = [];
  const log = (note, details) => {
    report.checks.push({ note, details });
    console.log(note, details ?? "");
  };

  // Each session has a new cookie jar, localStorage, query cache and separate login.
  async function session(who, overrides = {}) {
    const context = await b.newContext({
      locale: "ru-RU",
      timezoneId: "Asia/Yekaterinburg",
      viewport: { width: 1440, height: 900 },
      ...options,
      ...overrides,
      baseURL: base,
    });
    const index = sessions.length + 1;
    context.setDefaultTimeout(36000);
    if (!process.env.QA_WEBFONTS) {
      await context.route(/^https:\/\/fonts\./, (route) => route.abort());
    }
    context.on("page", (tab) => tab.on("pageerror", (e) => report.errors.push(e.message)));
    context.on("response", (response) => {
      if (response.url().startsWith(base + "/api/")) {
        report.calls.push([
          response.request().method(),
          decodeURI(response.url().slice(base.length)),
          response.status(),
          index,
        ]);
      }
    });
    const page = await context.newPage();
    const button = (name) => page.getByRole("button", { name, exact: typeof name === "string" });
    const link = (name) => page.getByRole("link", { name, exact: typeof name === "string" });
    const field = (name) => page.locator('[name="' + name + '"]');
    const label = (name) => page.getByLabel(name, { exact: typeof name === "string" });
    const protocol = page.locator("dialog[open] label").filter({ hasText: "Протокол" }).locator("textarea");
    const text = (s) => page.getByText(s, { exact: typeof s === "string" }).first();
    const wait = async (s) => text(s).waitFor();
    const go = async (route) => {
      const result = await page.goto(route, { waitUntil: "domcontentloaded", timeout: 40000 });
      assert.equal(result.status(), 200, route);
      await page.locator("main, [role=alert]").first().waitFor();
    };
    const snap = (name) =>
      page.screenshot({ path: path.join(logdir, name + ".png"), timeout: 12000 });
    const body = () => page.locator("body").innerText();
    const action = async (method, url, fn, status = 200) => {
      const [response] = await Promise.all([
        page.waitForResponse(
          (r) =>
            r.request().method() === method &&
            (typeof url === "string"
              ? new URL(r.url()).pathname === "/api/v1" + url
              : url.test(r.url())),
        ),
        fn(),
      ]);
      assert.equal(response.status(), status, method + " " + url + " HTTP " + response.status());
      if (status === 204) return null;
      return response.headers()["content-type"]?.includes("json")
        ? response.json()
        : response.text();
    };
    let token;
    const login = async (who = "curator", password = pass) => {
      await go("/login");
      await field("login").fill(who + "@example.com");
      await field("password").fill(password);
      const result = await action("POST", "/auth/login", () => button("Войти").click());
      token = result.access_token;
      await button("Новый студент").waitFor();
    };
    // Read through Nginx independently of React. Never include request headers or tokens in evidence.
    const read = async (route) => {
      const response = await context.request.get("/api/v1" + route, {
        headers: { Authorization: "Bearer " + token },
        maxRedirects: 0,
      });
      assert.equal(response.status(), 200, "GET " + route);
      return response.json();
    };
    const alert = async (pattern) => {
      const message = await page.getByRole("alert").first().innerText();
      assert.match(message, pattern);
      assert.doesNotMatch(message, /undefined|body|ends_on|starts_on|Value error|KTALK_|conflict|integrity|traceback/i);
      return message;
    };
    const helpers = {
      page, button, link, field, label, text, wait, go, snap, body, log, action, login,
      read, alert, report, assert, pass, base, session, protocol,
    };
    sessions.push(helpers);
    if (who) await login(who);
    return helpers;
  }

  try {
    await test(await session());
    assert.deepEqual(report.errors, [], "Unhandled browser errors");
    const unexpected = report.calls.filter(([method, path, status]) =>
      status >= 500 &&
      !(status === 503 && (
        (suite === "meetings" && method === "PUT" && path.endsWith("/ktalk-room")) ||
        (suite === "recovery" && method === "POST" && path === "/api/v1/projects")
      )),
    );
    assert.deepEqual(unexpected, [], "Unexpected server errors");
    report.finished = true;
  } catch (e) {
    report.failure = String(e.stack);
    console.error(suite, e.stack, report.calls.slice(-3));
    for (const [i, { page, snap, body }] of sessions.entries()) {
      if (page.isClosed()) continue;
      console.error(page.url(), (await body().catch(() => "")).slice(-650));
      await snap(suite + "-failed-" + (i + 1)).catch(() => {});
    }
    process.exitCode = 1;
  } finally {
    report.ended = new Date();
    fs.writeFileSync(path.join(logdir, suite + ".json"), JSON.stringify(report, null, 2));
    await b.close();
  }
}
module.exports = run;
