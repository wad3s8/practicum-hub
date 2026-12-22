const run = require("./browser.cjs");
run(
  "projects",
  async ({ page, go, login, log, wait, button, field, link, action, assert, snap, label, read, session, alert }) => {
    const id = Date.now().toString().slice(-6);
    const title = "Витрина " + id;
    const teamName = "Квант " + id;
    const dialog = page.locator("dialog[open]");
    const close = () => dialog.waitFor({ state: "detached" });
    await login();
    await link("Команды").click();
    await label("Название команды").fill("спе");
    await wait("Спектр");
    await label("Вуз").selectOption({ label: "УрФУ" });
    await label("Статус").selectOption("Неактивные");
    assert.equal(await page.locator("tbody a").count(), 0);
    await button("Сбросить").click();
    await action("GET", /pages\/teams\?mine_only/, () => label("Только мои").click());
    await page.locator('input[type="checkbox"]:checked').waitFor();
    await link("Север").waitFor();
    const mine = (await page.locator('tbody a[href^="/teams/"]').allInnerTexts()).sort();
    assert.deepEqual(mine, ["Вектор", "Импульс", "Север", "Спектр"]);
    await snap("teams-mine");
    await button("Сбросить").click();
    await button("Новая команда").click();
    await dialog.locator("input[placeholder*='название']").fill(teamName);
    await dialog.locator("select").first().selectOption({ label: "УрГУПС" });
    await dialog.locator("input[type=search]").fill("Яшина");
    await button(/Яшина Лидия/).click();
    const role = label("Роль, Яшина Лидия");
    assert.equal(await role.inputValue(), "");
    assert.deepEqual(await role.locator("option:enabled").allTextContents(), [
      "Тимлид", "Аналитик", "Дизайнер", "Backend-разработчик", "Frontend-разработчик", "Тестировщик",
    ]);
    await button("Создать").click();
    assert.ok(await role.evaluate((select) => select.validity.valueMissing));
    await role.selectOption("Аналитик");
    await button("Удалить из команды, Яшина Лидия").click();
    await dialog.locator("input[type=search]").fill("Яшина");
    await button(/Яшина Лидия/).click();
    await label("Роль, Яшина Лидия").selectOption("Аналитик");
    const team = await action("POST", "/teams", () => button("Создать").click(), 201);
    await close();
    await link(teamName).click();
    await wait("Аналитик");
    await button("Редактировать").click();
    assert.equal(await role.inputValue(), "Аналитик");
    assert.doesNotMatch(await dialog.innerText(), /День выхода|Исключённые участники/);
    await label("Роль, Яшина Лидия").selectOption("Тестировщик");
    await dialog.locator("input[type=search]").fill("Смирнова");
    await button(/Смирнова Мария/).click();
    await label("Роль, Смирнова Мария").selectOption("Дизайнер");
    await action("PATCH", "/teams/" + team.id, () => button("Сохранить").click());
    await close();
    await go("/teams/" + team.id);
    await wait("Тестировщик");
    await wait("Смирнова Мария");
    log("Team created, member removed before saving, member added and role changed", team.id);
    await link("Проекты").click();
    await label("Название или описание").fill("базе знаний");
    await link("Голосовой помощник").waitFor();
    await button("Сбросить").click();
    for (const [status, ids] of [["active", [1, 4, 5, 7]], ["continuing", [2, 6]], ["completed", [3]]]) {
      await label("Статус проекта").selectOption(status);
      const actual = await page.locator('tbody a[href^="/projects/"]').evaluateAll((links) =>
        links.map((a) => Number(a.pathname.split("/").pop())).sort((a, b) => a - b),
      );
      assert.deepEqual(actual, ids);
      log("UI-13 Project filter " + status, actual);
    }
    await label("Статус проекта").selectOption("active");
    await label("Куратор").selectOption({ index: 1 });
    await label("Только мои").check();
    await button("Сбросить").click();
    await button("Новый проект").click();
    await button("Создать").click();
    assert.ok(await dialog.isVisible());
    await field("name").fill(title);
    await field("description").fill("Контрольное описание");
    await field("expectedResult").fill("Макет");
    await field("status").selectOption("continuing");
    await button("Выбрать кураторов").click();
    await page.getByLabel(/curator@example/).check();
    await page.getByLabel(/mentor@example/).check();
    assert.equal(await page.getByLabel(/inactive@example/).count(), 0);
    await button("Выбрать кураторов").click();
    const project = await action("POST", "/projects", () => button("Создать").click(), 201);
    await close();
    assert.equal(project.curator_ids.length, 2);
    await link(title).click();
    await wait("Команд пока нет");
    await button("Редактировать").click();
    await field("description").fill("Обновлённое описание");
    await field("status").selectOption("active");
    await button("Выбрать кураторов").click();
    await page.getByLabel(/mentor@example/).uncheck();
    await button("Выбрать кураторов").click();
    const edited = await action("PATCH", "/projects/" + project.id, () => button("Сохранить").click());
    await close();
    assert.deepEqual(edited.curator_ids, [2]);
    await wait("Обновлённое описание");
    log("Created project with 2 curators, edited status, removed one curator", project.id);
    await link("Главная").click();
    await wait("7 команд");
    assert.equal(await page.locator("tbody tr").count(), 9);
    await label("Название команды или проекта").fill("Спектр");
    await wait("1 команда");
    assert.equal(await page.locator("tbody tr").count(), 3);
    for (const [period, count] of [["Текущий семестр", 5], ["Прошлый семестр", 6], ["Летняя школа", 5]]) {
      const row = page.locator("tbody tr").filter({ hasText: period });
      assert.equal(await row.locator('[data-label="Состав за период"]').innerText(), String(count));
    }
    log("UI-10 Seven teams in nine assignments, Спектр counted once", await page.locator("tbody").innerText());
    await snap("counter");
    await button("Сбросить").click();
    await label("Период").selectOption("Текущий семестр");
    await label("Статус команды").selectOption("active");
    await label("Только мои").check();
    const home = (await page.locator("tbody th a").allInnerTexts()).sort();
    assert.deepEqual(home, mine);
    log("UI-11 Team and assignment filters include Север", { home, mine });
    await snap("home-mine");
    await button("Сбросить").click();
    await button("Добавить команду в проект").click();
    await dialog.locator("select").first().selectOption(String(team.id));
    await dialog.locator("select").nth(1).selectOption(String(project.id));
    await field("period").fill("Практика " + id);
    await field("end").fill("2020-01-01");
    await button("Сохранить").click();
    await alert(/окончание периода.*раньше начала/iu);
    assert.deepEqual(await read("/project-teams?team_id=" + team.id), []);
    await field("end").fill("");
    // The form blocks reversed dates locally. Send one malformed request to also test the real 422.
    await page.route("**/api/v1/project-teams", (route) =>
      route.continue({ postData: { ...route.request().postDataJSON(), ends_on: "2020-01-01" } }),
      { times: 1 });
    await action("POST", "/project-teams", () => button("Сохранить").click(), 422);
    log("UI-14 Reversed dates rejected locally and by server 422", await alert(/окончание периода.*раньше начала/iu));
    await snap("assignment-dates");
    await field("name").fill("Демо");
    await field("url").fill("https://example.com/demo");
    await button("Добавить").click();
    const assignment = await action("POST", "/project-teams", () => button("Сохранить").click(), 201);
    await close();
    const href = await link(teamName).getAttribute("href");
    await link(teamName).click();
    await page.locator("main h1").filter({ hasText: teamName }).waitFor();
    const landed = new URL(page.url());
    assert.equal(landed.pathname + landed.search, href);
    assert.equal(landed.searchParams.get("assignment"), String(assignment.id));
    assert.equal(landed.searchParams.get("project"), String(project.id));
    assert.equal(landed.searchParams.get("period"), "Практика " + id);
    await wait("Демо");
    await snap("first-assignment");
    log("UI-06 First click opened new assignment", { href, landed: landed.href });
    const ap = "/project-teams/" + assignment.id;
    const work = (client = read) => client(ap + "/work");
    const initial = await work();
    assert.deepEqual(initial.artifacts.map(({ name, url }) => [name, url]), [["Демо", "https://example.com/demo"]]);
    assert.deepEqual(initial.grades, []);
    await link("Состав").click();
    await wait("Состав за период");
    await link("Встречи и протоколы").click();
    for (const name of ["Проведённые", "Запланированные", "Отменённые", "Все"])
      await button(name).click();
    await link("Задачи").click();
    await wait("Задач нет");
    await link("Контрольные точки").click();
    const score = label("Оценка, Яшина Лидия");
    await score.fill("85");
    await label("Комментарий, Яшина Лидия").fill("Демо");
    await wait(/Оценки общие для всех/);
    await label("Контрольная точка").selectOption("КТ-1");
    const cell = ap + "/grades/108/1";
    await action("PUT", cell, () => score.fill("75"));
    await wait(/Оценки общие для всех/);
    await field("name").fill("Отчёт");
    await field("url").fill("https://example.com/docs");
    await action("POST", ap + "/artifacts", () => button("Добавить").click(), 201);
    await wait("Отчёт");
    await page.reload({ waitUntil: "domcontentloaded" });
    assert.equal(await score.inputValue(), "85");
    assert.equal(await label("Комментарий, Яшина Лидия").inputValue(), "Демо");
    await label("Контрольная точка").selectOption("КТ-1");
    assert.equal(await score.inputValue(), "75");
    await link("Обзор").click();
    await wait("Отчёт");
    const expected = await work();
    assert.deepEqual(expected.artifacts.map(({ name, url }) => [name, url]), [
      ["Демо", "https://example.com/demo"], ["Отчёт", "https://example.com/docs"],
    ]);
    assert.deepEqual(expected.grades, [
      { student_id: 108, checkpoint: 1, score: 75, comment: "", account_id: 2 },
      { student_id: 108, checkpoint: 3, score: 85, comment: "Демо", account_id: 2 },
    ]);
    const other = await session("mentor");
    await other.go(href);
    for (const artifact of expected.artifacts) {
      await other.wait(artifact.name);
      assert.equal(await other.link(artifact.url).getAttribute("href"), artifact.url);
    }
    assert.deepEqual(await work(other.read), expected);
    await other.link("Контрольные точки").click();
    const mark = other.label("Оценка, Яшина Лидия");
    const comment = other.label("Комментарий, Яшина Лидия");
    assert.equal(await mark.inputValue(), "85");
    assert.equal(await comment.inputValue(), "Демо");
    await other.wait(/Автор последней записи.*Миронов Никита/);
    await other.label("Контрольная точка").selectOption("КТ-1");
    assert.equal(await mark.inputValue(), "75");
    await mark.fill("76");
    await comment.fill("Второй куратор");
    await other.wait(/Оценки общие для всех/);
    await other.wait(/Автор последней записи.*Орлова Елена/);
    await other.snap("grades-mentor");
    await go(href + "&tab=checkpoints");
    await label("Контрольная точка").selectOption("КТ-1");
    assert.equal(await score.inputValue(), "76");
    assert.equal(await label("Комментарий, Яшина Лидия").inputValue(), "Второй куратор");
    const latest = await work();
    assert.deepEqual(latest.grades, [
      { student_id: 108, checkpoint: 1, score: 76, comment: "Второй куратор", account_id: 3 },
      expected.grades[1],
    ]);
    log("Shared grades, author, isolated cells and both artifacts after reload", latest);
    await go("/projects/1");
    await label("Период").selectOption("Летняя школа");
    await link(/Спектр/).click();
    await link("Состав").click();
    await wait("Состав за период");
    assert.equal(await page.locator("tbody tr").count(), 5);
  },
);
