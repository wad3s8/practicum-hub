"""Joined read models for the team/student tables and project details."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, or_, select

from app import models as m
from app import schemas as s
from app.pages import FilterId, assignment_summary, on_date, page
from app.resources import Limit, Offset
from app.security import CurrentAccount, Db, current_account
from app.services import get_or_404

router = APIRouter(dependencies=[Depends(current_account)])
Search = Annotated[str | None, Query(max_length=200)]
Period = Annotated[str | None, Query(min_length=1, max_length=100)]


def overlap():
    return and_(
        m.TeamMember.team_id == m.ProjectTeam.team_id,
        or_(m.TeamMember.left_on.is_(None), m.ProjectTeam.starts_on <= m.TeamMember.left_on),
        or_(m.ProjectTeam.ends_on.is_(None), m.TeamMember.joined_on <= m.ProjectTeam.ends_on),
    )


def active_assignments(day):
    return and_(m.ProjectTeam.status == "active",
                on_date(m.ProjectTeam.starts_on, m.ProjectTeam.ends_on, day))


def current_projects(db, team_ids, day):
    result = {}
    if team_ids:
        rows = db.execute(select(m.ProjectTeam, m.Project.title).join(m.Project).where(
            m.ProjectTeam.team_id.in_(team_ids), active_assignments(day),
        ).order_by(m.ProjectTeam.starts_on.desc(), m.ProjectTeam.id.desc()))
        for assignment, title in rows:
            result.setdefault(assignment.team_id, []).append(assignment_summary(assignment, title))
    return result


@router.get("/pages/teams", response_model=s.TeamListRead, tags=["Teams"])
def team_list(
    db: Db, account: CurrentAccount, as_of: date | None = None,
    q: Search = None, university_id: FilterId | None = None,
    status: Literal["active", "inactive"] | None = None, mine_only: bool = False,
    offset: Offset = 0, limit: Limit = 50,
):
    day = as_of if as_of is not None else db.scalar(select(func.current_date()))
    query = select(m.Team)
    if q:
        query = query.where(m.Team.name.icontains(q.strip(), autoescape=True))
    if university_id is not None:
        query = query.where(or_(m.Team.university_id == university_id, m.Team.id.in_(select(m.TeamMember.team_id).join(m.Student).where(
            m.Student.university_id == university_id,
            on_date(m.TeamMember.joined_on, m.TeamMember.left_on, day),
        ))))
    active = select(m.ProjectTeam.team_id).where(active_assignments(day))
    if status is not None:
        query = query.where(m.Team.id.in_(active) if status == "active" else m.Team.id.not_in(active))
    if mine_only:
        # Either a project curator or an active curator of this assignment.
        owned = select(m.ProjectTeam.team_id).where(active_assignments(day), or_(
            m.ProjectTeam.project_id.in_(select(m.ProjectCurator.project_id).where(
                m.ProjectCurator.account_id == account.id,
            )),
            m.ProjectTeam.id.in_(select(m.ProjectTeamCurator.project_team_id).where(
                m.ProjectTeamCurator.account_id == account.id,
                on_date(m.ProjectTeamCurator.joined_on, m.ProjectTeamCurator.left_on, day),
            )),
        ))
        query = query.where(m.Team.id.in_(owned))
    result = page(db, query.order_by(m.Team.name, m.Team.id), offset, limit)
    ids = [team.id for team in result["items"]]
    projects = current_projects(db, ids, day)
    members, universities = {}, {}
    if ids:
        primary = {u.id: u for u in db.scalars(select(m.University).where(m.University.id.in_(
            {team.university_id for team in result["items"] if team.university_id is not None},
        )))}
        for team in result["items"]:
            if team.university_id is not None:
                universities[team.id] = {team.university_id: primary[team.university_id]}
        rows = db.execute(select(m.TeamMember.team_id, m.Student.id, m.University)
                          .select_from(m.TeamMember).join(m.Student).join(m.University).where(
                              m.TeamMember.team_id.in_(ids),
                              on_date(m.TeamMember.joined_on, m.TeamMember.left_on, day),
                          ).order_by(m.University.id))
        for team_id, student_id, university in rows:
            members.setdefault(team_id, set()).add(student_id)
            universities.setdefault(team_id, {})[university.id] = university
    return {"as_of": day, "total": result["total"], "items": [
        {"id": team.id, "name": team.name, "university_id": team.university_id, "members_count": len(members.get(team.id, set())),
         "universities": sorted(universities.get(team.id, {}).values(), key=lambda u: u.id),
         "active_projects": projects.get(team.id, []), "status": "active" if team.id in projects else "inactive"}
        for team in result["items"]
    ]}


@router.get("/pages/projects", response_model=s.ProjectListRead, tags=["Projects"])
def project_list(
    db: Db, account: CurrentAccount, as_of: date | None = None,
    q: Search = None, curator_id: FilterId | None = None,
    status: s.ProjectStatus | None = None, mine_only: bool = False,
    offset: Offset = 0, limit: Limit = 50,
):
    day = as_of if as_of is not None else db.scalar(select(func.current_date()))
    query = select(m.Project)
    if q:
        query = query.where(m.Project.title.icontains(q, autoescape=True) | m.Project.description.icontains(q, autoescape=True))
    if curator_id is not None:
        query = query.where(m.Project.curators.any(m.Account.id == curator_id))
    if mine_only:
        query = query.where(m.Project.curators.any(m.Account.id == account.id))
    if status is not None:
        query = query.where(m.Project.status == status)
    result = page(db, query.order_by(m.Project.title, m.Project.id), offset, limit)
    ids = [project.id for project in result["items"]]
    counts, teams = {}, {}
    if ids:
        counts = dict(db.execute(select(m.ProjectTeam.project_id, func.count(func.distinct(m.ProjectTeam.team_id)))
                                 .where(m.ProjectTeam.project_id.in_(ids)).group_by(m.ProjectTeam.project_id)).all())
        rows = db.execute(select(m.ProjectTeam.project_id, m.Team).join(m.Team).where(
            m.ProjectTeam.project_id.in_(ids), active_assignments(day),
        ).order_by(m.Team.name, m.Team.id))
        for pid, team in rows:
            teams.setdefault(pid, {})[team.id] = team
    return {"as_of": day, "total": result["total"], "items": [
        {**s.ProjectRead.model_validate(project).model_dump(), "curators": project.curators,
         "current_teams": list(teams.get(project.id, {}).values()), "teams_total": counts.get(project.id, 0)}
        for project in result["items"]
    ]}


@router.get("/lookups/periods", response_model=s.Page[str], tags=["Lookups"])
def period_options(db: Db, q: Search = None, team_id: FilterId | None = None,
                   project_id: FilterId | None = None, offset: Offset = 0, limit: Limit = 50):
    query = select(m.ProjectTeam.period_name)
    if team_id is not None:
        query = query.where(m.ProjectTeam.team_id == team_id)
    if project_id is not None:
        query = query.where(m.ProjectTeam.project_id == project_id)
    if q:
        query = query.where(m.ProjectTeam.period_name.icontains(q, autoescape=True))
    query = query.group_by(m.ProjectTeam.period_name).order_by(func.max(m.ProjectTeam.starts_on).desc(), m.ProjectTeam.period_name)
    return page(db, query, offset, limit)


@router.get("/students/duplicates/search", response_model=s.Page[s.DuplicateStudent], tags=["Students"])
def duplicate_students(db: Db, full_name: Annotated[str, Query(min_length=1, max_length=200)],
                       exclude_id: FilterId | None = None, offset: Offset = 0, limit: Limit = 50):
    query = select(m.Student).where(func.lower(m.Student.full_name) == full_name.strip().lower())
    if exclude_id is not None:
        query = query.where(m.Student.id != exclude_id)
    result = page(db, query.order_by(m.Student.id), offset, limit)
    universities = {u.id: u for u in db.scalars(select(m.University).where(
        m.University.id.in_({student.university_id for student in result["items"]}),
    ))}
    return {"total": result["total"], "items": [
        {**s.StudentRead.model_validate(student).model_dump(), "university": universities[student.university_id]}
        for student in result["items"]
    ]}


@router.get("/pages/students", response_model=s.StudentListRead, tags=["Students"])
def student_list(
    db: Db, as_of: date | None = None, q: Search = None,
    university_id: FilterId | None = None, team_id: FilterId | None = None,
    period_name: Period = None, offset: Offset = 0, limit: Limit = 50,
):
    day = as_of if as_of is not None else db.scalar(select(func.current_date()))
    query = select(m.Student)
    if q:
        query = query.where(m.Student.full_name.icontains(q.strip(), autoescape=True)
                            | m.Student.study_group.icontains(q.strip(), autoescape=True))
    if university_id is not None:
        query = query.where(m.Student.university_id == university_id)
    if team_id is not None or period_name is not None:
        participation = select(m.TeamMember.student_id)
        if team_id is not None:
            participation = participation.where(m.TeamMember.team_id == team_id)
        if period_name is not None:
            participation = participation.join(m.ProjectTeam, overlap()).where(
                m.ProjectTeam.period_name == period_name,
            )
        else:
            participation = participation.where(on_date(m.TeamMember.joined_on, m.TeamMember.left_on, day))
        query = query.where(m.Student.id.in_(participation))
    result = page(db, query.order_by(m.Student.full_name, m.Student.id), offset, limit)
    ids = [student.id for student in result["items"]]
    universities, memberships, periods = {}, {}, {}
    if ids:
        universities = {u.id: u for u in db.scalars(select(m.University).where(
            m.University.id.in_({student.university_id for student in result["items"]}),
        ))}
        current = db.execute(select(m.TeamMember, m.Team.name).join(m.Team).where(
            m.TeamMember.student_id.in_(ids), on_date(m.TeamMember.joined_on, m.TeamMember.left_on, day),
        ).order_by(m.TeamMember.id)).all()
        projects = current_projects(db, {member.team_id for member, _ in current}, day)
        for member, name in current:
            memberships.setdefault(member.student_id, []).append({
                **s.MemberRead.model_validate(member).model_dump(), "team_name": name,
                "projects": projects.get(member.team_id, []),
            })
        history = db.execute(select(m.TeamMember, m.ProjectTeam, m.Team.name, m.Project.title)
                             .select_from(m.TeamMember).join(m.ProjectTeam, overlap())
                             .join(m.Team, m.Team.id == m.TeamMember.team_id)
                             .join(m.Project, m.Project.id == m.ProjectTeam.project_id)
                             .where(m.TeamMember.student_id.in_(ids))
                             .order_by(m.ProjectTeam.starts_on.desc(), m.ProjectTeam.id.desc(), m.TeamMember.id))
        for member, assignment, name, title in history:
            ends = [d for d in (member.left_on, assignment.ends_on) if d is not None]
            periods.setdefault(member.student_id, []).append({
                "team_id": member.team_id, "team_name": name, "project_team_id": assignment.id,
                "project_title": title, "period_name": assignment.period_name,
                "starts_on": max(member.joined_on, assignment.starts_on),
                "ends_on": min(ends) if ends else None,
            })
    return {"as_of": day, "total": result["total"], "items": [
        {**s.StudentRead.model_validate(student).model_dump(), "university": universities[student.university_id],
         "current_memberships": memberships.get(student.id, []), "periods": periods.get(student.id, [])}
        for student in result["items"]
    ]}


@router.get("/projects/{project_id}/overview", response_model=s.ProjectOverviewRead, tags=["Projects"])
def project_overview(
    project_id: int, db: Db, period_name: Period = None,
    status: s.AssignmentStatus | None = None, offset: Offset = 0, limit: Limit = 50,
):
    project = get_or_404(db, m.Project, project_id)
    query = select(m.ProjectTeam).where(m.ProjectTeam.project_id == project_id)
    periods = db.scalars(select(m.ProjectTeam.period_name).where(m.ProjectTeam.project_id == project_id)
                        .group_by(m.ProjectTeam.period_name)
                        .order_by(func.max(m.ProjectTeam.starts_on).desc(), m.ProjectTeam.period_name)).all()
    if period_name is not None:
        query = query.where(m.ProjectTeam.period_name == period_name)
    if status is not None:
        query = query.where(m.ProjectTeam.status == status)
    result = page(db, query.order_by(m.ProjectTeam.starts_on.desc(), m.ProjectTeam.id.desc()), offset, limit)
    ids = [assignment.id for assignment in result["items"]]
    universities, teams = {}, {}
    if ids:
        teams = {team.id: team.name for team in db.scalars(select(m.Team).where(m.Team.id.in_(
            {assignment.team_id for assignment in result["items"]},
        )))}
        rows = db.execute(select(m.ProjectTeam.id, m.University).select_from(m.ProjectTeam)
                          .join(m.TeamMember, overlap()).join(m.Student).join(m.University)
                          .where(m.ProjectTeam.id.in_(ids)).order_by(m.University.id))
        for assignment_id, university in rows:
            universities.setdefault(assignment_id, {})[university.id] = university
    return {"project": project, "curators": project.curators, "periods": periods,
            "assignments": {"total": result["total"], "items": [
                {**s.ProjectTeamRead.model_validate(assignment).model_dump(),
                 "team_name": teams[assignment.team_id],
                 "universities": list(universities.get(assignment.id, {}).values())}
                for assignment in result["items"]
            ]}}
