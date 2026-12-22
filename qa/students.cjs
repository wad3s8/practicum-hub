const run = require("./browser.cjs");
run(
  "students",
  async ({ page, go, login, log, wait, button, field, link, action, assert, snap, label, body }) => {
    const id = Date.now().toString().slice(-6);
    await login();
    const search = label("Поиск по ФИО или группе");
    const rows = page.locator("tbody tr a");
    const total = await rows.count();
    assert.equal(total, 108);
    await search.fill("яШИНА");
    assert.equal(await rows.count(), 1);
    assert.equal(await rows.getAttribute("href"), "/students/108");
    await search.fill("ри-101");
    assert.equal(await rows.count(), 2);
    await search.fill("небывалый");
    await wait("Студенты не найдены");
    await button("Сбросить").click();
    assert.equal(await rows.count(), total);
    await label("Все вузы").selectOption("УрФУ");
    await label("Все команды").selectOption("Спектр");
    assert.equal(await rows.count(), 2);
    await button("Сбросить").click();
    log("Pagination, search, empty state, combined filters and reset", total);
    await label("Все периоды").selectOption("Прошлый семестр");
    const historical = await rows.allTextContents();
    assert.equal(historical.length, 6);
    await label("Все команды").selectOption("Спектр");
    const ids = await rows.evaluateAll((list) =>
      list.map((a) => Number(a.pathname.split("/").pop())).sort((a, b) => a - b),
    );
    assert.deepEqual(ids, [1, 2, 3, 4, 5, 32]);
    await link("Максимов Борис").waitFor();
    await snap("student-history-filter");
    await label("Все команды").selectOption("Импульс");
    await wait("Студенты не найдены");
    assert.equal(await rows.count(), 0);
    log("UI-03 Same team and period", { students: historical, spectrum: ids, impulse: [] });
    await snap("student-empty-filter");
    await button("Сбросить").click();
    await button("Новый студент").click();
    await field("lastName").fill("Волкова");
    await field("firstName").fill("Анна");
    await field("patronymic").fill("Игоревна");
    await button("Это он(а)").nth(1).waitFor();
    await snap("duplicates");
    await button("Это он(а)").first().click();
    await button("История участия").click();
    assert.match(await page.locator("tbody").innerText(), /Прошлый семестр\s+Спектр/);
    log("Duplicate picker and student history", await page.locator("tbody").innerText());
    await snap("history");
    await button("Обзор").click();
    await wait("Спектр, Импульс");
    await link("Студенты").click();
    await button("Новый студент").click();
    await button("+ Добавить вуз").click();
    await field("newUniversity").fill("Техникум " + id);
    const uni = await action("POST", "/universities", () => button("Добавить").click(), 201);
    await page.locator("input[name=newUniversity]").waitFor({ state: "detached" });
    await field("lastName").fill("Апрельская");
    await field("firstName").fill("Лада");
    await field("patronymic").fill("Вадимовна");
    await field("group").fill("ЗА-" + id);
    const student = await action("POST", "/students", () => button("Создать").click(), 201);
    assert.equal(student.university_id, uni.id);
    await page.locator('a[href="/students/' + student.id + '"]').click();
    await button("Редактировать").click();
    await field("group").fill("ПИ-" + id);
    await field("patronymic").fill("");
    await action("PATCH", "/students/" + student.id, () => button("Сохранить").click());
    await wait("ПИ-" + id);
    await go("/students/" + student.id);
    await wait("Апрельская Лада");
    await wait("ПИ-" + id);
    await button("История участия").click();
    await wait("Нет данных об участии");
    log(
      "Created university and student, edited group, cleared middle name, reloaded; no history",
      student.id,
    );
    await go("/students/999999");
    await button("Повторить").click();
    await link("На главную").click();
    await wait("Проекты команд");
    log("Missing student retry + recovery link");
  },
);
