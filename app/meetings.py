"""Shared meeting records and calendar projections for all employee views."""

from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AwareDatetime
from sqlalchemy import and_, delete, func, literal, or_, select
from sqlalchemy.orm import aliased

from app import models as m
from app import schemas as s
from app.ktalk import create_room
from app.resources import Limit, Offset
from app.security import CurrentAccount, Db, current_account
from app.services import (
    apply_values,
    assignment_curators,
    curator_on_date,
    delete_unreferenced,
    flush,
    get_or_404,
    local_date,
    merged_values,
    on_date,
)

router = APIRouter(dependencies=[Depends(current_account)], tags=["Meetings"])


def upcoming():
    return and_(m.Meeting.starts_at >= func.now(), m.Meeting.status.in_(("scheduled", "inProgress")))


def team_schedule(team_id):
    return select(m.Meeting).where(m.Meeting.team_id == team_id).order_by(
        m.Meeting.starts_at, m.Meeting.id
    )


def participants(db, ids):
    meetings = select(
        m.Meeting.id, m.Meeting.team_id, m.Meeting.project_team_id, m.Meeting.starts_at,
    ).where(m.Meeting.id.in_(ids))
    return meeting_rosters(db, meetings.subquery())


def meeting_rosters(db, meetings):
    """Fetch a whole page of dated rosters. Deduplicate legacy overlaps by student ID."""
    students, curators = defaultdict(dict), defaultdict(dict)
    day = local_date(meetings.c.starts_at)
    rows = db.execute(
        select(meetings.c.id, m.Student.id, m.Student.full_name, m.Student.study_group,
               m.University.name, m.TeamMember.role)
        .select_from(meetings)
        .join(m.TeamMember, m.TeamMember.team_id == meetings.c.team_id)
        .join(m.Student).join(m.University)
        .where(on_date(m.TeamMember.joined_on, m.TeamMember.left_on, day))
        .order_by(m.TeamMember.joined_on, m.TeamMember.id)
    )
    for mid, sid, name, group, university, role in rows:
        students[mid][sid] = s.MeetingStudent(
            student_id=sid, full_name=name, study_group=group, university_name=university, role=role
        )
    c = assignment_curators()
    rows = db.execute(
        select(meetings.c.id, m.Account.id, m.Account.full_name)
        .select_from(meetings)
        .join(c, c.c.project_team_id == meetings.c.project_team_id)
        .join(m.Account, m.Account.id == c.c.account_id)
        .where(curator_on_date(c, day))
        .order_by(m.Account.id)
    )
    for mid, aid, name in rows:
        curators[mid][aid] = s.MeetingCurator(account_id=aid, full_name=name)
    return students, curators


def task_query():
    return (
        select(m.MeetingTask, func.coalesce(m.Student.full_name, m.Account.full_name))
        .select_from(m.MeetingTask)
        .outerjoin(m.Student, m.Student.id == m.MeetingTask.student_id)
        .outerjoin(m.Account, m.Account.id == m.MeetingTask.account_id)
    )


def task_read(task, name):
    return s.TaskRead(meeting_id=task.meeting_id, id=task.id, title=task.title, done=task.done,
                      student_id=task.student_id, account_id=task.account_id,
                      role=task.role, owner_name=name)


def previous_task_filter(target):
    # Use the original task ID for rollovers. Null assignments only match null assignments.
    return and_(
        m.Meeting.team_id == target.team_id,
        m.Meeting.project_team_id.is_not_distinct_from(target.project_team_id),
        m.Meeting.starts_at < target.starts_at,
        m.Meeting.id != target.id,
        m.Meeting.status != "canceled",
        ~m.MeetingTask.done,
    )


def meeting_tasks(db, ids):
    current, previous = defaultdict(list), defaultdict(list)
    target = aliased(m.Meeting)
    rows = db.execute(
        task_query().add_columns(target.id)
        .join(m.Meeting, m.Meeting.id == m.MeetingTask.meeting_id)
        .join(target, or_(target.id == m.MeetingTask.meeting_id, previous_task_filter(target)))
        .where(target.id.in_(ids))
        .order_by(m.Meeting.starts_at, m.Meeting.id, m.MeetingTask.position, m.MeetingTask.id)
    )
    for task, name, mid in rows:
        group = current if mid == task.meeting_id else previous
        group[mid].append(task_read(task, name))
    return current, previous


def meeting_views(db, items, account_id, *, roster=None):
    if not items:
        return []
    ids = [item.id for item in items]
    students, curators = roster or participants(db, ids)
    titles = dict(db.execute(
        select(m.ProjectTeam.id, m.Project.title).join(m.Project)
        .where(m.ProjectTeam.id.in_({item.project_team_id for item in items if item.project_team_id}))
    ).all())
    attendance = defaultdict(list)
    for mark in db.scalars(select(m.MeetingAttendance).where(
        m.MeetingAttendance.meeting_id.in_(ids)
    ).order_by(m.MeetingAttendance.id)):
        attendance[mark.meeting_id].append(mark)
    current, previous = meeting_tasks(db, ids)
    return [
        s.MeetingRead(
            **s.MeetingFields.model_validate(item).model_dump(),
            id=item.id, version=item.version, team_id=item.team_id, ktalk_url=item.ktalk_url,
            project_title=titles.get(item.project_team_id), mine=account_id in curators[item.id],
            students=list(students[item.id].values()), curators=list(curators[item.id].values()),
            attendance=attendance[item.id], tasks=current[item.id], previous_tasks=previous[item.id],
        ) for item in items
    ]


def calendar_views(db, rows, account_id):
    items = meeting_views(db, [meeting for meeting, _ in rows], account_id)
    return [{**item.model_dump(), "team_name": name}
            for item, (_, name) in zip(items, rows, strict=True)]


def next_for_team(db, team_id, account_id, assignment_id=None):
    query = team_schedule(team_id).where(upcoming())
    if assignment_id is not None:
        query = query.where(m.Meeting.project_team_id == assignment_id)
    item = db.scalar(query.limit(1))
    return meeting_views(db, [item], account_id)[0] if item else None


def resolve_assignment(db, team_id, start, selected, *, explicit):
    day = local_date(start)
    choices = list(db.scalars(select(m.ProjectTeam.id).where(
        m.ProjectTeam.team_id == team_id, on_date(m.ProjectTeam.starts_on, m.ProjectTeam.ends_on, day)
    )))
    if selected in choices:
        return selected
    if explicit and selected is not None:
        get_or_404(db, m.ProjectTeam, selected)
        raise HTTPException(422, "Выберите назначение этой команды, действующее на дату встречи.")
    if len(choices) > 1:
        raise HTTPException(422, "На дату встречи есть несколько проектов. Выберите назначение команды.")
    return choices[0] if choices else None


def owner_role(person, students, curators):
    if person.student_id is not None:
        if person.student_id not in students:
            raise HTTPException(422, "Студент не входит в состав команды на дату встречи.")
        return students[person.student_id].role
    if person.account_id is not None:
        if person.account_id not in curators:
            raise HTTPException(422, "Сотрудник не входит в число кураторов на дату встречи.")
        return "Куратор"
    return None


def save_record(db, item, payload, account_id, *, moved=False):
    # Flush within the transaction so the read and validation paths use exactly the same date.
    flush(db)
    db.refresh(item)  # Return PostgreSQL's UTC timestamps consistently on POST, PATCH and GET.
    if item.project_team_id is not None:
        # A concurrent project edit must see these marks before it can remove a curator.
        db.scalar(select(m.Project.id).join(m.ProjectTeam)
                  .where(m.ProjectTeam.id == item.project_team_id)
                  .with_for_update(read=True, of=m.Project))
    roster = participants(db, [item.id])
    students, curators = roster[0][item.id], roster[1][item.id]
    attendance = m.MeetingAttendance.meeting_id == item.id
    if payload.attendance is not None:
        seen = set()
        db.execute(delete(m.MeetingAttendance).where(attendance))
        for mark in payload.attendance:
            key = (mark.student_id, mark.account_id)
            if key in seen:
                raise HTTPException(422, "Укажите только одну отметку на каждого участника.")
            seen.add(key)
            owner_role(mark, students, curators)
            db.add(m.MeetingAttendance(meeting_id=item.id, **mark.model_dump()))
    elif moved:
        for mark in db.scalars(select(m.MeetingAttendance).where(attendance)):
            owner_role(mark, students, curators)

    if payload.tasks is not None or moved:
        existing = {task.id: task for task in db.scalars(
            select(m.MeetingTask).where(m.MeetingTask.meeting_id == item.id)
        )}
        if payload.tasks is None:
            for task in existing.values():
                task.role = owner_role(task, students, curators)
        else:
            for position, row in enumerate(payload.tasks):
                if row.id is None:
                    task = m.MeetingTask(meeting_id=item.id)
                    db.add(task)
                else:
                    task = existing.pop(row.id, None)
                    if task is None:
                        raise HTTPException(422, "Задача отсутствует в этой встрече или указана дважды.")
                task.position = position
                task.title, task.done = row.title, row.done
                task.student_id, task.account_id = row.student_id, row.account_id
                task.role = owner_role(row, students, curators)
            for task in existing.values():
                db.delete(task)
    flush(db)
    result = meeting_views(db, [item], account_id, roster=roster)[0]
    db.commit()
    return result


@router.post("/teams/{team_id}/meetings", response_model=s.MeetingRead, status_code=201)
def create_meeting(team_id: int, payload: s.MeetingCreate, db: Db, account: CurrentAccount):
    get_or_404(db, m.Team, team_id, lock=True)
    item = m.Meeting(team_id=team_id, **payload.model_dump(include=set(s.MeetingFields.model_fields)))
    item.project_team_id = resolve_assignment(
        db, team_id, item.starts_at, item.project_team_id, explicit=True,
    )
    db.add(item)
    return save_record(db, item, payload, account.id)


@router.post("/meetings", response_model=s.MeetingRead, status_code=201)
def create_calendar_meeting(payload: s.CalendarMeetingCreate, db: Db, account: CurrentAccount):
    return create_meeting(payload.team_id, payload, db, account)


@router.get("/teams/{team_id}/meetings", response_model=list[s.MeetingRead])
def team_meetings(team_id: int, db: Db, account: CurrentAccount, offset: Offset = 0, limit: Limit = 50):
    get_or_404(db, m.Team, team_id)
    items = db.scalars(team_schedule(team_id).offset(offset).limit(limit)).all()
    return meeting_views(db, items, account.id)


@router.get("/teams/{team_id}/meeting-preview", response_model=s.MeetingPreview)
def preview_meeting(
    team_id: int, starts_at: AwareDatetime, db: Db, project_team_id: s.PositiveId | None = None,
    meeting_id: s.PositiveId | None = None,
):
    """Preview a move using the same membership dates and curator history as the saved meeting."""
    get_or_404(db, m.Team, team_id)
    assignment = resolve_assignment(db, team_id, starts_at, project_team_id, explicit=True)
    proposed = select(
        literal(0).label("id"), literal(team_id).label("team_id"),
        literal(assignment, type_=m.ProjectTeam.id.type).label("project_team_id"),
        literal(starts_at, type_=m.Meeting.starts_at.type).label("starts_at"),
    )
    students, curators = meeting_rosters(db, proposed.subquery())
    target = m.Meeting(
        id=meeting_id or 0, team_id=team_id, project_team_id=assignment, starts_at=starts_at,
    )
    previous = db.execute(
        task_query().join(m.Meeting, m.Meeting.id == m.MeetingTask.meeting_id)
        .where(previous_task_filter(target))
        .order_by(m.Meeting.starts_at, m.Meeting.id, m.MeetingTask.position, m.MeetingTask.id)
    )
    return s.MeetingPreview(
        students=list(students[0].values()), curators=list(curators[0].values()),
        previous_tasks=[task_read(task, name) for task, name in previous],
    )


@router.get("/teams/{team_id}/meetings/next", response_model=s.MeetingRead | None)
def next_meeting(team_id: int, db: Db, account: CurrentAccount):
    get_or_404(db, m.Team, team_id)
    return next_for_team(db, team_id, account.id)


@router.get("/meetings/{meeting_id}", response_model=s.MeetingRead)
def meeting(meeting_id: int, db: Db, account: CurrentAccount):
    return meeting_views(db, [get_or_404(db, m.Meeting, meeting_id)], account.id)[0]


@router.patch("/meetings/{meeting_id}", response_model=s.MeetingRead)
def edit_meeting(meeting_id: int, payload: s.MeetingUpdate, db: Db, account: CurrentAccount):
    completed = set(payload.completed_previous_task_ids)
    if completed:
        # Lock all involved meetings in the same order before locking teams or editing tasks.
        sources = select(m.MeetingTask.meeting_id).where(m.MeetingTask.id.in_(completed))
        locked = {row.id: row for row in db.scalars(
            select(m.Meeting).where(or_(m.Meeting.id == meeting_id, m.Meeting.id.in_(sources)))
            .order_by(m.Meeting.id).with_for_update()
        )}
        item = locked.get(meeting_id)
        if item is None:
            raise HTTPException(404, "Meeting not found")
    else:
        item = get_or_404(db, m.Meeting, meeting_id, lock=True)
    if payload.version is not None and payload.version != item.version:
        raise HTTPException(409, "Встреча уже изменена. Обновите данные перед сохранением.")
    team_id = payload.team_id or item.team_id
    for tid in sorted({item.team_id, team_id}):
        get_or_404(db, m.Team, tid, lock=True)
    fields = payload.model_dump(exclude_unset=True, include=set(s.MeetingFields.model_fields))
    values = merged_values(item, fields, s.MeetingFields)
    if team_id != item.team_id or "starts_at" in fields or "project_team_id" in fields:
        values.project_team_id = resolve_assignment(
            db, team_id, values.starts_at, values.project_team_id,
            explicit="project_team_id" in fields,
        )
    moved = (
        team_id != item.team_id or values.starts_at != item.starts_at
        or values.project_team_id != item.project_team_id
    )
    item.team_id = team_id
    apply_values(item, values)
    item.version += 1
    if completed:
        tasks = list(db.scalars(
            select(m.MeetingTask).join(m.Meeting)
            .where(m.MeetingTask.id.in_(completed), previous_task_filter(item))
        ))
        if len(tasks) != len(completed):
            raise HTTPException(409, "Список задач прошлых встреч изменился. Обновите данные.")
        for task in tasks:
            task.done = True
        for source_id in {task.meeting_id for task in tasks}:
            locked[source_id].version += 1
    return save_record(db, item, payload, account.id, moved=moved)


@router.patch("/meeting-tasks/{task_id}", response_model=s.TaskRead)
def edit_task(task_id: int, payload: s.TaskUpdate, db: Db):
    # Lock the source meeting before changing any task, just like a whole-list PATCH.
    task = get_or_404(db, m.MeetingTask, task_id)
    item = get_or_404(db, m.Meeting, task.meeting_id, lock=True)
    task = get_or_404(db, m.MeetingTask, task_id, lock=True)
    if task.done != payload.done:
        task.done = payload.done
        item.version += 1
    flush(db)
    result = task_read(*db.execute(task_query().where(m.MeetingTask.id == task_id)).one())
    db.commit()
    return result


@router.put("/meetings/{meeting_id}/ktalk-room", response_model=s.MeetingRead)
def attach_ktalk_room(meeting_id: int, db: Db, account: CurrentAccount):
    item = get_or_404(db, m.Meeting, meeting_id, lock=True)
    if not item.ktalk_url:
        item.ktalk_url = create_room(item.ktalk_room_key, item.title)
        item.version += 1
        flush(db)
    result = meeting_views(db, [item], account.id)[0]
    db.commit()
    return result


@router.delete("/meetings/{meeting_id}", status_code=204)
def delete_meeting(meeting_id: int, db: Db):
    delete_unreferenced(db, get_or_404(db, m.Meeting, meeting_id, lock=True))
    return Response(status_code=204)
