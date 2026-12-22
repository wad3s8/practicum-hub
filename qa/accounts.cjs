const run = require("./browser.cjs");
run(
  "accounts",
  async ({ page, go, login, log, wait, button, field, link, action, pass, assert, snap, label, alert, session }) => {
    const id = "employee" + Date.now(),
      newPass = pass + "new";
    await go("/register");
    await field("login").fill("admin@example.com");
    await field("password").fill("wrong-pass");
    await button("Показать пароль").click();
    assert.equal(await field("password").getAttribute("type"), "text");
    await button("Скрыть пароль").click();
    await action("POST", "/auth/login", () => button("Войти").click(), 401);
    await wait("Неверная почта или пароль");
    await field("login").fill("inactive@example.com");
    await field("password").fill(pass);
    await action("POST", "/auth/login", () => button("Войти").click(), 401);
    log("Guest redirected, show/hide password, wrong credentials and inactive account rejected");
    await login("admin");
    await link("Профиль").click();
    await link("Создать куратора").click();
    await field("firstName").fill("Тест");
    await field("lastName").fill("Сотрудник");
    await field("login").fill("curator@example.com");
    await field("password").fill(pass);
    await action("POST", "/auth/register", () => button("Создать куратора").click(), 409);
    log("UI-14 Duplicate email 409", await alert(/почт|адрес|зарегистрирован|уже существует/iu));
    await snap("registration-conflict");
    await field("login").fill(id + "@example.com");
    const user = await action("POST", "/auth/register", () => button("Создать куратора").click(), 201);
    assert.equal(user.system_role, "curator");
    await wait("Мой профиль");
    assert.equal(await label("Электронная почта").inputValue(), "admin@example.com");
    await action("POST", "/auth/logout", () => button("Выйти").click(), 204);
    await wait("Авторизация");
    log("Created curator, kept admin session, signed out");
    await login(id);
    await go("/register");
    await wait("Мой профиль");
    assert.ok(page.url().endsWith("/profile"));
    assert.equal(await link("Создать куратора").count(), 0);
    await label("Отчество").fill("Тестович");
    await label("Электронная почта").fill(id + "a@example.com");
    await action("PATCH", "/auth/me", () => button("Сохранить").click());
    await wait("Личные данные сохранены.");
    await go("/profile");
    assert.equal(await label("Отчество").inputValue(), "Тестович");
    log("Curator registration guard, profile saved and reloaded");
    await field("current_password").fill("incorrect");
    await field("new_password").fill(newPass);
    await action("GET", "/auth/me", () =>
      action("POST", "/auth/change-password", () => button("Сменить пароль").click(), 401));
    await wait("Проверьте текущий пароль");
    await field("current_password").fill(pass);
    await action("POST", "/auth/change-password", () => button("Сменить пароль").click(), 204);
    await wait("Авторизация");
    await login(id + "a", newPass);
    await button("Выйти").click();
    await wait("Авторизация");
    log("Incorrect password rejected, changed synthetic account password and re-entered");
    await login("lead");
    await go("/profile");
    await field("current_password").fill(pass);
    await field("new_password").fill(newPass);
    const second = await session("lead");
    await second.action("POST", "/auth/logout", () => second.button("Выйти").click(), 204);
    await second.wait("Авторизация");
    await action("GET", "/auth/me", () =>
      action("POST", "/auth/change-password", () => button("Сменить пароль").click(), 401), 401);
    await wait("Авторизация");
    assert.equal(new URL(page.url()).pathname, "/login");
    await snap("password-revoked");
    await login("lead");
    log("API-02 A second context revoked the session during password change. Re-login uses the original password");
  },
);
