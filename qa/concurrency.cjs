const run = require("./browser.cjs");

run("concurrency", async ({ page, go, login, log, wait, button, field, label, action, assert, snap, read, session, link }) => {
  const view = "/teams/1?assignment=1&tab=checkpoints";
  const api = "/project-teams/1";
  const cell = api + "/grades/2/3";
  const work = api + "/work";
  const name = "Совместная запись";
  const url = "https://example.com/concurrent";
  const score = "Оценка, Белов Артём";
  await login("curator");
  await go(view);
  const mark = label(score);
  assert.equal(await mark.inputValue(), "");
  const before = await read(work);
  assert.equal(before.artifacts.length, 0);
  assert.equal(before.grades.length, 3);

  // Release the real PUT only after POST has triggered the work refetch.
  // Keep that GET pending for the client to cancel when the PUT succeeds.
  const resumeGrade = Promise.withResolvers();
  let pendingRead;
  await page.route("**/api/v1" + cell, async (route) => {
    await resumeGrade.promise;
    await route.continue();
  }, { times: 1 });
  await page.route("**/api/v1" + work, (route) => {
    pendingRead = route.request();
    resumeGrade.resolve();
    // The browser aborts this request. Calling continue() after abort would handle it twice.
  }, { times: 1 });
  let artifact, grade;
  try {
    const save = async () => {
      await Promise.all([
        page.waitForRequest((r) => r.method() === "PUT" && r.url().endsWith(cell)),
        mark.fill("91").then(() => mark.blur()),
      ]);
      await wait("Сохраняем изменения…");
      await field("name").fill(name);
      await field("url").fill(url);
      artifact = await action("POST", api + "/artifacts", () => button("Добавить").click(), 201);
    };
    const [saved, aborted] = await Promise.all([
      action("PUT", cell, save),
      page.waitForEvent("requestfailed", (request) => request === pendingRead),
    ]);
    assert.equal(aborted.method(), "GET");
    assert.equal(aborted.failure().errorText, "net::ERR_ABORTED");
    grade = saved;
    assert.deepEqual(grade, { student_id: 2, checkpoint: 3, score: 91, comment: "", account_id: 2 });
    assert.equal(artifact.name, name);
    assert.equal(artifact.url, url);
    await wait(/Оценки общие для всех/);
    await wait(name);
    assert.equal(await link(url).getAttribute("href"), url);
    assert.equal(await mark.inputValue(), "91");
    assert.equal(await field("name").inputValue(), "");
    await link(url).scrollIntoViewIfNeeded();
    await snap("concurrent-confirmed");
    log("Work refetch canceled by client. Both writes visible before reload",
      { url: aborted.url(), error: aborted.failure().errorText, artifact, grade });
  } finally {
    resumeGrade.resolve();
  }
  const verify = (data) => {
    assert.deepEqual(data.artifacts, [artifact]);
    assert.deepEqual(data.grades.filter((g) => g.student_id === 2), [grade]);
    assert.deepEqual(data.grades.filter((g) => g.student_id !== 2), before.grades);
  };
  verify(await read(work));
  const other = await session("mentor");
  await other.go(view);
  await other.wait(name);
  assert.equal(await other.link(url).getAttribute("href"), url);
  assert.equal(await other.label(score).inputValue(), "91");
  verify(await other.read(work));
  await other.snap("concurrent-second");
  log("Second curator sees both writes exactly once and all other grades intact");
});
