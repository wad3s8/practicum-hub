const run = require("./browser.cjs");
run(
  "mobile",
  async ({ page, go, login, log, wait, button, field, link, action, assert, snap, label, read }) => {
    const dims = async (name) => {
      log(
        name,
        await page.evaluate(() =>
          [...document.querySelectorAll("dialog[open], [role=region], [role=grid]")].map((e) => [
            e.getAttribute("aria-label") || e.tagName,
            e.clientWidth,
            e.scrollWidth,
            e.clientHeight,
            e.scrollHeight,
          ]),
        ),
      );
      await snap("phone-" + name);
    };
    await go("/login");
    await dims("login");
    await login("mentor");
    await button("Новый студент").tap();
    await field("lastName").fill("Волкова");
    await field("firstName").fill("Анна");
    await field("patronymic").fill("Игоревна");
    await button("Это он(а)").nth(1).waitFor();
    await dims("student");
    await button("Это он(а)").nth(1).tap();
    await button("История участия").tap();
    await dims("history");
    await link("Команды").tap();
    await link("Спектр").tap();
    await button("Редактировать").tap();
    await button("Закрыть").waitFor();
    await dims("team-edit");
    const roles = page.getByRole("region", { name: "Студенты команды" })
      .locator('select[aria-label^="Роль,"]');
    await roles.nth(4).waitFor();
    const sizes = await roles.evaluateAll((fields) => {
      const measure = document.createElement("canvas").getContext("2d");
      return fields.map((select) => {
        select.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
        const style = getComputedStyle(select);
        const role = select.selectedOptions[0].textContent.trim();
        const rect = select.getBoundingClientRect();
        measure.font = [style.fontWeight, style.fontSize, style.fontFamily].join(" ");
        const text = Math.ceil(measure.measureText(role).width);
        const room = select.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
        const visible = rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 &&
          rect.bottom <= innerHeight && document.elementFromPoint(
            rect.left + rect.width / 2, rect.top + rect.height / 2,
          ) === select;
        return { role, width: rect.width, text, room, visible };
      });
    });
    log("UI-15 Mobile team editor, measured role widths in px", sizes);
    assert.deepEqual(sizes.map(({ role }) => role).sort(),
      ["Тимлид", "Аналитик", "Дизайнер", "Backend-разработчик", "Тестировщик"].sort());
    for (const size of sizes) {
      assert.ok(size.visible && size.room >= size.text, JSON.stringify(size));
    }
    await roles.nth(3).scrollIntoViewIfNeeded();
    await snap("phone-team-role");
    await button("Закрыть").tap();
    await link(/Текущий семестр.*Аналитика расходов/).tap();
    await link("Контрольные точки").tap();
    const mark = label("Оценка, Смирнова Мария");
    const point = label("Контрольная точка");
    await point.selectOption("КТ-1");
    await mark.fill("101");
    await wait(/целое число от 0 до 100/);
    assert.equal(await mark.getAttribute("aria-invalid"), "true");
    assert.deepEqual((await read("/project-teams/1/work")).grades, []);
    // Keep focus on the score. The full name and input must both be in view and unobscured.
    await mark.fill("0");
    const geometry = await mark.evaluate((input) => {
      input.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
      const name = input.closest("tr").querySelector("td:first-child");
      const range = document.createRange();
      range.selectNodeContents(name.firstChild);
      function visible(element, rect) {
        const { x, y, width, height, bottom, right } = rect;
        const hit = document.elementFromPoint(x + width / 2, y + height / 2);
        const inside = x >= 0 && y >= 0 && right <= innerWidth && bottom <= innerHeight;
        return { x, y, width, height, visible: inside && width > 0 && height > 0 && element.contains(hit) };
      }
      return {
        focus: document.activeElement === input,
        text: range.toString(),
        name: visible(name, range.getBoundingClientRect()),
        input: visible(input, input.getBoundingClientRect()),
        width: innerWidth,
      };
    });
    await snap("phone-grade-focus");
    assert.equal(geometry.width, 390);
    assert.equal(geometry.text.trim(), "Смирнова Мария");
    assert.ok(geometry.focus && geometry.name.visible && geometry.input.visible, JSON.stringify(geometry));
    log("UI-15 Name and focused score visible at 390px", geometry);
    await point.selectOption("КТ-2");
    await mark.fill("100");
    await point.selectOption("КТ-3");
    const last = await action("PUT", "/project-teams/1/grades/3/3", async () => {
      await mark.fill("80");
      await mark.blur();
    });
    assert.equal(last.score, 80);
    await wait(/Оценки общие для всех/);
    const grades = (await read("/project-teams/1/work")).grades;
    assert.deepEqual(grades.sort((a, b) => a.checkpoint - b.checkpoint)
      .map((g) => [g.student_id, g.score, g.account_id]), [[3, 0, 3], [3, 100, 3], [3, 80, 3]]);
    const row = page
      .getByRole("region", { name: "Оценки за весь период" })
      .locator("tbody tr")
      .filter({ hasText: "Смирнова Мария" });
    log("Grades: 0, 100, 80", await row.innerText());
    assert.equal(await row.locator("td").last().textContent(), "60");
    await page.reload({ waitUntil: "domcontentloaded" });
    assert.equal(await row.locator("td").last().textContent(), "60");
    await dims("grades");
    await link("Главная").tap();
    await button("Добавить команду в проект").waitFor();
    await dims("home");
    await button("Добавить команду в проект").tap();
    await field("period").waitFor();
    await dims("assign");
    await button("Закрыть").tap();
    await link("Проекты").tap();
    await button("Новый проект").tap();
    await button("Выбрать кураторов").tap();
    await dims("project");
    await button("Закрыть").tap();
    await link("Встречи").tap();
    await button("Месяц").tap();
    await page.getByRole("grid").waitFor();
    await dims("month");
    await button("Встреча").tap();
    await field("title").waitFor();
    await dims("meeting-edit");
    await button("Закрыть").tap();
    await page.locator('a[href="/meetings/1"]').first().tap();
    await button("Начать встречу").waitFor();
    await button("Закрыть").tap();
    await page.getByRole("grid").waitFor();
    await link("Профиль").tap();
    await wait("Мой профиль");
    await dims("profile");
    await button("Выйти").tap();
    await wait("Авторизация");
    log("Touch navigation and logout finished");
  },
  { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true },
);
