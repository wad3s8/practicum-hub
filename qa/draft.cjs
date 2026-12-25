const run = require("./browser.cjs");

run("draft", async ({ page, go, login, log, wait, button, action, assert, snap, protocol, session, alert }) => {
  const path = "/meetings/2";
  const minutes = "Черновик протокола";
  await login();
  await go(path);
  await action("PATCH", path, () => button("Начать встречу").click());
  await wait("Встреча началась");
  await protocol.fill(minutes);
  const prompts = [];
  for (const attempt of [
    () => button("Закрыть").click(),
    () => page.keyboard.press("Escape"),
    () => page.mouse.click(10, 250),
  ]) {
    let confirmation;
    page.once("dialog", async (dialog) => {
      confirmation = { type: dialog.type(), message: dialog.message() };
      await dialog.dismiss();
    });
    await attempt();
    assert.equal(confirmation?.type, "confirm");
    assert.match(confirmation.message, /несохран|без сохранения/iu);
    prompts.push(confirmation.message);
    assert.equal(await protocol.inputValue(), minutes);
    assert.equal(new URL(page.url()).pathname, path);
  }
  await snap("draft-retained");
  const saved = await action("PATCH", path, () => button("Сохранить черновик").click());
  assert.equal(saved.status, "inProgress");
  assert.equal(saved.minutes, minutes);
  await button("Закрыть").click();
  await wait("Календарь встреч");
  await go(path);
  assert.equal(await protocol.inputValue(), minutes);
  const second = await session("mentor");
  await second.go(path);
  await second.wait("Встреча началась");
  assert.equal(await second.protocol.inputValue(), minutes);
  assert.equal((await second.read(path)).minutes, minutes);
  await second.snap("draft-other");
  log("UI-09 Canceling closure via button, Escape and backdrop retained text; second curator read saved draft",
    { prompts, version: saved.version, minutes });

  // Two real editors. A stale PATCH must not overwrite the other employee's saved draft.
  await protocol.fill("Текст из устаревшей вкладки");
  await second.button("Изменить").click();
  await second.label("Место проведения").fill("Новая аудитория");
  const newer = await second.action("PATCH", path, () => second.button("Сохранить").click());
  assert.ok(newer.version > saved.version);
  await action("PATCH", path, () => button("Сохранить черновик").click(), 409);
  await alert(/изменена|обновите/iu);
  assert.equal(await protocol.inputValue(), "Текст из устаревшей вкладки");
  const current = await second.read(path);
  assert.equal(current.location, "Новая аудитория");
  assert.equal(current.minutes, minutes);
  await snap("draft-conflict");
  page.once("dialog", (dialog) => dialog.accept());
  await button("Закрыть").click();
  await wait("Календарь встреч");
  log("Stale save rejected, text retained, PostgreSQL version preserved", current.version);
});
