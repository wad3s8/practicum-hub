// Run only on a fresh disposable stack started using -Check -AdminOnly.
const run = require("./browser.cjs");
run(
  "empty",
  async ({ page, login, log, wait, button, field, link, action, assert, snap, read, label }) => {
    await login("admin");
    const stats = await read("/statistics");
    const totals = ["projects_total", "teams_total", "students_total", "project_teams_total",
      "universities_total", "meetings_upcoming"];
    assert.deepEqual(totals.map((key) => stats[key]), [0, 0, 0, 0, 0, 0]);
    await wait("Студенты не найдены");
    await link("Главная").click();
    await wait("По выбранным фильтрам команд нет.");
    await button("Добавить команду в проект").click();
    await wait(/Для назначения нужны команда и действующий проект/);
    assert.equal(await field("period").count(), 0);
    assert.equal(await link("Создать команду").getAttribute("href"), "/teams?create=1");
    assert.equal(await link("Создать проект").getAttribute("href"), "/projects?create=1");
    await snap("empty-assignment");
    await link("Создать проект").click();
    await field("name").waitFor();
    await button("Закрыть").click();
    await link("Статистика").click();
    await wait("Статистика по кураторам проектов");
    await snap("zero-statistics");
    await link("Встречи").click();
    await wait("На этой неделе встреч нет.");
    await button("Встреча").click();
    await wait(/Сначала создайте команду для встречи/);
    assert.equal(await field("team").count(), 0);
    assert.equal(await button("Сохранить и закрыть").count(), 0);
    await snap("empty-meeting");
    await link("Создать команду").click();
    await page.getByPlaceholder("Введите название команды").waitFor();
    await link("создайте студента").click();
    await field("newUniversity").fill("Первый вуз");
    await action("POST", "/universities", () => button("Добавить").click(), 201);
    await field("newUniversity").waitFor({ state: "detached" });
    await field("lastName").fill("Рассветова");
    await field("firstName").fill("Елена");
    await field("group").fill("Р-1");
    await action("POST", "/students", () => button("Создать").click(), 201);
    await link("Рассветова Елена").waitFor();
    await link("Команды").click();
    await button("Новая команда").click();
    await page.getByPlaceholder("Введите название команды").fill("Первая команда");
    await page.locator("dialog input[type=search]").fill("Елена");
    await button(/Рассветова Елена/).click();
    await label("Роль, Рассветова Елена").selectOption("Тимлид");
    const team = await action("POST", "/teams", () => button("Создать").click(), 201);
    await link("Первая команда").waitFor();
    await link("Главная").click();
    await button("Добавить команду в проект").click();
    await link("Создать проект").waitFor();
    assert.equal(await link("Создать команду").count(), 0);
    await link("Создать проект").click();
    await field("name").fill("Первый проект");
    await button("Выбрать кураторов").click();
    await wait(/Нет доступных кураторов/);
    assert.equal(await link("Создать куратора").getAttribute("href"), "/register");
    log("UI-16 Working creation links for missing prerequisites", await page.locator("dialog").innerText());
    await snap("no-curators");
    await button("Выбрать кураторов").click();
    const project = await action("POST", "/projects", () => button("Создать").click(), 201);
    await link("Первый проект").waitFor();
    await link("Главная").click();
    await button("Добавить команду в проект").click();
    await page.locator("dialog select").first().selectOption(String(team.id));
    await page.locator("dialog select").nth(1).selectOption(String(project.id));
    await field("period").fill("Первый семестр");
    const assignment = await action("POST", "/project-teams", () => button("Сохранить").click(), 201);
    await link("Первая команда").waitFor();
    await link("Встречи").click();
    await button("Встреча").click();
    await field("title").fill("Первое знакомство");
    const today = await read("/lookups/today");
    await field("date").fill(new Date(Date.parse(today) + 86400000).toISOString().slice(0, 10));
    await field("team").selectOption(String(team.id));
    const meeting = await action(
      "POST",
      "/teams/" + team.id + "/meetings",
      () => button("Сохранить и закрыть").click(),
      201,
    );
    assert.equal(meeting.project_team_id, assignment.id);
    assert.equal(meeting.students.length, 1);
    assert.equal(meeting.students[0].full_name, "Рассветова Елена");
    assert.deepEqual(meeting.curators, []);
    await link(/Первое знакомство/).waitFor();
    await link("Статистика").click();
    await wait("Статистика по кураторам проектов");
    await page.reload({ waitUntil: "domcontentloaded" });
    await wait("Студенты по вузам (1)");
    const after = await read("/statistics");
    assert.deepEqual(totals.map((key) => after[key]), [1, 1, 1, 1, 1, 1]);
    assert.deepEqual((await page.locator("main ul strong").allInnerTexts()).slice(0, 3), [
      "1",
      "1",
      "1",
    ]);
    log("First end-to-end entry", await page.locator("main").innerText());
    await snap("first-statistics");
  },
);
