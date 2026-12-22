"""Read models for search, the calendar, statistics and student history."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy import and_, func, or_, select

from app import models as m
from app import schemas as s
from app.meetings import calendar_views, next_for_team, upcoming
from app.resources import Limit, Offset
from app.security import CurrentAccount, Db, current_account
from app.services import get_or_404, on_date, overlap, today

router = APIRouter(dependencies=[Depends(current_account)])
QueryText = Annotated[str, Query(min_length=1, max_length=200)]
FilterId = Annotated[int, Query(gt=0, le=9223372036854775807)]


@router.get("/pages/home", response_model=s.HomeRead, tags=["Home"])
def home(db: Db, account: CurrentAccount):
    projects = page(db, select(m.Project).where(m.Project.curators.any(m.Account.id == account.id))
                    .order_by(m.Project.id.desc()), 0, 5)
    meetings = db.execute(select(m.Meeting, m.Team.name).join(m.Team)
                          .where(upcoming())
                          .order_by(m.Meeting.starts_at, m.Meeting.id).limit(5)).all()
    return {"statistics": statistics(db), "my_projects": projects,
            "upcoming_meetings": calendar_views(db, meetings, account.id)}


def assignment_summary(assignment, title):
    return {**s.ProjectTeamRead.model_validate(assignment).model_dump(), "project_title": title}


def active_assignments(day):
    return and_(m.ProjectTeam.status == "active",
                on_date(m.ProjectTeam.starts_on, m.ProjectTeam.ends_on, day))


def current_projects(db, team_ids, day):
    """Keep the most recent assignment per project for legacy overlapping periods."""
    result = {}
    if team_ids:
        rows = db.execute(select(m.ProjectTeam, m.Project.title).join(m.Project).where(
            m.ProjectTeam.team_id.in_(team_ids), active_assignments(day),
        ).order_by(m.ProjectTeam.starts_on.desc(), m.ProjectTeam.id.desc()))
        seen = set()
        for assignment, title in rows:
            key = assignment.team_id, assignment.project_id
            if key not in seen:
                seen.add(key)
                result.setdefault(assignment.team_id, []).append(assignment_summary(assignment, title))
    return result


def membership_ids(*filters):
    """One membership per student and team, keeping history endpoints unfiltered."""
    return (select(m.TeamMember.id).where(*filters)
            .distinct(m.TeamMember.team_id, m.TeamMember.student_id)
            .order_by(m.TeamMember.team_id, m.TeamMember.student_id,
                      m.TeamMember.joined_on.desc(), m.TeamMember.id.desc()))


@router.get("/students/{student_id}/overview", response_model=s.StudentOverviewRead, tags=["Students"])
def student_overview(
    student_id: int, db: Db, as_of: date | None = None, offset: Offset = 0, limit: Limit = 50,
):
    student = get_or_404(db, m.Student, student_id)
    day = as_of or today(db)
    ids = membership_ids(
        m.TeamMember.student_id == student_id,
        on_date(m.TeamMember.joined_on, m.TeamMember.left_on, day),
    )
    query = select(m.TeamMember, m.Team.name).join(m.Team).where(m.TeamMember.id.in_(ids))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(query.order_by(m.TeamMember.id).offset(offset).limit(limit)).all()
    team_ids = [member.team_id for member, _ in rows]
    projects = current_projects(db, team_ids, day)
    return {
        "student": student, "university": get_or_404(db, m.University, student.university_id),
        "as_of": day, "memberships": {"total": total, "items": [
            {**s.MemberRead.model_validate(member).model_dump(), "team_name": name,
             "projects": projects.get(member.team_id, [])}
            for member, name in rows
        ]},
    }


@router.get("/teams/{team_id}/overview", response_model=s.TeamOverviewRead, tags=["Teams"])
def team_overview(
    team_id: int, db: Db, account: CurrentAccount, as_of: date | None = None,
    project_team_id: FilterId | None = None,
    members_offset: Offset = 0, projects_offset: Offset = 0, limit: Limit = 50,
):
    team = get_or_404(db, m.Team, team_id)
    day = as_of or today(db)
    member_filter = on_date(m.TeamMember.joined_on, m.TeamMember.left_on, day)
    if project_team_id is not None:
        selected = get_or_404(db, m.ProjectTeam, project_team_id)
        if selected.team_id != team_id:
            raise HTTPException(404, "Project assignment not found in this team")
        member_filter = and_(
            or_(m.TeamMember.left_on.is_(None), m.TeamMember.left_on >= selected.starts_on),
            m.TeamMember.joined_on <= selected.ends_on if selected.ends_on else True,
        )
    # Returning students count once in a period, even across several memberships.
    member_ids = membership_ids(m.TeamMember.team_id == team_id, member_filter)
    roster = (select(m.TeamMember, m.Student, m.University).select_from(m.TeamMember)
              .join(m.Student, m.Student.id == m.TeamMember.student_id)
              .join(m.University, m.University.id == m.Student.university_id)
              .where(m.TeamMember.id.in_(member_ids)))
    members_total = db.scalar(select(func.count()).select_from(roster.subquery()))
    universities = db.scalars(select(m.University).where(m.University.id.in_(
        roster.with_only_columns(m.University.id)
    )).order_by(m.University.id)).all()
    if team.university_id is not None and all(u.id != team.university_id for u in universities):
        universities.append(get_or_404(db, m.University, team.university_id))
        universities.sort(key=lambda u: u.id)
    rows = db.execute(roster.order_by(m.TeamMember.id).offset(members_offset).limit(limit)).all()
    student_ids = [student.id for _, student, _ in rows]
    # Fetch other practicums for this page in one query, not one per student.
    other = {}
    if student_ids:
        history = db.execute(
            select(m.TeamMember, m.Team.name, m.ProjectTeam, m.Project.title)
            .join(m.Team, m.Team.id == m.TeamMember.team_id)
            .join(m.ProjectTeam, overlap())
            .join(m.Project, m.Project.id == m.ProjectTeam.project_id)
            .where(m.TeamMember.student_id.in_(student_ids), m.TeamMember.team_id != team_id,
                   m.TeamMember.joined_on <= day, m.ProjectTeam.starts_on <= day)
            .order_by(m.ProjectTeam.starts_on.desc(), m.ProjectTeam.id.desc(), m.TeamMember.id)
        )
        for member, team_name, assignment, title in history:
            ends = [d for d in (member.left_on, assignment.ends_on) if d is not None]
            other.setdefault(member.student_id, []).append({
                "team_id": member.team_id, "team_name": team_name, "project_team_id": assignment.id,
                "project_title": title, "period_name": assignment.period_name,
                "starts_on": max(member.joined_on, assignment.starts_on),
                "ends_on": min(ends) if ends else None,
            })
    projects_query = select(m.ProjectTeam, m.Project.title).join(m.Project).where(
        m.ProjectTeam.team_id == team_id
    )
    projects_total = db.scalar(select(func.count()).select_from(projects_query.subquery()))
    project_rows = db.execute(projects_query.order_by(
        m.ProjectTeam.starts_on.desc(), m.ProjectTeam.id.desc()
    ).offset(projects_offset).limit(limit))
    return {
        "team": team, "as_of": day, "universities": universities,
        "projects": {"total": projects_total, "items": [
            assignment_summary(assignment, title) for assignment, title in project_rows
        ]},
        "members": {"total": members_total, "items": [
            {**s.MemberRead.model_validate(member).model_dump(), "student": student,
             "university": university,
             "is_current": member.joined_on <= day and (member.left_on is None or day <= member.left_on),
             "other_practicums": other.get(student.id, [])}
            for member, student, university in rows
        ]},
        "next_meeting": next_for_team(db, team_id, account.id, project_team_id),
    }


def page(db, query, offset, limit):
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    return {"total": total, "items": db.scalars(query.offset(offset).limit(limit)).all()}


@router.get("/search", response_model=s.SearchRead, tags=["Search"])
def search(db: Db, q: QueryText, offset: Offset = 0, limit: Limit = 50):
    term = q.strip()
    if not term:
        raise HTTPException(422, "Search query must not be blank")
    return {
        "projects": page(db, select(m.Project).where(
            m.Project.title.icontains(term, autoescape=True)
            | m.Project.description.icontains(term, autoescape=True)
        ).order_by(m.Project.id), offset, limit),
        "teams": page(db, select(m.Team).where(
            m.Team.name.icontains(term, autoescape=True)
        ).order_by(m.Team.id), offset, limit),
        "students": page(db, select(m.Student).where(
            m.Student.full_name.icontains(term, autoescape=True)
            | m.Student.study_group.icontains(term, autoescape=True)
        ).order_by(m.Student.id), offset, limit),
    }


@router.get("/meetings", response_model=s.MeetingPage, tags=["Meetings"])
def calendar(
    db: Db,
    account: CurrentAccount,
    team_id: FilterId | None = None,
    project_team_id: FilterId | None = None,
    starts_from: AwareDatetime | None = None,
    starts_before: AwareDatetime | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    offset: Offset = 0,
    limit: Limit = 50,
):
    if starts_from is not None and starts_before is not None and starts_before <= starts_from:
        raise HTTPException(422, "starts_before must be after starts_from")
    query = select(m.Meeting, m.Team.name.label("team_name")).join(m.Team)
    if team_id is not None:
        get_or_404(db, m.Team, team_id)
        query = query.where(m.Meeting.team_id == team_id)
    if project_team_id is not None:
        get_or_404(db, m.ProjectTeam, project_team_id)
        query = query.where(m.Meeting.project_team_id == project_team_id)
    if starts_from is not None:
        query = query.where(m.Meeting.starts_at >= starts_from)
    if starts_before is not None:
        query = query.where(m.Meeting.starts_at < starts_before)
    if q:
        query = query.where(m.Meeting.title.icontains(q, autoescape=True))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(query.order_by(m.Meeting.starts_at, m.Meeting.id).offset(offset).limit(limit)).all()
    return {"total": total, "items": calendar_views(db, rows, account.id)}


@router.get("/students/{student_id}/history", response_model=s.StudentHistoryPage, tags=["Students"])
def student_history(
    student_id: int, db: Db, as_of: date | None = None, offset: Offset = 0, limit: Limit = 50,
):
    get_or_404(db, m.Student, student_id)
    # Explicit dates make historical/current badges reproducible for the client.
    day = as_of or today(db)
    query = (select(m.TeamMember, m.Team.name, m.ProjectTeam, m.Project.title)
             .join(m.Team, m.Team.id == m.TeamMember.team_id)
             .outerjoin(m.ProjectTeam, overlap())
             .outerjoin(m.Project, m.Project.id == m.ProjectTeam.project_id)
             .where(m.TeamMember.student_id == student_id))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(query.order_by(
        m.TeamMember.joined_on.desc(), m.TeamMember.id.desc(),
        m.ProjectTeam.starts_on.desc(), m.ProjectTeam.id.desc(),
    ).offset(offset).limit(limit))
    items = []
    for member, team_name, assignment, project_title in rows:
        starts_on = max(member.joined_on, assignment.starts_on) if assignment else member.joined_on
        ends = [d for d in (member.left_on, assignment.ends_on if assignment else None) if d is not None]
        ends_on = min(ends) if ends else None
        items.append({
            "membership_id": member.id, "team_id": member.team_id, "team_name": team_name,
            "role": member.role, "project_team_id": assignment.id if assignment else None,
            "project_id": assignment.project_id if assignment else None,
            "project_title": project_title, "period_name": assignment.period_name if assignment else None,
            "starts_on": starts_on, "ends_on": ends_on,
            "is_current": starts_on <= day and (ends_on is None or day <= ends_on)
            and (assignment is None or assignment.status == "active"),
        })
    return {"total": total, "items": items}


@router.get("/statistics", response_model=s.StatisticsRead, tags=["Statistics"])
def statistics(db: Db):
    def count(model):
        return db.scalar(select(func.count()).select_from(model))

    projects = {status: 0 for status in ("active", "completed", "continuing")}
    projects.update(dict(db.execute(select(m.Project.status, func.count()).group_by(m.Project.status)).all()))
    assignments = {status: 0 for status in ("active", "completed", "paused")}
    assignments.update(dict(db.execute(
        select(m.ProjectTeam.status, func.count()).group_by(m.ProjectTeam.status)
    ).all()))
    universities = db.execute(
        select(m.University.id, m.University.name, func.count(m.Student.id))
        .outerjoin(m.Student).group_by(m.University.id, m.University.name).order_by(m.University.id)
    )
    return {
        "projects_total": sum(projects.values()), "projects_by_status": projects,
        "project_teams_total": sum(assignments.values()), "project_teams_by_status": assignments,
        "teams_total": count(m.Team), "students_total": count(m.Student),
        "universities_total": count(m.University),
        "meetings_upcoming": db.scalar(select(func.count()).select_from(m.Meeting).where(upcoming())),
        "students_by_university": [
            {"university_id": uid, "university_name": name, "students_total": total}
            for uid, name, total in universities
        ],
    }
