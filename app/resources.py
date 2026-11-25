from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import models as m
from app import schemas as s
from app.ktalk import create_room
from app.security import CurrentAccount, Db, current_account
from app.services import (
    commit,
    delete_unreferenced,
    get_or_404,
    list_records,
    merged_values,
    save,
    update,
)

router = APIRouter(dependencies=[Depends(current_account)])
Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=100)]


@router.post(
    "/universities", response_model=s.UniversityRead, status_code=201, tags=["Universities"]
)
def create_university(payload: s.UniversityCreate, db: Db):
    return save(db, m.University(**payload.model_dump()))


@router.get("/universities", response_model=list[s.UniversityRead], tags=["Universities"])
def universities(db: Db, q: Annotated[str | None, Query(max_length=200)] = None, offset: Offset = 0, limit: Limit = 50):
    return list_records(db, m.University, offset, limit, *([m.University.name.icontains(q, autoescape=True)] if q else []))


@router.patch(
    "/universities/{university_id}", response_model=s.UniversityRead, tags=["Universities"]
)
def edit_university(university_id: int, payload: s.UniversityCreate, db: Db):
    return update(db, get_or_404(db, m.University, university_id), payload, s.UniversityCreate)


@router.delete("/universities/{university_id}", status_code=204, tags=["Universities"])
def delete_university(university_id: int, db: Db):
    delete_unreferenced(db, get_or_404(db, m.University, university_id))
    return Response(status_code=204)


def check_student_duplicate(db, payload: s.StudentCreate, allow_duplicate: bool, exclude_id=None):
    if allow_duplicate:
        return
    query = select(m.Student.id).where(
        m.Student.university_id == payload.university_id,
        func.lower(m.Student.full_name) == payload.full_name.lower(),
        func.lower(m.Student.study_group) == payload.study_group.lower(),
    )
    if exclude_id is not None:
        query = query.where(m.Student.id != exclude_id)
    candidates = list(db.scalars(query.limit(20)))
    if candidates:
        raise HTTPException(
            409,
            {
                "message": "Possible duplicate student. Review matches; use allow_duplicate=true to confirm.",
                "student_ids": candidates,
            },
        )


@router.post("/students", response_model=s.StudentRead, status_code=201, tags=["Students"])
def create_student(payload: s.StudentCreate, db: Db, allow_duplicate: bool = False):
    get_or_404(db, m.University, payload.university_id)
    check_student_duplicate(db, payload, allow_duplicate)
    return save(db, m.Student(**payload.model_dump()))


@router.get("/students", response_model=list[s.StudentRead], tags=["Students"])
def students(
    db: Db,
    q: Annotated[str | None, Query(max_length=200)] = None,
    university_id: s.PositiveId | None = None,
    team_id: s.PositiveId | None = None,
    offset: Offset = 0,
    limit: Limit = 50,
):
    filters = []
    if q:
        filters.append(m.Student.full_name.icontains(q, autoescape=True)
                       | m.Student.study_group.icontains(q, autoescape=True))
    if university_id is not None:
        filters.append(m.Student.university_id == university_id)
    if team_id is not None:
        filters.append(
            m.Student.id.in_(select(m.TeamMember.student_id).where(m.TeamMember.team_id == team_id))
        )
    return list_records(db, m.Student, offset, limit, *filters)


@router.get("/students/{student_id}", response_model=s.StudentRead, tags=["Students"])
def student(student_id: int, db: Db):
    return get_or_404(db, m.Student, student_id)


@router.patch("/students/{student_id}", response_model=s.StudentRead, tags=["Students"])
def edit_student(student_id: int, payload: s.StudentUpdate, db: Db, allow_duplicate: bool = False):
    item = get_or_404(db, m.Student, student_id)
    fields = payload.model_dump(exclude_unset=True)
    name_fields = {"first_name", "last_name", "middle_name"}
    if name_fields & fields.keys():
        if "full_name" in fields:
            raise HTTPException(422, "Update full_name or structured name fields, not both")
        parts = {k: fields.get(k, getattr(item, k)) for k in name_fields}
        fields["full_name"] = " ".join(parts[k] for k in ("last_name", "first_name", "middle_name") if parts[k])
    elif "full_name" in fields:
        fields.update(dict.fromkeys(name_fields))
    payload = s.StudentUpdate(**fields)
    values = merged_values(item, payload, s.StudentCreate)
    get_or_404(db, m.University, values.university_id)
    check_student_duplicate(db, values, allow_duplicate, exclude_id=student_id)
    return update(db, item, payload, s.StudentCreate)


@router.delete("/students/{student_id}", status_code=204, tags=["Students"])
def delete_student(student_id: int, db: Db):
    delete_unreferenced(db, get_or_404(db, m.Student, student_id))
    return Response(status_code=204)


@router.get(
    "/students/{student_id}/memberships", response_model=list[s.MemberRead], tags=["Students"]
)
def student_memberships(student_id: int, db: Db, offset: Offset = 0, limit: Limit = 50):
    get_or_404(db, m.Student, student_id)
    return list_records(db, m.TeamMember, offset, limit, m.TeamMember.student_id == student_id)


@router.post("/teams", response_model=s.TeamRead, status_code=201, tags=["Teams"])
def create_team(payload: s.TeamFormCreate, db: Db):
    if payload.university_id is not None:
        get_or_404(db, m.University, payload.university_id)
    if len({member.student_id for member in payload.members}) != len(payload.members):
        raise HTTPException(422, "Each student may appear only once in initial members")
    for member in payload.members:
        get_or_404(db, m.Student, member.student_id)
    item = m.Team(**payload.model_dump(exclude={"members"}))
    db.add(item)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Conflicting team data") from exc
    for member in payload.members:
        db.add(m.TeamMember(team_id=item.id, **member.model_dump()))
    commit(db)
    db.refresh(item)
    return item


@router.get("/teams", response_model=list[s.TeamRead], tags=["Teams"])
def teams(
    db: Db,
    q: Annotated[str | None, Query(max_length=200)] = None,
    offset: Offset = 0,
    limit: Limit = 50,
):
    filters = [m.Team.name.icontains(q, autoescape=True)] if q else []
    return list_records(db, m.Team, offset, limit, *filters)


@router.get("/teams/{team_id}", response_model=s.TeamRead, tags=["Teams"])
def team(team_id: int, db: Db):
    return get_or_404(db, m.Team, team_id)


@router.get("/teams/{team_id}/form", response_model=s.TeamFormRead, tags=["Teams"])
def team_form(team_id: int, db: Db):
    item = get_or_404(db, m.Team, team_id)
    return {**s.TeamRead.model_validate(item).model_dump(), "members": db.scalars(
        select(m.TeamMember).where(m.TeamMember.team_id == team_id, m.TeamMember.left_on.is_(None))
        .order_by(m.TeamMember.id)
    ).all()}


@router.get("/lookups/team-roles", response_model=list[str], tags=["Lookups"])
def team_roles():
    return ["Тимлид", "Аналитик", "Дизайнер", "Backend-разработчик", "Frontend-разработчик", "Тестировщик", "member"]


@router.patch("/teams/{team_id}", response_model=s.TeamRead, tags=["Teams"])
def edit_team(team_id: int, payload: s.TeamFormUpdate, db: Db):
    item = get_or_404(db, m.Team, team_id)
    db.refresh(item, with_for_update=True)
    fields = payload.model_dump(exclude_unset=True, exclude={"new_members", "member_updates"})
    values = merged_values(item, s.TeamFormUpdate(**fields), s.TeamCreate)
    if values.university_id is not None:
        get_or_404(db, m.University, values.university_id)
    if len({patch.id for patch in payload.member_updates}) != len(payload.member_updates):
        raise HTTPException(422, "Duplicate membership IDs")
    changes = []
    for patch in payload.member_updates:
        member = get_or_404(db, m.TeamMember, patch.id)
        if member.team_id != team_id:
            raise HTTPException(404, "Membership not found in this team")
        validated = merged_values(member, s.MemberUpdate(**patch.model_dump(exclude={"id"}, exclude_unset=True)), s.MemberCreate)
        changes.append((member, validated))
    for member in payload.new_members:
        get_or_404(db, m.Student, member.student_id)
    for field, value in values.model_dump().items():
        setattr(item, field, value)
    for member, validated in changes:
        for field, value in validated.model_dump().items():
            setattr(member, field, value)
    # Flush closed memberships before adding a returning student.
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Conflicting membership changes") from exc
    for member in payload.new_members:
        db.add(m.TeamMember(team_id=team_id, **member.model_dump()))
    commit(db)
    db.refresh(item)
    return item


@router.delete("/teams/{team_id}", status_code=204, tags=["Teams"])
def delete_team(team_id: int, db: Db):
    delete_unreferenced(db, get_or_404(db, m.Team, team_id))
    return Response(status_code=204)


def team_meetings_query(team_id: int):
    return select(m.Meeting).where(m.Meeting.team_id == team_id).order_by(
        m.Meeting.starts_at, m.Meeting.id
    )


@router.post("/teams/{team_id}/meetings", response_model=s.MeetingRead, status_code=201, tags=["Meetings"])
def create_meeting(team_id: int, payload: s.MeetingCreate, db: Db):
    get_or_404(db, m.Team, team_id)
    return save(db, m.Meeting(team_id=team_id, **payload.model_dump()))


@router.get("/teams/{team_id}/meetings", response_model=list[s.MeetingRead], tags=["Meetings"])
def team_meetings(team_id: int, db: Db, offset: Offset = 0, limit: Limit = 50):
    get_or_404(db, m.Team, team_id)
    return db.scalars(team_meetings_query(team_id).offset(offset).limit(limit)).all()


@router.get("/teams/{team_id}/meetings/next", response_model=s.MeetingRead | None, tags=["Meetings"])
def next_meeting(team_id: int, db: Db):
    get_or_404(db, m.Team, team_id)
    return db.scalar(team_meetings_query(team_id).where(m.Meeting.starts_at >= func.now()).limit(1))


@router.get("/meetings/{meeting_id}", response_model=s.MeetingRead, tags=["Meetings"])
def meeting(meeting_id: int, db: Db):
    return get_or_404(db, m.Meeting, meeting_id)


@router.patch("/meetings/{meeting_id}", response_model=s.MeetingRead, tags=["Meetings"])
def edit_meeting(meeting_id: int, payload: s.MeetingUpdate, db: Db):
    return update(db, get_or_404(db, m.Meeting, meeting_id), payload, s.MeetingCreate)


@router.put("/meetings/{meeting_id}/ktalk-room", response_model=s.MeetingRead, tags=["Meetings"])
def attach_ktalk_room(meeting_id: int, db: Db):
    if not 0 < meeting_id <= 9223372036854775807:
        raise HTTPException(404, "Meeting not found")
    item = db.get(m.Meeting, meeting_id, with_for_update=True)
    if item is None:
        raise HTTPException(404, "Meeting not found")
    if item.ktalk_url:
        return item
    item.ktalk_url = create_room(item.ktalk_room_key, item.title)
    return save(db, item)


@router.delete("/meetings/{meeting_id}", status_code=204, tags=["Meetings"])
def delete_meeting(meeting_id: int, db: Db):
    delete_unreferenced(db, get_or_404(db, m.Meeting, meeting_id))
    return Response(status_code=204)


@router.post(
    "/teams/{team_id}/members", response_model=s.MemberRead, status_code=201, tags=["Team members"]
)
def add_member(team_id: int, payload: s.MemberCreate, db: Db):
    get_or_404(db, m.Team, team_id)
    get_or_404(db, m.Student, payload.student_id)
    return save(db, m.TeamMember(team_id=team_id, **payload.model_dump()))


@router.get("/teams/{team_id}/members", response_model=list[s.MemberRead], tags=["Team members"])
def members(team_id: int, db: Db, active_only: bool = False, offset: Offset = 0, limit: Limit = 50):
    get_or_404(db, m.Team, team_id)
    filters = [m.TeamMember.team_id == team_id]
    if active_only:
        filters.append(m.TeamMember.left_on.is_(None))
    return list_records(db, m.TeamMember, offset, limit, *filters)


@router.patch(
    "/teams/{team_id}/members/{member_id}", response_model=s.MemberRead, tags=["Team members"]
)
def edit_member(team_id: int, member_id: int, payload: s.MemberUpdate, db: Db):
    item = get_or_404(db, m.TeamMember, member_id)
    if item.team_id != team_id:
        raise HTTPException(404, "Membership not found in this team")
    return update(db, item, payload, s.MemberCreate)


def selected_curators(db, ids):
    if ids is None or len(set(ids)) != len(ids):
        raise HTTPException(422, "Expected a list of distinct curator IDs")
    accounts = db.scalars(select(m.Account).where(
        m.Account.id.in_(ids), m.Account.system_role == "curator", m.Account.is_active
    )).all()
    if len(accounts) != len(ids):
        raise HTTPException(422, "All selected accounts must be active curators")
    return accounts


@router.post("/projects", response_model=s.ProjectRead, status_code=201, tags=["Projects"])
def create_project(payload: s.ProjectCreate, db: Db, account: CurrentAccount):
    return save(db, m.Project(created_by=account.id, curators=selected_curators(db, payload.curator_ids),
                              **payload.model_dump(exclude={"curator_ids"})))


@router.get("/projects", response_model=list[s.ProjectRead], tags=["Projects"])
def projects(
    db: Db,
    account: CurrentAccount,
    curator_id: s.PositiveId | None = None,
    mine_only: bool = False,
    status: s.ProjectStatus | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    offset: Offset = 0,
    limit: Limit = 50,
):
    filters = []
    if status is not None:
        filters.append(m.Project.status == status)
    if q:
        filters.append(m.Project.title.icontains(q, autoescape=True)
                       | m.Project.description.icontains(q, autoescape=True))
    if curator_id is not None:
        filters.append(m.Project.curators.any(m.Account.id == curator_id))
    if mine_only:
        filters.append(m.Project.curators.any(m.Account.id == account.id))
    return list_records(db, m.Project, offset, limit, *filters)


@router.get("/projects/{project_id}", response_model=s.ProjectRead, tags=["Projects"])
def project(project_id: int, db: Db):
    return get_or_404(db, m.Project, project_id)


@router.patch("/projects/{project_id}", response_model=s.ProjectRead, tags=["Projects"])
def edit_project(project_id: int, payload: s.ProjectUpdate, db: Db):
    item = get_or_404(db, m.Project, project_id)
    fields = payload.model_dump(exclude_unset=True, exclude={"curator_ids"})
    if "curator_ids" in payload.model_fields_set:
        item.curators = selected_curators(db, payload.curator_ids)
    return update(db, item, s.ProjectUpdate(**fields), s.ProjectFields)


@router.delete("/projects/{project_id}", status_code=204, tags=["Projects"])
def delete_project(project_id: int, db: Db):
    delete_unreferenced(db, get_or_404(db, m.Project, project_id))
    return Response(status_code=204)


@router.post(
    "/project-teams", response_model=s.ProjectTeamRead, status_code=201, tags=["Project teams"]
)
def create_assignment(payload: s.ProjectTeamCreate, db: Db):
    get_or_404(db, m.Project, payload.project_id)
    get_or_404(db, m.Team, payload.team_id)
    return save(db, m.ProjectTeam(**payload.model_dump()))


@router.get("/project-teams", response_model=list[s.ProjectTeamRead], tags=["Project teams"])
def assignments(
    db: Db,
    project_id: s.PositiveId | None = None,
    team_id: s.PositiveId | None = None,
    curator_id: s.PositiveId | None = None,
    period_name: Annotated[str | None, Query(max_length=100)] = None,
    status: s.AssignmentStatus | None = None,
    offset: Offset = 0,
    limit: Limit = 50,
):
    filters = []
    for field, value in (
        ("project_id", project_id),
        ("team_id", team_id),
        ("period_name", period_name),
        ("status", status),
    ):
        if value is not None:
            filters.append(getattr(m.ProjectTeam, field) == value)
    if curator_id is not None:
        filters.append(
            m.ProjectTeam.id.in_(
                select(m.ProjectTeamCurator.project_team_id).where(
                    m.ProjectTeamCurator.account_id == curator_id
                )
            )
        )
    return list_records(db, m.ProjectTeam, offset, limit, *filters)


@router.get(
    "/project-teams/{assignment_id}", response_model=s.ProjectTeamRead, tags=["Project teams"]
)
def assignment(assignment_id: int, db: Db):
    return get_or_404(db, m.ProjectTeam, assignment_id)


@router.patch(
    "/project-teams/{assignment_id}", response_model=s.ProjectTeamRead, tags=["Project teams"]
)
def edit_assignment(assignment_id: int, payload: s.ProjectTeamUpdate, db: Db):
    return update(db, get_or_404(db, m.ProjectTeam, assignment_id), payload, s.ProjectTeamCreate)


@router.delete("/project-teams/{assignment_id}", status_code=204, tags=["Project teams"])
def delete_assignment(assignment_id: int, db: Db):
    delete_unreferenced(db, get_or_404(db, m.ProjectTeam, assignment_id))
    return Response(status_code=204)


@router.post(
    "/project-teams/{assignment_id}/curators",
    response_model=s.CuratorRead,
    status_code=201,
    tags=["Project team curators"],
)
def add_curator(assignment_id: int, payload: s.CuratorCreate, db: Db):
    get_or_404(db, m.ProjectTeam, assignment_id)
    account = get_or_404(db, m.Account, payload.account_id)
    if account.system_role != "curator" or not account.is_active:
        raise HTTPException(422, "An active curator account is required")
    return save(db, m.ProjectTeamCurator(project_team_id=assignment_id, **payload.model_dump()))


@router.get(
    "/project-teams/{assignment_id}/curators",
    response_model=list[s.CuratorRead],
    tags=["Project team curators"],
)
def curators(
    assignment_id: int, db: Db, active_only: bool = False, offset: Offset = 0, limit: Limit = 50
):
    get_or_404(db, m.ProjectTeam, assignment_id)
    filters = [m.ProjectTeamCurator.project_team_id == assignment_id]
    if active_only:
        filters.append(m.ProjectTeamCurator.left_on.is_(None))
    return list_records(db, m.ProjectTeamCurator, offset, limit, *filters)


@router.patch(
    "/project-teams/{assignment_id}/curators/{curator_id}",
    response_model=s.CuratorRead,
    tags=["Project team curators"],
)
def edit_curator(assignment_id: int, curator_id: int, payload: s.CuratorUpdate, db: Db):
    item = get_or_404(db, m.ProjectTeamCurator, curator_id)
    if item.project_team_id != assignment_id:
        raise HTTPException(404, "Curator assignment not found in this project team")
    return update(db, item, payload, s.CuratorCreate)
