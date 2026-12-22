"""Assignment work is shared. Each grade is a single independently writable cell."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app import models as m
from app import schemas as s
from app.security import CurrentAccount, Db, current_account
from app.services import (
    assignment_curators,
    commit,
    curator_on_date,
    flush,
    get_or_404,
    local_date,
    on_date,
    overlap,
    save,
)

router = APIRouter(dependencies=[Depends(current_account)], tags=["Project teams"])


def locked_assignment(db, assignment_id):
    # Lock order across assignment, membership and meeting writes is team, then assignment.
    team_id = get_or_404(db, m.ProjectTeam, assignment_id).team_id
    get_or_404(db, m.Team, team_id, lock=True)
    return get_or_404(db, m.ProjectTeam, assignment_id, lock=True)


def check_recorded_students(db, team_id):
    """Changing participation dates must not hide a grade, attendance mark or task owner."""
    flush(db)
    in_period = select(m.TeamMember.id).where(
        overlap(), m.TeamMember.student_id == m.Grade.student_id,
    ).exists()
    if db.scalar(select(m.Grade.student_id).join(m.ProjectTeam).where(
        m.ProjectTeam.team_id == team_id, ~in_period,
    ).limit(1)):
        raise HTTPException(409, "Нельзя исключить студента из периода, за который выставлена оценка.")
    for record in (m.MeetingAttendance, m.MeetingTask):
        at_meeting = select(m.TeamMember.id).where(
            m.TeamMember.team_id == m.Meeting.team_id,
            m.TeamMember.student_id == record.student_id,
            on_date(m.TeamMember.joined_on, m.TeamMember.left_on, local_date(m.Meeting.starts_at)),
        ).exists()
        if db.scalar(select(record.id).join(m.Meeting).where(
            m.Meeting.team_id == team_id, record.student_id.is_not(None), ~at_meeting,
        ).limit(1)):
            raise HTTPException(409, "Студент указан в протоколе встречи за этот период.")


def check_recorded_curators(db, assignment_filter):
    flush(db)
    c = assignment_curators()
    for record in (m.MeetingAttendance, m.MeetingTask):
        at_meeting = select(c.c.account_id).where(
            c.c.project_team_id == m.Meeting.project_team_id,
            c.c.account_id == record.account_id,
            curator_on_date(c, local_date(m.Meeting.starts_at)),
        ).exists()
        if db.scalar(select(record.id).join(m.Meeting).join(m.ProjectTeam).where(
            assignment_filter, record.account_id.is_not(None), ~at_meeting,
        ).limit(1)):
            raise HTTPException(409, "Куратор указан в протоколе встречи за этот период.")


@router.get("/project-teams/{assignment_id}/work", response_model=s.WorkRead)
def work(assignment_id: int, db: Db):
    get_or_404(db, m.ProjectTeam, assignment_id)
    return {
        "artifacts": db.scalars(select(m.Artifact).where(
            m.Artifact.project_team_id == assignment_id,
        ).order_by(m.Artifact.id)).all(),
        "grades": db.scalars(select(m.Grade).where(
            m.Grade.project_team_id == assignment_id,
        ).order_by(m.Grade.student_id, m.Grade.checkpoint)).all(),
    }


@router.post("/project-teams/{assignment_id}/artifacts", response_model=s.ArtifactRead, status_code=201)
def create_artifact(assignment_id: int, payload: s.ArtifactCreate, db: Db):
    get_or_404(db, m.ProjectTeam, assignment_id)
    return save(db, m.Artifact(project_team_id=assignment_id, **payload.model_dump()))


@router.put("/project-teams/{assignment_id}/grades/{student_id}/{checkpoint}", response_model=s.GradeRead)
def set_grade(
    assignment_id: int, student_id: int, checkpoint: Annotated[int, Path(ge=1, le=3)],
    payload: s.GradeWrite, db: Db, account: CurrentAccount,
):
    locked_assignment(db, assignment_id)
    get_or_404(db, m.Student, student_id)
    if not db.scalar(select(m.TeamMember.id).join(m.ProjectTeam, overlap()).where(
        m.ProjectTeam.id == assignment_id, m.TeamMember.student_id == student_id,
    ).limit(1)):
        raise HTTPException(422, "Студент не участвовал в команде в этот период.")
    values = {**payload.model_dump(), "account_id": account.id}
    statement = insert(m.Grade).values(
        project_team_id=assignment_id, student_id=student_id, checkpoint=checkpoint, **values,
    ).on_conflict_do_update(
        index_elements=[m.Grade.project_team_id, m.Grade.student_id, m.Grade.checkpoint],
        set_=values,
    ).returning(m.Grade)
    grade = db.scalar(statement)
    commit(db)
    return grade
