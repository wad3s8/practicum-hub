"""Optional, insert-only example for the original Спектр assignment in practicum_qa."""

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import text

from app import models as m
from app.db import SessionLocal, engine

TITLE = "Пример протокола"
if engine.url.database != "practicum_qa" or engine.url.host != "db" or engine.url.query:
    raise SystemExit("Разрешена только локальная база practicum_qa.")


def seed(db):
    if db.scalar(text("SELECT current_database()")) != "practicum_qa":
        raise SystemExit("Неожиданная база данных.")
    db.execute(text("SELECT pg_advisory_xact_lock(742019031)"))
    if db.execute(text("SELECT version_num FROM alembic_version")).scalar_one() != "0005":
        raise SystemExit("Ожидалась миграция 0005.")
    day = db.scalar(text("SELECT (now() AT TIME ZONE 'Asia/Yekaterinburg')::date - 1"))
    assignment = db.scalar(text("""
        SELECT a.id FROM project_team a
        JOIN team t ON t.id = a.team_id
        JOIN project p ON p.id = a.project_id
        JOIN project_team_curator c ON c.project_team_id = a.id
        JOIN account u ON u.id = c.account_id
        WHERE a.id = 1 AND t.id = 1 AND t.name = 'Спектр'
          AND p.id = 1 AND p.title = 'Аналитика расходов' AND p.status = 'active'
          AND a.period_name = 'Текущий семестр' AND a.status = 'active'
          AND a.ends_on - a.starts_on = 105 AND a.starts_on <= :day AND a.ends_on > :day
          AND u.id = 2 AND u.email = 'curator@example.com' AND u.full_name = 'Миронов Никита'
          AND u.is_active AND u.system_role = 'curator'
          AND c.joined_on = a.starts_on AND c.left_on IS NULL
        FOR UPDATE OF t, a NOWAIT FOR SHARE OF p, c, u NOWAIT
    """), {"day": day})
    members = db.execute(text("""
        SELECT s.id, s.full_name, s.study_group, tm.role
        FROM team_member tm JOIN student s ON s.id = tm.student_id
        WHERE tm.team_id = 1 AND s.id IN (1, 3, 5)
          AND :day <@ daterange(tm.joined_on, tm.left_on, '[]')
        ORDER BY s.id FOR SHARE NOWAIT
    """), {"day": day}).all()
    if not assignment or members != [
        (1, "Волкова Анна Игоревна", "РИ-101", "Тимлид"),
        (3, "Смирнова Мария", "ИС-101", "Дизайнер"),
        (5, "Волкова Анна Игоревна", "ЭК-101", "Тестировщик"),
    ]:
        raise SystemExit("Назначение или участники не совпадают с демоданными. Изменений нет.")

    meetings = db.execute(text("""
        SELECT id, title FROM meeting WHERE project_team_id = 1 ORDER BY id FOR SHARE NOWAIT
    """)).all()
    for mid, title in meetings:
        if title == TITLE:
            return f"Найдена демовстреча ID {mid}. Изменений нет."
    original = [(1, "Планирование спринта"), (3, "Ретроспектива"), (6, "Защита макетов")]
    if meetings != original or db.scalar(text("""
        SELECT EXISTS (SELECT FROM grade WHERE project_team_id = 1)
            OR EXISTS (SELECT FROM artifact WHERE project_team_id = 1)
            OR EXISTS (SELECT FROM meeting m WHERE m.project_team_id = 1 AND (
                status <> 'scheduled' OR version <> 1 OR ends_at IS NOT NULL
                OR location <> '' OR minutes <> ''
                OR EXISTS (SELECT FROM meeting_task WHERE meeting_id = m.id)
                OR EXISTS (SELECT FROM meeting_attendance WHERE meeting_id = m.id)))
    """)):
        return "В назначении уже есть данные или изменился набор встреч. Изменений нет."

    start = datetime.combine(day, time(15, 0), timezone(timedelta(hours=5)))
    meeting = m.Meeting(
        team_id=1, project_team_id=1, title=TITLE, status="completed",
        starts_at=start, ends_at=start + timedelta(minutes=45), location="Аудитория 301",
        description="Разбор макета недельного отчёта о расходах.",
        minutes="Сверили суммы по категориям с выпиской. Решили вынести возвраты в отдельную строку. "
                "Мария покажет обновлённый макет на следующей встрече.",
    )
    db.add(meeting)
    db.flush()
    for sid, present in [(1, True), (3, True), (5, False)]:
        db.add(m.MeetingAttendance(meeting_id=meeting.id, student_id=sid, present=present))
    db.add(m.MeetingAttendance(meeting_id=meeting.id, account_id=2, present=True))
    db.add(m.MeetingTask(meeting_id=meeting.id, student_id=3, role="Дизайнер", position=0,
                         title="Добавить строку возвратов в макет недельного отчёта", done=False))
    for point, score, comment in [
        (1, 80, "Сценарии описаны. Добавьте пример недели без покупок."),
        (2, 90, "На макете хорошо видны основные категории. Уточните подписи осей."),
        (3, 100, "Все сценарии проверены на прототипе, замечания учтены."),
    ]:
        db.add(m.Grade(project_team_id=1, student_id=3, checkpoint=point, score=score,
                       comment=comment, account_id=2))
    db.add(m.Artifact(project_team_id=1, name="Макет отчёта (демонстрационная ссылка)",
                      url="https://example.com/"))
    return f"Добавлена демовстреча ID {meeting.id}."


with SessionLocal.begin() as session:
    message = seed(session)
print(message)
