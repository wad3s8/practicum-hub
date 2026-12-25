const run = require("./browser.cjs");

run("protocol", async (ui) => {
  const { page, go, login, log, wait, button, field, action, assert, snap, label, read } = ui;
  const task = "Проверить выгрузку";
  const path = "/meetings/1";
  const team = "/teams/1";
  const change = (name) => action("PATCH", path, () => button(name).click());
  const checkNext = async (id) => {
    await go(team);
    const next = await read(team + "/meetings/next");
    assert.equal(next.id, id);
    await button("Открыть →").click();
    assert.equal(await page.locator("#meeting-title").innerText(), next.title);
  };

  await login("curator");
  await checkNext(1);
  await button("Отменить").click();
  assert.equal((await change("Отменить эту встречу")).status, "canceled");
  await wait("Отменена");
  await snap("canceled");
  await checkNext(6);
  await snap("canceled-team");
  const other = await ui.session("mentor");
  await other.go(path);
  await other.wait("Отменена");
  await other.go(team + "?assignment=1&tab=meetings");
  await other.button("Отменённые").click();
  await other.page.locator('td[data-label="Дата"] button').click();
  await other.button("Восстановить").waitFor();
  await go(path);
  assert.equal((await change("Восстановить")).status, "scheduled");
  await checkNext(1);
  assert.equal(await label("Новая задача").count(), 0);
  await button("Изменить").click();
  assert.equal(await field("start").inputValue(), "10:00");
  await field("end").fill("11:15");
  const edit = await change("Сохранить");
  assert.equal(Date.parse(edit.ends_at) - Date.parse(edit.starts_at), 75 * 60000);
  await page.locator("#meeting-details").waitFor({ state: "detached" });
  assert.equal((await change("Начать встречу")).status, "inProgress");
  await wait("Встреча началась");
  const twin = "Волкова Анна Игоревна";
  const first = page.locator('input[aria-description*="РИ-101"][aria-description$="#1"]');
  const fifth = page.locator('input[aria-description*="ЭК-101"][aria-description$="#5"]');
  assert.equal(await label("Посещение — " + twin).count(), 2);
  await first.check();
  assert.ok(await fifth.evaluate((el) => el.indeterminate));
  await fifth.check();
  await fifth.uncheck();
  assert.ok(await first.isChecked());
  await fifth.click();
  assert.ok(await fifth.evaluate((el) => el.indeterminate));
  await fifth.check();
  await fifth.uncheck();
  await fifth.scrollIntoViewIfNeeded();
  await snap("attendance");
  const attendance = (await change("Сохранить черновик")).attendance;
  await button("Изменить").click();
  assert.ok(await first.isDisabled());
  assert.ok(await fifth.isDisabled());
  await field("team").selectOption("3");
  await wait(/уже есть отметки/iu);
  assert.ok(await button("Сохранить").isDisabled());
  await field("team").selectOption("1");
  await field("description").fill("Обсудили спринт");
  await label("Место проведения").fill("Аудитория 101");
  await ui.protocol.fill("Тестовый протокол");
  const owner = label("Исполнитель");
  for (const [id, group, university] of [[1, "РИ-101", "УрФУ"], [5, "ЭК-101", "УрГЭУ"]]) {
    const title = await owner.locator('option[value="student:' + id + '"]').textContent();
    assert.ok([twin, group, university].every((part) => title.includes(part)), title);
  }
  await label("Новая задача").fill(task);
  await owner.selectOption("student:3");
  await button("Добавить").click();
  const edited = await change("Сохранить");
  assert.deepEqual(edited.attendance, attendance);
  assert.equal(edited.status, "inProgress");
  const saved = await change("Сохранить и закрыть");
  assert.equal(saved.status, "completed");
  assert.equal(saved.project_team_id, 1);
  assert.deepEqual(saved.attendance.sort((a, b) => a.student_id - b.student_id), [
    { student_id: 1, account_id: null, present: true },
    { student_id: 5, account_id: null, present: false },
  ]);
  assert.equal(saved.tasks.length, 1);
  const item = saved.tasks[0];
  assert.deepEqual([item.meeting_id, item.student_id, item.owner_name, item.role, item.done],
    [1, 3, "Смирнова Мария", "Дизайнер", false]);
  await page.locator("dialog[open]").waitFor({ state: "hidden" });
  await checkNext(6);
  const fresh = await ui.session("curator");
  for (const reader of [fresh, other]) {
    await reader.go(path);
    await reader.wait("Проведена");
    assert.equal(await reader.protocol.inputValue(), "Тестовый протокол");
    assert.equal(await reader.label("Время окончания").inputValue(), "11:15");
    const drawer = reader.page.locator("dialog[open]");
    assert.match(await drawer.innerText(), /Аудитория 101/);
    assert.match(await drawer.innerText(), /Обсудили спринт/);
    const students = drawer.locator("li").filter({ hasText: twin });
    assert.equal(await students.filter({ hasText: "РИ-101" }).locator("label").innerText(), "присутствовал");
    assert.equal(await students.filter({ hasText: "ЭК-101" }).locator("label").innerText(), "отсутствовал");
    const shared = await reader.read(path);
    assert.equal(shared.minutes, "Тестовый протокол");
    assert.equal(shared.status, "completed");
    assert.equal(shared.location, "Аудитория 101");
    assert.equal(shared.ends_at, saved.ends_at);
    assert.deepEqual(shared.attendance.sort((a, b) => a.student_id - b.student_id), saved.attendance);
    assert.deepEqual(shared.tasks, saved.tasks);
    await reader.snap(reader === fresh ? "completed-meeting" : "other-meeting");
  }
  log("UI-01 Independent attendance and distinguishable owners in two new sessions", saved.attendance);
  log("UI-07 Canceled and completed skipped, restored next, second curator sees same status",
    { next: [1, 6, 1, 6], status: saved.status, location: saved.location, ends_at: saved.ends_at });

  // Contrast an entirely unmarked record with one confirmed and one explicitly absent curator.
  await go("/meetings/3");
  await action("PATCH", "/meetings/3", () => button("Начать встречу").click());
  await label("Посещение — Миронов Никита").check();
  await label("Посещение — Орлова Елена").check();
  await label("Посещение — Орлова Елена").uncheck();
  await action("PATCH", "/meetings/3", () => button("Сохранить и закрыть").click());
  await wait("Календарь встреч");
  await go(team + "?assignment=1&tab=meetings");
  await button("Проведённые").click();
  const row = (id) => page.locator("tbody tr").filter({hasText: id === 1 ? "10:00" : "14:30"});
  const present = 'td[data-label="Присутствовавшие кураторы"]';
  const empty = 'td[data-label="Без отметки"]';
  assert.equal(await row(1).locator(present).innerText(), "—");
  const unmarked = await row(1).locator(empty).innerText();
  assert.ok(unmarked.includes("Миронов Никита") && unmarked.includes("Орлова Елена"));
  assert.match(await row(3).locator(present).innerText(), /Миронов Никита/);
  assert.doesNotMatch(await row(3).innerText(), /Орлова Елена/);
  assert.equal(await row(3).locator(empty).innerText(), "—");
  await snap("curator-attendance");
  log("UI-02 Only confirmed curators present", await page.locator("tbody").innerText());

  await go("/meetings/6");
  const previous = page.locator("dialog section").filter({ hasText: "Задачи с предыдущей встречи" });
  assert.match(await previous.innerText(), /Проверить выгрузку[\s\S]*Смирнова М\.[\s\S]*Дизайнер/);
  assert.deepEqual((await read("/meetings/6")).previous_tasks, [item]);
  await snap("next-tasks");
  await button("Изменить").click();
  await label(task).check();
  await button("Отмена").click();
  assert.deepEqual((await read("/meetings/6")).previous_tasks, [item]);
  await other.go(team + "?assignment=1&tab=meetings");
  await other.link("Задачи").click();
  await other.button("Открытые").click();
  await other.button(task).click();
  await other.wait("Планирование спринта");
  await other.button("Закрыть").click();
  assert.equal(await other.page.locator('td[data-label="Роль"]').innerText(), "Дизайнер");
  await other.snap("task-list");
  assert.equal(await other.label(task).isChecked(), false);
  // The checkbox is controlled by the server, and its row leaves the open filter on success.
  const done = await other.action("PATCH", "/meeting-tasks/" + item.id, () => other.label(task).click());
  assert.deepEqual(done, { ...item, done: true });
  await other.wait("Задач нет");
  assert.equal(await other.button(task).count(), 0);
  await other.snap("tasks-open-after");
  for (const [filter, name] of [["Выполненные", "done"], ["Все", "all"]]) {
    await other.button(filter).click();
    await other.wait("Выполнена");
    assert.equal(await other.button(task).getAttribute("aria-haspopup"), "dialog");
    assert.equal(await other.label(task).isChecked(), true);
    await other.snap("tasks-" + name);
  }
  await go("/meetings/6");
  await wait("Нет задач с прошлой встречи.");
  assert.deepEqual((await read("/meetings/6")).previous_tasks, []);
  assert.deepEqual((await read(path)).tasks, [done]);
  await go(team + "?assignment=1&tab=tasks");
  await wait("Выполнена");
  assert.ok(await label(task).isChecked());
  await snap("tasks-other");
  log("UI-08 Open task carried once, closed by second curator and removed from future meeting", done);
});
