from datetime import timedelta
from typing import Annotated, get_args

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy import update as sql_update

from app import models as m
from app import schemas as s
from app.security import CurrentAccount, Db, current_account
from app.services import (
    apply_values,
    commit,
    delete_unreferenced,
    flush,
    get_or_404,
    list_records,
    local_date,
    merged_values,
    my_assignment,
    overlap,
    save,
    today,
    update,
)
from app.work import check_recorded_curators, check_recorded_students, locked_assignment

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
                "message": "Студент с таким ФИО, вузом и группой уже есть. Проверьте совпадение.",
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
    item = get_or_404(db, m.Student, student_id, lock=True)
    fields = payload.model_dump(exclude_unset=True)
    name_fields = {"first_name", "last_name", "middle_name"}
    if name_fields & fields.keys():
        if "full_name" in fields:
            raise HTTPException(422, "Выберите один способ изменения ФИО.")
        parts = {k: fields.get(k, getattr(item, k)) for k in name_fields}
        if not parts["first_name"] or not parts["last_name"]:
            raise HTTPException(422, "Укажите и имя, и фамилию студента.")
        fields["full_name"] = " ".join(parts[k] for k in ("last_name", "first_name", "middle_name") if parts[k])
    elif "full_name" in fields:
        fields.update(dict.fromkeys(name_fields))
    values = merged_values(item, fields, s.StudentCreate)
    get_or_404(db, m.University, values.university_id)
    check_student_duplicate(db, values, allow_duplicate, exclude_id=student_id)
    apply_values(item, values)
    return save(db, item)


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
    flush(db)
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


@router.get("/lookups/team-roles", response_model=list[s.TeamRole], tags=["Lookups"])
def team_roles():
    return list(get_args(s.TeamRole))


@router.patch("/teams/{team_id}", response_model=s.TeamRead, tags=["Teams"])
def edit_team(team_id: int, payload: s.TeamFormUpdate, db: Db):
    item = get_or_404(db, m.Team, team_id, lock=True)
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
        validated = merged_values(member, patch.model_dump(exclude={"id"}, exclude_unset=True), s.MemberFields)
        changes.append((member, validated))
    for member in payload.new_members:
        get_or_404(db, m.Student, member.student_id)
    apply_values(item, values)
    for member, validated in changes:
        apply_values(member, validated)
    # Flush closed memberships before adding a returning student.
    flush(db)
    for member in payload.new_members:
        db.add(m.TeamMember(team_id=team_id, **member.model_dump()))
    if changes:
        check_recorded_students(db, team_id)
    commit(db)
    db.refresh(item)
    return item


@router.delete("/teams/{team_id}", status_code=204, tags=["Teams"])
def delete_team(team_id: int, db: Db):
    delete_unreferenced(db, get_or_404(db, m.Team, team_id))
    return Response(status_code=204)


@router.post(
    "/teams/{team_id}/members", response_model=s.MemberRead, status_code=201, tags=["Team members"]
)
def add_member(team_id: int, payload: s.MemberCreate, db: Db):
    get_or_404(db, m.Team, team_id, lock=True)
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
    get_or_404(db, m.Team, team_id, lock=True)
    item = get_or_404(db, m.TeamMember, member_id)
    if item.team_id != team_id:
        raise HTTPException(404, "Membership not found in this team")
    apply_values(item, merged_values(item, payload, s.MemberFields))
    check_recorded_students(db, team_id)
    return save(db, item)


@router.delete("/teams/{team_id}/members/{member_id}", status_code=204, tags=["Team members"])
def cancel_future_membership(team_id: int, member_id: int, db: Db):
    get_or_404(db, m.Team, team_id, lock=True)
    item = get_or_404(db, m.TeamMember, member_id)
    if item.team_id != team_id:
        raise HTTPException(404, "Студент не входит в эту команду.")
    if item.joined_on <= today(db):
        raise HTTPException(409, "Участие уже началось. Укажите дату выхода из команды.")
    db.delete(item)
    check_recorded_students(db, team_id)
    commit(db)
    return Response(status_code=204)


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
    item = get_or_404(db, m.Project, project_id, lock=True)
    fields = payload.model_dump(exclude_unset=True, exclude={"curator_ids"})
    if "curator_ids" in payload.model_fields_set:
        change_project_curators(db, item, selected_curators(db, payload.curator_ids))
    return update(db, item, s.ProjectUpdate(**fields), s.ProjectFields)


def change_project_curators(db, project, accounts):
    """Keep earlier calendars intact when the project's current curators change."""
    day = today(db)
    old = {row.account_id: row.joined_on for row in db.scalars(select(m.ProjectCurator).where(
        m.ProjectCurator.project_id == project.id,
    ))}
    new = {account.id for account in accounts}
    if old.keys() == new:
        return
    has_history = old or db.scalar(select(m.FormerProjectCurator.account_id).where(
        m.FormerProjectCurator.project_id == project.id,
    ).limit(1)) or db.scalar(select(m.Meeting.id).join(m.ProjectTeam).where(
        m.ProjectTeam.project_id == project.id, local_date(m.Meeting.starts_at) < day,
    ).limit(1))
    for aid in old.keys() - new:
        if old[aid] is None or old[aid] < day:
            db.add(m.FormerProjectCurator(
                project_id=project.id, account_id=aid, joined_on=old[aid],
                left_on=day - timedelta(days=1),
            ))
    project.curators = accounts
    flush(db)
    if has_history and new - old.keys():
        db.execute(sql_update(m.ProjectCurator).where(
            m.ProjectCurator.project_id == project.id,
            m.ProjectCurator.account_id.in_(new - old.keys()),
        ).values(joined_on=day))
    check_recorded_curators(db, m.ProjectTeam.project_id == project.id)


@router.delete("/projects/{project_id}", status_code=204, tags=["Projects"])
def delete_project(project_id: int, db: Db):
    delete_unreferenced(db, get_or_404(db, m.Project, project_id))
    return Response(status_code=204)


@router.post(
    "/project-teams", response_model=s.ProjectTeamRead, status_code=201, tags=["Project teams"]
)
def create_assignment(payload: s.ProjectTeamForm, db: Db):
    get_or_404(db, m.Project, payload.project_id)
    get_or_404(db, m.Team, payload.team_id, lock=True)
    item = m.ProjectTeam(**payload.model_dump(exclude={"artifacts"}))
    db.add(item)
    flush(db)
    for link in payload.artifacts:
        db.add(m.Artifact(project_team_id=item.id, **link.model_dump()))
    commit(db)
    return item


@router.get("/project-teams", response_model=list[s.ProjectTeamListItem], tags=["Project teams"])
def assignments(
    db: Db,
    account: CurrentAccount,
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
    members_count = select(func.count(func.distinct(m.TeamMember.student_id))).where(
        overlap()
    ).scalar_subquery()
    rows = db.execute(
        select(m.ProjectTeam, members_count, my_assignment(account.id, today(db)))
        .where(*filters).order_by(m.ProjectTeam.id).offset(offset).limit(limit)
    )
    return [
        {**s.ProjectTeamRead.model_validate(item).model_dump(), "members_count": count, "mine": mine}
        for item, count, mine in rows
    ]


@router.get(
    "/project-teams/{assignment_id}", response_model=s.ProjectTeamRead, tags=["Project teams"]
)
def assignment(assignment_id: int, db: Db):
    return get_or_404(db, m.ProjectTeam, assignment_id)


@router.patch(
    "/project-teams/{assignment_id}", response_model=s.ProjectTeamRead, tags=["Project teams"]
)
def edit_assignment(assignment_id: int, payload: s.ProjectTeamUpdate, db: Db):
    item = locked_assignment(db, assignment_id)
    apply_values(item, merged_values(item, payload, s.ProjectTeamCreate))
    if "starts_on" in payload.model_fields_set or "ends_on" in payload.model_fields_set:
        check_recorded_students(db, item.team_id)
    return save(db, item)


@router.delete("/project-teams/{assignment_id}", status_code=204, tags=["Project teams"])
def delete_assignment(assignment_id: int, db: Db):
    delete_unreferenced(db, locked_assignment(db, assignment_id))
    return Response(status_code=204)


@router.post(
    "/project-teams/{assignment_id}/curators",
    response_model=s.CuratorRead,
    status_code=201,
    tags=["Project team curators"],
)
def add_curator(assignment_id: int, payload: s.CuratorCreate, db: Db):
    locked_assignment(db, assignment_id)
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
    locked_assignment(db, assignment_id)
    item = get_or_404(db, m.ProjectTeamCurator, curator_id)
    if item.project_team_id != assignment_id:
        raise HTTPException(404, "Curator assignment not found in this project team")
    apply_values(item, merged_values(item, payload, s.CuratorCreate))
    check_recorded_curators(db, m.ProjectTeam.id == assignment_id)
    return save(db, item)
