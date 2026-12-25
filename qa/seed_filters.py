"""Add examples for the calendar, directories, statistics and team tabs to a local QA seed."""

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select, text

from app import models as m
from app.db import SessionLocal, engine
from app.meetings import participants
from app.services import today

ZONE = timezone(timedelta(hours=5))
ARCHIVE = "Каталог стажировок"
CURRENT = "Текущий семестр"
NEXT = "Следующий семестр"


def seed(db):
    db.execute(text("SELECT pg_advisory_xact_lock(742019031)"))
    if db.scalar(select(m.Project.id).where(m.Project.title == ARCHIVE)):
        return "Примеры фильтров уже добавлены. Изменений нет."

    def add(model, **fields):
        row = model(**fields)
        db.add(row)
        db.flush()
        return row

    def account(login):
        return db.scalars(select(m.Account).filter_by(email=f"{login}@example.com")).one()

    curator, mentor, lead, inactive = map(account, ("curator", "mentor", "lead", "inactive"))
    day = today(db)
    week_start = day - timedelta(days=day.weekday())
    recent = max(week_start, day - timedelta(days=1))
    first = day.replace(day=1)
    next_month = (first + timedelta(days=32)).replace(day=1)

    def team(name):
        return db.scalars(select(m.Team).filter_by(name=name)).one()

    def term(name, period=CURRENT):
        return db.scalars(select(m.ProjectTeam).filter_by(
            team_id=team(name).id, period_name=period
        )).one()

    spectrum, impulse, vector, pulse, north, budget = map(
        term, ("Спектр", "Импульс", "Вектор", "Пульс", "Север", "Контур")
    )
    reserve, start = team("Резерв"), team("Старт")
    institute = db.scalars(select(m.University).filter_by(name="Тестовый институт")).one()
    beacon = add(m.Team, name="Маяк", university_id=institute.id)
    for group, group_team, names in [
        ("РИ-204", reserve, ("Тарасов Иван", "Соколова Алина", "Быков Олег")),
        ("ЭК-203", start, ("Павлова Полина", "Комаров Лев", "Морозова Надежда")),
        ("ПИ-301", beacon, ("Егорова Дарья", "Ким Дмитрий", "Васильев Арсений")),
    ]:
        roles = ("Тимлид", "Аналитик", "Frontend-разработчик")
        for role, name in zip(roles, names, strict=True):
            last_name, first_name = name.split()
            student = add(
                m.Student, full_name=name, last_name=last_name, first_name=first_name,
                university_id=group_team.university_id, study_group=group,
            )
            db.add(m.TeamMember(team_id=group_team.id, student_id=student.id,
                                joined_on=day - timedelta(days=180), role=role))

    def assign(project, group, status, begin, end, owners, period=CURRENT):
        item = add(
            m.ProjectTeam, project_id=project, team_id=group.id, period_name=period,
            starts_on=begin, ends_on=end, status=status,
            result="Каталог принят приёмной комиссией." if status == "completed" else "",
        )
        for owner in owners:
            db.add(m.ProjectTeamCurator(
                project_team_id=item.id, account_id=owner.id, joined_on=begin,
                left_on=end if status == "completed" else None,
            ))
        return item

    archive = add(
        m.Project, title=ARCHIVE, created_by=curator.id, status="completed",
        curators=[curator, mentor, lead], description="Поиск стажировок по учебному направлению.",
        expected_result="Публичный каталог с фильтрами и формой отклика.",
    )
    # The disabled demo account only appears in a closed period, without changing its access.
    closed = assign(archive.id, reserve, "completed", day - timedelta(days=52), recent,
                    [curator, inactive])
    paused = assign(vector.project_id, start, "paused", day - timedelta(days=20), day + timedelta(days=5),
                    [curator])
    guide = db.scalars(select(m.Project).filter_by(title="Навигатор стажёра")).one()
    active = assign(guide.id, beacon, "active", day - timedelta(days=25), day + timedelta(days=40),
                    [curator, lead])
    future = assign(spectrum.project_id, beacon, "active", day + timedelta(days=45),
                    day + timedelta(days=140), [curator], NEXT)

    meetings = []
    project_titles = dict(db.execute(select(m.Project.id, m.Project.title)).all())

    def meet(item, date, hour, status, title, notes="", place="Аудитория 305"):
        if date < item.starts_on or (item.ends_on and date > item.ends_on):
            raise ValueError(f"Дата {date} вне периода назначения №{item.id}. Изменения отменены.")
        start_at = datetime.combine(date, time(hour), ZONE)
        meeting = m.Meeting(
            team_id=item.team_id, project_team_id=item.id, starts_at=start_at,
            ends_at=start_at + timedelta(minutes=45), status=status, title=title, location=place,
            description=f"{title}. Проект «{project_titles[item.project_id]}».",
            minutes=notes,
        )
        db.add(meeting)
        meetings.append(meeting)
        return meeting

    # All four states are visible together even in the single-day view.
    report = meet(spectrum, day, 9, "completed", "Сверка расходов по категориям",
                  "Проверили округление сумм. Возвраты покажем отдельной строкой.")
    meet(spectrum, day, 11, "canceled", "Согласование цветовой схемы")
    draft = meet(spectrum, day, 15, "inProgress", "Разбор недельного отчёта",
                 "Сравниваем суммы по категориям с выпиской.", "Лаборатория 204")
    meet(spectrum, day, 18, "scheduled", "План тестирования отчёта")
    meet(spectrum, day + timedelta(days=1), 11, "scheduled", "Проверка экспорта в таблицу",
         place="https://example.com/meet/report")
    meet(spectrum, day + timedelta(days=7), 12, "scheduled", "Показ отчёта заказчику")
    meet(spectrum, next_month, 14, "scheduled", "Планирование нового релиза")
    meet(spectrum, day - timedelta(days=7), 10, "completed", "Сравнение банковских выписок",
         "Зафиксировали два формата дат и правила импорта.")
    meet(spectrum, first - timedelta(days=1), 12, "completed", "Итоги месяца",
         "Утвердили структуру отчёта и список категорий.")
    for period, title, result, milestone, decision in [
        ("Летняя школа", "Презентация прототипа", "Проверили подсчёт расходов за неделю.",
         "Пилот каталога", "Одобрили анкету для отклика на стажировку."),
        ("Прошлый семестр", "Защита карты отделений", "Приняли карту и инструкцию по поиску.",
         "Тест поиска стажировок", "Согласовали фильтры по городу и направлению."),
    ]:
        history = term("Спектр", period)
        meet(history, history.ends_on, 14, "completed", title, result)
        previous = assign(archive.id, reserve, "completed", history.starts_on, history.ends_on,
                          [curator], period)
        meet(previous, previous.ends_on, 16, "completed", milestone, decision)

    for item, hour, topic, notes, plan in [
        (impulse, 10, "Проверка импорта", "Добавили обработку пустых строк.", "Экспорт выписки"),
        (vector, 13, "Тест распознавания", "Выбрали десять голосовых команд.", "Запись диалогов"),
        (north, 14, "Сверка справочника", "Убрали дубли записей.", "Публикация справочника"),
        (budget, 16, "Разбор платежей", "Учли регулярные списания.", "Проверка прогноза"),
        (active, 17, "Путь стажёра", "Определили цели первой недели.", "Встреча с наставником"),
    ]:
        meet(item, recent, hour, "completed", topic, notes)
        meet(item, day, hour, "canceled", f"{topic} с заказчиком")
        planned = meet(item, day + timedelta(days=1), hour, "scheduled", plan)
        db.flush()
        db.add(m.MeetingTask(meeting_id=planned.id, position=0,
                             title=f"Подготовить материалы к встрече «{plan}»"))
    meet(vector, day, 12, "inProgress", "Разметка команд", "Слушаем записи с фоновым шумом.")
    meet(budget, day, 17, "inProgress", "Календарь платежей", "Проверяем перенос выходных дней.")
    meet(pulse, recent, 12, "completed", "Ревизия рассылок", "Согласовали паузу до получения данных.")
    meet(paused, recent, 15, "completed", "Согласование сценариев", "Ждём новую подборку диалогов.")
    meet(closed, recent, 11, "completed", "Защита каталога стажировок", "Каталог передан заказчику.")
    meet(future, future.starts_on, 11, "scheduled", "Установочная встреча по аналитике")
    # Optional local examples that do not exist on a fresh stand.
    project = db.scalar(select(m.Project).filter_by(title="Практикум", status="active"))
    group = db.scalar(select(m.Team).filter_by(name="ВПИКЕ"))
    if project and group and not db.scalar(select(m.ProjectTeam.id).where(
        (m.ProjectTeam.project_id == project.id) | (m.ProjectTeam.team_id == group.id)
    )):
        practicum = assign(project.id, group, "active", day, day + timedelta(days=30), [])
        meet(practicum, day + timedelta(days=1), 15, "scheduled", "Определение целей практикума")

    db.flush()
    students, curators = participants(db, [row.id for row in meetings])
    graded = set()
    for row in meetings:
        if row.status not in {"completed", "inProgress"}:
            continue
        roster = list(students[row.id].values())
        staff = list(curators[row.id])
        # Include present, absent and unmarked participants, also in a draft.
        for index, person in enumerate(roster[:4]):
            db.add(m.MeetingAttendance(meeting_id=row.id, student_id=person.student_id,
                                       present=index != 1))
        for index, aid in enumerate(staff[:2] if row is not report else staff[:1]):
            db.add(m.MeetingAttendance(meeting_id=row.id, account_id=aid, present=index == 0))

        if row.status != "completed" or not staff or not roster:
            continue
        owner = roster[0]
        db.add(m.MeetingTask(meeting_id=row.id, student_id=owner.student_id, role=owner.role,
                             title=f"Разослать итоги встречи «{row.title}»", done=True, position=0))
        aid = row.project_team_id
        if aid in graded:
            continue
        graded.add(aid)
        db.add(m.Artifact(project_team_id=aid, name=f"Материалы встречи «{row.title}» (пример)",
                          url=f"https://example.com/projects/{aid}"))
        for person, marks in zip(roster, [(78, 92, 100), (65, 80), (0,)], strict=False):
            sid = person.student_id
            for number, score in enumerate(marks, start=1):
                if db.get(m.Grade, (aid, sid, number)) is None:
                    db.add(m.Grade(
                        project_team_id=aid, student_id=sid, checkpoint=number, score=score,
                        account_id=staff[0], comment="Работа принята." if score else "Ожидаем сдачу.",
                    ))

    db.add_all([
        m.MeetingTask(meeting_id=report.id, title="Проверить суммы по возвратам",
                      account_id=curator.id, role="Куратор", position=1),
        m.MeetingTask(meeting_id=draft.id, title="Подготовить выписку за вторую неделю", position=0),
    ])
    return f"Добавлено встреч: {len(meetings)}. День проверки: {day}."


if (engine.url.host != "db" or engine.url.database not in {"practicum_qa", "practicum_check"}
        or engine.url.query):
    raise SystemExit("Разрешены только локальные базы стендов QA.")
with SessionLocal.begin() as session:
    result = seed(session)
print(result)
