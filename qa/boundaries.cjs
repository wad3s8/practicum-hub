const run = require("./browser.cjs");

run(
  "boundaries",
  async ({ page, go, login, log, wait, button, field, link, action, assert, snap, label, read, report, alert, protocol }) => {
    await login("mentor");
    await go("/students/3");
    await button("Редактировать").click();
    await field("firstName").fill("Я".repeat(195));
    const submit = button("Сохранить");
    if (await submit.isEnabled()) await submit.click();
    const warning = await alert(/200/);
    assert.equal(report.calls.filter(([verb, route]) =>
      verb === "PATCH" && route.startsWith("/api/v1/students/3")).length, 0);
    assert.equal((await read("/students/3")).full_name, "Смирнова Мария");
    log("API-03 Client prevented invalid composite name", warning);
    await snap("student-long");
    await page.keyboard.press("Escape");

    // In Vladivostok the calendar has advanced while the practicum is still on the same day.
    const today = await read("/lookups/today");
    const tomorrow = new Date(Date.parse(today) + 86400000).toISOString().slice(0, 10);
    await page.clock.setFixedTime(new Date(today + "T18:30:00Z"));
    const localDay = await page.evaluate(() => new Date().toLocaleDateString("sv-SE"));
    assert.equal(localDay, tomorrow);
    await link("Команды").click();
    await button("Новая команда").click();
    const dialog = page.locator("dialog[open]");
    const title = "Время " + String(Date.now()).slice(-6);
    await page.getByPlaceholder("Введите название команды").fill(title);
    await dialog.locator("input[type=search]").fill("Смирнова");
    await button(/Смирнова Мария/).click();
    await label("Роль, Смирнова Мария").selectOption("Дизайнер");
    const [request, team] = await Promise.all([
      page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/teams")),
      action("POST", "/teams", () => button("Создать").click(), 201),
    ]);
    const joined = request.postDataJSON().members[0].joined_on;
    assert.equal(joined, today);
    const tp = "/teams/" + team.id;
    const overview = await action("GET", tp + "/overview", () => link(title).click());
    await wait("Текущий состав");
    await wait("Смирнова Мария");
    assert.equal(overview.as_of, today);
    assert.equal(overview.members.total, 1);
    assert.equal(overview.members.items[0].student_id, 3);
    await snap("timezone");
    await button("Редактировать").click();
    await button("Удалить из команды, Смирнова Мария").click();
    await action("PATCH", tp, () => button("Сохранить").click());
    await dialog.waitFor({ state: "detached" });
    const [member] = await read(tp + "/members");
    assert.equal(member.left_on, today);
    assert.equal((await read(tp + "/overview?as_of=" + today)).members.total, 1);
    assert.equal((await read(tp + "/overview?as_of=" + tomorrow)).members.total, 0);
    log("UI-05 Same-day creation, removal and inclusive last day", {
      localDay, joined, asOf: overview.as_of, left: member.left_on, members: overview.members.total,
    });

    await go("/teams/8");
    await button("Редактировать").click();
    await wait("Будущие вступления");
    const [future] = await read("/teams/8/members");
    assert.ok(future.joined_on > today);
    await snap("future-member");
    page.once("dialog", (d) => d.dismiss());
    await button("Отменить вступление").click();
    assert.equal((await read("/teams/8/members")).length, 1);
    page.once("dialog", (d) => d.accept());
    await action("DELETE", "/teams/8/members/" + future.id, () => button("Отменить вступление").click(), 204);
    await button("Отменить вступление").waitFor({ state: "detached" });
    assert.deepEqual(await read("/teams/8/members"), []);
    await button("Закрыть").click();
    log("Future participation cancellation with explicit confirmation", future.id);

    await go("/meetings/11");
    const actual = await read("/meetings/11");
    const yekt = new Date(Date.parse(actual.starts_at) + 5 * 3600000).toISOString();
    assert.equal(await label("Дата встречи").inputValue(), yekt.slice(0, 10));
    assert.equal(await label("Время начала").inputValue(), "00:15");
    assert.doesNotMatch(await page.locator("dialog[open]").innerText(), /Екатеринбург|UTC\s*\+\s*0?5\b/iu);
    await snap("timezone-meeting");
    await go("/meetings/1");
    assert.equal(await protocol.inputValue(), "Тестовый протокол");
    assert.equal(await label("Время окончания").inputValue(), "11:15");
    await wait(/Аудитория 101/);
    await go("/students/1");
    await link("Команды").click();
    await link("Резерв").click();
    await wait("Состав не указан");
    await wait("Нет проектов");
    await wait("Нет запланированных встреч");
    log("Empty team card and calendar in a different time zone", yekt.slice(0, 16));
  },
  { timezoneId: "Asia/Vladivostok" },
);
