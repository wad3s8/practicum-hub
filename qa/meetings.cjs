const run = require("./browser.cjs");
run(
  "meetings",
  async ({ page, login, log, wait, button, field, link, action, assert, snap, label, read, alert }) => {
    const id = Date.now().toString().slice(-6);
    const title = "Проверка " + id;
    await login("curator");
    await link("Встречи").click();
    await wait("Календарь встреч");
    await button("Месяц").click();
    await page.getByRole("grid").waitFor();
    await button("Следующий месяц").click();
    await page.getByRole("grid").waitFor();
    await button("Предыдущий месяц").click();
    await button("Сегодня").click();
    const mine = button(/Разбор данных/);
    const other = button(/Демо продукта/);
    // The six-week grid always includes today + 2. Open the following month if +8 is outside.
    await mine.waitFor();
    const beyond = !(await other.count());
    if (beyond) await button("Следующий месяц").click();
    await other.waitFor();
    await label("Только мои").check();
    await other.waitFor({ state: "detached" });
    if (beyond) await button("Сегодня").click();
    await mine.waitFor();
    await snap("calendar-mine");
    log("UI-11 Assignment-only curator sees Север and not Контур in the calendar");
    await label("Только мои").uncheck();
    await button("Список").click();
    await label("Команда").selectOption("1");
    await label("Куратор").selectOption({ index: 1 });
    await label("Только мои").check();
    await label("Куратор").selectOption("");
    await label("Только мои").uncheck();
    await label("Команда").selectOption("");
    log("Calendar month, date navigation, list, team and extra filters");
    await button("Встреча").click();
    await field("team").selectOption("1");

    await field("location").fill("Аудитория 1");
    await field("start").fill("15:30");
    assert.equal(await field("end").inputValue(), "16:30");
    const date = await field("date").inputValue();
    assert.equal(date, await read("/lookups/today"));
    for (const time of ["15:30", "14:30"]) {
      await field("end").fill(time);
      await button("Сохранить и закрыть").click();
      await alert(/позже начала/iu);
      assert.equal(await field("end").getAttribute("aria-invalid"), "true");
      assert.equal((await read("/meetings?q=" + encodeURIComponent(title))).total, 0);
    }
    await snap("meeting-end");
    await label("Окончание в другой день").check();
    const tomorrow = new Date(Date.parse(date) + 86400000).toISOString().slice(0, 10);
    assert.equal(await field("endDate").inputValue(), tomorrow);
    const meeting = await action(
      "POST",
      "/teams/1/meetings",
      () => button("Сохранить и закрыть").click(),
      201,
    );
    await button(meeting.title).click();
    await button("Изменить").waitFor();
    assert.equal(meeting.project_team_id, 1);
    assert.equal(meeting.location, "Аудитория 1");
    assert.equal(Date.parse(meeting.starts_at), Date.parse(date + "T10:30:00Z"));
    assert.equal(Date.parse(meeting.ends_at), Date.parse(tomorrow + "T09:30:00Z"));
    assert.equal(await label("Дата окончания").inputValue(), tomorrow);
    assert.equal(await label("Время окончания").inputValue(), "14:30");
    log("UI-12 Equal and reversed times rejected; explicit overnight meeting",
      { start: meeting.starts_at, end: meeting.ends_at });
    await button("Изменить").click();
    assert.equal(await page.locator("dialog[open]").count(), 1);
    assert.equal(await field("project_team_id").inputValue(), "1");
    await label("Окончание в другой день").uncheck();
    await field("start").fill("16:00");
    await field("end").fill("17:00");
    await label("Название").fill(title + " новая");
    await field("description").fill("Демонстрация отчёта");
    await label("Новая задача").fill("Проверить список");
    await field("team").selectOption("2");
    await label("Исполнитель").selectOption("student:6");
    await snap("meeting-edit");
    const updated = await action("PATCH", "/meetings/" + meeting.id, () =>
      button("Сохранить").click(),
    );
    await page
      .locator("#meeting-title")
      .filter({ hasText: title + " новая" })
      .waitFor();
    assert.equal(Date.parse(updated.starts_at), Date.parse(date + "T11:00:00Z"));
    assert.equal(Date.parse(updated.ends_at), Date.parse(date + "T12:00:00Z"));
    assert.equal(updated.team_id, 2);
    assert.equal(updated.project_team_id, 2);
    assert.equal(updated.tasks[0].student_id, 6);
    assert.equal(updated.description, "Демонстрация отчёта");
    assert.deepEqual(await read("/meetings/" + meeting.id), updated);
    log("Edited title, 16:00 YEKT saved as 11:00 UTC", updated.id);
    const createRoom = button("Создать комнату Контур.Толк");
    assert.equal(await createRoom.count(), 0);
    await button("Отменить").click();
    const canceled = await action("PATCH", "/meetings/" + meeting.id, () => button("Отменить эту встречу").click());
    assert.equal(canceled.status, "canceled");
    await wait("Отменена");
    await button("Закрыть").click();
    await wait("Календарь встреч");
    const entry = button(updated.title);
    const firstRender = await entry.count();
    if (firstRender) await snap("stale-calendar");
    // Keep checking restoration and deletion even when the initial render was stale.
    await entry.waitFor({ state: "detached" });
    const hidden = (await read("/meetings/" + meeting.id)).status;
    assert.equal(hidden, "canceled");
    await snap("calendar-after-cancel");
    log("UI-07 Canceled row hidden on return", { firstRender, refreshed: await entry.count(), status: hidden });
    await label("Показать отменённые встречи").check();
    const row = page.locator("tbody tr").filter({ has: entry });
    assert.match(await row.innerText(), /Отменена/);
    assert.match(await row.innerText(), /16:00/);
    assert.equal(await entry.count(), 1);
    await entry.click();
    await action("PATCH", "/meetings/" + meeting.id, () => button("Восстановить").click());
    await wait("Запланирована");
    await button("Отменить").click();
    page.once("dialog", (d) => d.dismiss());
    await button("Удалить встречу").click();
    await button("Начать встречу").waitFor();
    assert.equal((await read("/meetings/" + meeting.id)).status, "scheduled");
    assert.equal(await createRoom.count(), 0);
    await action("PATCH", "/meetings/" + meeting.id, () => button("Начать встречу").click());
    await action("PUT", "/meetings/" + meeting.id + "/ktalk-room", () => createRoom.click(), 503);
    log("UI-14 KTalk unavailable 503", await alert(/Контур.Толк.*настроен.*администратор/iu));
    await snap("ktalk-error");
    page.once("dialog", (d) => d.accept());
    await action("DELETE", "/meetings/" + meeting.id, () => button("Удалить встречу").click(), 204);
    await wait("Календарь встреч");
    await page.reload({ waitUntil: "domcontentloaded" });
    await wait("Календарь встреч");
    assert.equal(await entry.count(), 0);
    assert.equal((await read("/meetings?q=" + encodeURIComponent(title))).total, 0);
    log("Cancel, show canceled, restore, decline deletion, delete for everyone and recheck");
    assert.equal(firstRender, 0, "The calendar rendered a canceled meeting as scheduled");
  },
);
