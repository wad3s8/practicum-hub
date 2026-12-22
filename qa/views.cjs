const run = require("./browser.cjs");
run("views", async ({ page, go, snap, login, log, assert, report, body }) => {
  await go("/teams/1");
  assert.ok(page.url().endsWith("/login"));
  await snap("login");
  await login("admin");
  const routes = {
    home: "/",
    students: "/students",
    student: "/students/1",
    teams: "/teams",
    team: "/teams/1",
    projects: "/projects",
    project: "/projects/1",
    meetings: "/meetings",
    meeting: "/meetings/1",
    statistics: "/statistics",
    curator: "/statistics/2",
    search: "/search?q=Волкова",
    profile: "/profile",
    register: "/register",
  };
  for (const [name, route] of Object.entries(routes)) {
    const start = Date.now(),
      reqs = report.calls.length;
    await go(route);
    if (name === "search") await page.locator("tbody tr").first().waitFor();
    const elapsed = Date.now() - start;
    const t = await body();
    assert.ok(!t.includes("Не удалось загрузить"), t);
    assert.equal(new URL(page.url()).pathname, new URL(route, page.url()).pathname);
    assert.equal(await page.getByRole("alert").count(), 0, name);
    assert.doesNotMatch(t, /только в этом браузере/iu);
    await snap(name);
    const metrics = [];
    for (const width of [1440, 1024, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      const data = await page.evaluate(() => ({
        width: document.documentElement.scrollWidth,
        main: Math.round(document.querySelector("main")?.getBoundingClientRect().width || 0),
        clipped: [...document.querySelectorAll("button, a, h1, input, select")].filter(
          (e) => e.getBoundingClientRect().right > innerWidth + 2 && e.offsetWidth > 0,
        ).length,
        rows: document.querySelectorAll("tbody tr").length,
      }));
      assert.equal(data.width, width, name + " document overflow at " + width);
      assert.ok(data.main > 0, name + " has no visible main area");
      metrics.push(data);
      if (width === 390) await snap(name + "-mobile");
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    log(name, {
      elapsed,
      requests: report.calls.length - reqs,
      widths: metrics.map((m) => m.width),
      offscreen: metrics.map((m) => m.clipped),
      rows: metrics[0].rows,
      content: t.slice(70, 170),
    });
  }
  assert.deepEqual(report.calls.filter((c) => c[2] >= 400), []);
  log("All routes rendered at three viewport widths", Object.keys(routes).length);
});
