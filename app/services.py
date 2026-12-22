from datetime import date

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import Date, and_, func, null, or_, select, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models as m
from app.db import Base


def local_date(timestamp):
    return func.timezone("Asia/Yekaterinburg", timestamp).cast(Date)


def today(db: Session) -> date:
    return db.scalar(select(local_date(func.now())))


def on_date(start, end, day):
    return and_(start <= day, or_(end.is_(None), end >= day))


def overlap():
    return and_(
        m.TeamMember.team_id == m.ProjectTeam.team_id,
        or_(m.TeamMember.left_on.is_(None), m.ProjectTeam.starts_on <= m.TeamMember.left_on),
        or_(m.ProjectTeam.ends_on.is_(None), m.TeamMember.joined_on <= m.ProjectTeam.ends_on),
    )


def assignment_curators():
    """Curators with effective dates. The assignment itself bounds all three sources."""
    project = union_all(
        select(m.ProjectCurator.project_id, m.ProjectCurator.account_id,
               m.ProjectCurator.joined_on, null().cast(Date).label("left_on")),
        select(m.FormerProjectCurator.project_id, m.FormerProjectCurator.account_id,
               m.FormerProjectCurator.joined_on, m.FormerProjectCurator.left_on),
    ).subquery()
    return union_all(
        select(m.ProjectTeam.id.label("project_team_id"), project.c.account_id,
               project.c.joined_on, project.c.left_on)
        .join(project, project.c.project_id == m.ProjectTeam.project_id),
        select(m.ProjectTeamCurator.project_team_id, m.ProjectTeamCurator.account_id,
               m.ProjectTeamCurator.joined_on, m.ProjectTeamCurator.left_on),
    ).subquery()


def curator_on_date(curators, day):
    return and_(
        or_(curators.c.joined_on.is_(None), curators.c.joined_on <= day),
        or_(curators.c.left_on.is_(None), curators.c.left_on >= day),
    )


def my_assignment(account_id, day):
    # Current assignments use today's effective curators. For other periods show
    # anyone responsible for at least one day of that period.
    c = assignment_curators()
    active = on_date(m.ProjectTeam.starts_on, m.ProjectTeam.ends_on, day)
    return select(c.c.account_id).where(
        c.c.project_team_id == m.ProjectTeam.id, c.c.account_id == account_id,
        or_(c.c.left_on.is_(None), c.c.left_on >= m.ProjectTeam.starts_on),
        or_(c.c.joined_on.is_(None), m.ProjectTeam.ends_on.is_(None),
            c.c.joined_on <= m.ProjectTeam.ends_on),
        or_(~active, curator_on_date(c, day)),
    ).exists()


def get_or_404(db: Session, model: type[Base], item_id: int, *, lock=False):
    if item_id <= 0 or item_id > 9223372036854775807:
        raise HTTPException(404, "Record not found")
    item = db.get(model, item_id, with_for_update=lock, populate_existing=lock)
    if item is None:
        raise HTTPException(404, f"{model.__tablename__} not found")
    return item


def save(db: Session, item):
    db.add(item)
    commit(db)
    db.refresh(item)
    return item


CONFLICTS = {
    "uq_account_email": (409, "Сотрудник с такой почтой уже зарегистрирован."),
    "uq_university_name": (409, "Вуз с таким названием уже есть."),
    "member_overlap": (409, "В эти даты студент уже состоит в команде. Дата выхода включается в период."),
    "assignment_overlap": (409, "У команды уже есть назначение на этот проект в указанные даты."),
    "curator_overlap": (409, "Куратор уже назначен на этот период."),
    "curator_outside_assignment": (422, "Даты участия куратора должны входить в период назначения команды."),
    "meeting_outside_assignment": (422, "Период назначения должен включать даты связанных встреч."),
}


def flush(db: Session):
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        code, message = CONFLICTS.get(
            exc.orig.diag.constraint_name,
            (409, "Проверьте, нет ли дубликата, пересечения дат или ссылки на удалённую запись."),
        )
        raise HTTPException(code, message) from exc


def commit(db: Session):
    flush(db)
    db.commit()


def merged_values(item, patch: BaseModel | dict, full_schema: type[BaseModel]):
    values = {field: getattr(item, field) for field in full_schema.model_fields}
    values.update(patch if isinstance(patch, dict) else patch.model_dump(exclude_unset=True))
    try:
        return full_schema.model_validate(values)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_context=False, include_input=False)) from exc


def apply_values(item, validated: BaseModel):
    for field, value in validated.model_dump().items():
        setattr(item, field, value)


def update(db: Session, item, patch: BaseModel, full_schema: type[BaseModel]):
    apply_values(item, merged_values(item, patch, full_schema))
    return save(db, item)


def delete_unreferenced(db: Session, item):
    db.delete(item)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Запись используется в истории. Удаление невозможно.") from exc


def list_records(db: Session, model: type[Base], offset: int, limit: int, *filters):
    return db.scalars(
        select(model).where(*filters).order_by(model.id).offset(offset).limit(limit)
    ).all()
