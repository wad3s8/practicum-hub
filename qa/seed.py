"""Insert one coherent, synthetic data set into an empty local QA database."""

import sys
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select, text

from app import models as m
from app.db import SessionLocal, engine
from app.security import password_hasher

if engine.url.database not in {"practicum_qa", "practicum_check"}:
    raise SystemExit("Only practicum_qa / practicum_check are supported")

zone = timezone(timedelta(hours=5))
today = datetime.now(zone).date()


def day(offset):
    return today + timedelta(days=offset)


with SessionLocal.begin() as db:
    db.execute(text("SELECT pg_advisory_xact_lock(742019031)"))
    if db.scalar(select(m.Account.id).limit(1)):
        print("Existing accounts found. No changes.")
        raise SystemExit(0)

    def add(model, **fields):
        row = model(**fields)
        db.add(row)
        db.flush()
        return row

    names = [
        ("admin", "Зорина Вера"),
        ("curator", "Миронов Никита"),
        ("mentor", "Орлова Елена"),
        ("lead", "Лебедев Олег"),
        ("inactive", "Котова Ирина"),
    ]
    if "empty" in sys.argv and engine.url.database == "practicum_check":
        names = names[:1]
    users = [
        add(
            m.Account,
            full_name=name,
            email=f"{login}@example.com",
            system_role="admin" if login == "admin" else "curator",
            is_active=login != "inactive",
            password_hash=password_hasher.hash("Practicum-QA-2026!"),
        )
        for login, name in names
    ]
    if len(users) == 1:
        db.commit()
        print("Created test administrator only.")
        raise SystemExit(0)
    universities = [
        add(m.University, name=name) for name in ("УрФУ", "УрГЭУ", "УрГУПС", "Тестовый институт")
    ]
    last = "Андреев Белов Власов Голубев Денисов Ершов Жуков Зайцев Ильин Карпов Лазарев Максимов Орехов Петров Романов Соколов Титов Фомин Харитонов Яковлев".split()
    first = "Артём Борис Виктор Глеб Денис Игорь Лев Матвей Николай Павел Роман Сергей Юрий".split()
    students = []
    for i in range(108):
        surname, given = last[i % len(last)], first[i // len(last)]
        middle = None
        if i in (0, 4):
            surname, given, middle = "Волкова", "Анна", "Игоревна"
        elif i == 2:
            surname, given = "Смирнова", "Мария"
        elif i == 107:
            surname, given = "Яшина", "Лидия"
        full_name = " ".join(p for p in (surname, given, middle) if p)
        students.append(
            add(
                m.Student,
                full_name=full_name,
                last_name=surname if i != 3 else None,
                first_name=given if i != 3 else None,
                middle_name=middle,
                university_id=universities[i % 3].id,
                study_group=("РИ", "ЭК", "ИС")[i % 3] + f"-{101 + i // 6}",
            )
        )
    teams = [
        add(m.Team, name=name, university_id=universities[i % 3].id)
        for i, name in enumerate(
            ("Спектр", "Импульс", "Вектор", "Пульс", "Север", "Контур", "Резерв", "Старт")
        )
    ]
    roles = ("Тимлид", "Аналитик", "Дизайнер", "Backend-разработчик", "Тестировщик")
    for t, team in enumerate(teams[:6]):
        for i, role in enumerate(roles):
            add(
                m.TeamMember,
                team_id=team.id,
                student_id=students[t * 5 + i].id,
                joined_on=day(-180 if not t else -48),
                role=role,
            )
    for t, student, start, end in [(1, 0, -40, None), (0, 31, -170, -90), (7, 32, 12, None)]:
        add(
            m.TeamMember,
            team_id=teams[t].id,
            student_id=students[student].id,
            joined_on=day(start),
            left_on=day(end) if end else None,
            role="Frontend-разработчик",
        )

    projects = [
        add(
            m.Project,
            title=title,
            description=description,
            status=status,
            expected_result="Демонстрация прототипа и отчёт о тестировании.",
            created_by=users[0].id,
            curators=[users[i] for i in owners],
        )
        for title, description, status, owners in [
            ("Аналитика расходов", "Категории расходов и недельные отчёты.", "active", [1, 2]),
            ("Голосовой помощник", "Поиск ответов в базе знаний.", "continuing", [1]),
            ("Карта отделений", "Поиск доступных офисов на карте.", "completed", [2]),
            ("Умные уведомления", "Настройка расписания уведомлений.", "active", [3]),
            ("Навигатор стажёра", "План адаптации новых сотрудников.", "active", []),
            ("Открытые данные", "Единый справочник наборов данных.", "continuing", [2]),
            ("Планировщик бюджета", "Прогноз и календарь платежей.", "active", [3]),
        ]
    ]
    assignments = {}
    for p, t, period, start, end, status, curator in [
        (0, 0, "Текущий семестр", -60, 45, "active", 1),
        (0, 1, "Текущий семестр", -55, 45, "active", 2),
        (1, 2, "Текущий семестр", -50, 45, "active", 1),
        (2, 0, "Прошлый семестр", -170, -80, "completed", 2),
        (0, 0, "Летняя школа", -78, -65, "completed", 1),
        (3, 3, "Текущий семестр", -45, 50, "paused", 3),
        (5, 4, "Текущий семестр", -45, 45, "active", 1),
        (6, 5, "Текущий семестр", -35, 45, "active", 3),
        (6, 7, "Следующий семестр", 12, 125, "active", 3),
    ]:
        assignment = add(
            m.ProjectTeam,
            project_id=projects[p].id,
            team_id=teams[t].id,
            period_name=period,
            starts_on=day(start),
            ends_on=day(end),
            status=status,
            result="Прототип принят" if end < 0 else "",
        )
        assignments[t, period] = assignment
        add(
            m.ProjectTeamCurator,
            project_team_id=assignment.id,
            account_id=users[curator].id,
            joined_on=day(start),
            left_on=day(end) if end < 0 else None,
        )
    current = "Текущий семестр"
    for t, period, offset, hour, minute, title in [
        (0, current, 1, 10, 0, "Планирование спринта"),
        (1, current, 1, 10, 0, "Проверка прототипа"),
        (0, current, -2, 14, 30, "Ретроспектива"),
        (2, current, 0, 11, 0, "Обзор задач"),
        (4, current, 2, 15, 15, "Разбор данных"),
        (0, current, 3, 12, 30, "Защита макетов"),
        (2, current, 6, 13, 30, "Сверка требований"),
        (5, current, 8, 9, 0, "Демо продукта"),
        (7, "Следующий семестр", 15, 14, 0, "Знакомство"),
        (0, "Прошлый семестр", -110, 13, 0, "Архивная встреча по карте"),
        (1, current, 1, 0, 15, "Проверка часового пояса"),
        (4, current, 30, 11, 0, "Итоговая защита"),
    ]:
        assignment = assignments[t, period]
        assert assignment.starts_on <= day(offset) <= assignment.ends_on
        add(
            m.Meeting,
            team_id=teams[t].id,
            project_team_id=assignment.id,
            title=title,
            starts_at=datetime.combine(day(offset), time(hour, minute), zone),
            description="Обсудить прогресс, вопросы команды и следующие шаги.",
        )
print(
    f"Seeded {len(students)} students, {len(teams)} teams, {len(projects)} projects as of {today}."
)
