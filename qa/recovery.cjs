const run = require("./browser.cjs");
run(
  "recovery",
  async ({ page, go, login, log, wait, button, field, link, action, assert, snap, label, body }) => {
    await login("admin");
    const second = await page.context().newPage();
    await second.goto("/profile", { waitUntil: "domcontentloaded" });
    await second.getByRole("heading", { name: "Мой профиль" }).waitFor();
    await button("Выйти").click();
    await wait("Авторизация");
    await second.getByText("Авторизация").waitFor();
    await second.close();
    log("Logout synchronized across two tabs");
    await login("curator");
    await page.route("**/api/v1/pages/teams?*", (r) => r.abort("failed"), { times: 1 });
    // The student screen now preloads teams. Use a fresh page so this request cannot be cached.
    await go("/teams");
    await button("Повторить").waitFor();
    log("One failed request", await page.getByRole("alert").innerText());
    await button("Повторить").click();
    await button("Новая команда").waitFor();
    await link("Север").waitFor();
    log("Retry restored teams");
    await page.route(
      "**/api/v1/projects",
      (route) =>
        route.fulfill({
          status: 503,
          contentType: "application/json",
          body: '{"detail":"Тест временной ошибки"}',
        }),
      { times: 1 },
    );
    await link("Проекты").click();
    await button("Новый проект").click();
    await field("name").fill("Тест черновика");
    await button("Создать").click();
    await wait(/Сервис временно недоступен/);
    assert.equal(await field("name").inputValue(), "Тест черновика");
    await page.keyboard.press("Escape");
    await field("name").waitFor({ state: "detached" });
    log("Failed submission kept form data; ESC closed editor");
    await page.route(
      "**/api/v1/statistics",
      (route) =>
        route.fulfill({
          status: 401,
          contentType: "application/json",
          body: '{"detail":"Expired test session"}',
        }),
      { times: 1 },
    );
    await link("Статистика").click();
    await wait("Авторизация");
    log("Simulated expired token redirects to login");
    await login("curator");
    await go("/teams/1?project=3&assignment=4");
    await link("Состав").click();
    await wait("Состав за период");
    assert.equal(await page.locator("tbody tr").count(), 6);
    await wait("Максимов Борис");
    await link("Обзор").click();
    await snap("archive-team");
    await link("Встречи и протоколы").click();
    await page.locator("a[href='/meetings/10']").click();
    await wait("Архивная встреча по карте · Спектр");
    await snap("archive-via-team");
    assert.equal(await page.locator("dialog h1 + p").innerText(), "Карта отделений");
    const participants = page.locator("dialog section").filter({ hasText: "Студенты" }).locator("li");
    assert.equal(await participants.count(), 6);
    assert.equal(await participants.filter({ hasText: "Максимов Борис" }).count(), 1);
    const curators = page.locator("dialog section").filter({ hasText: "Кураторы" }).locator("li");
    assert.equal(await curators.count(), 1);
    assert.match(await curators.innerText(), /Орлова Елена/);
    log("UI-04 Archived project, six students and one historical curator", {
      project: await page.locator("dialog h1 + p").innerText(),
      students: await participants.allInnerTexts(),
      curators: await curators.allInnerTexts(),
    });
  },
);
