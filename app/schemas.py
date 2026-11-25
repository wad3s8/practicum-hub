from datetime import date
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
LongText = Annotated[str, StringConstraints(max_length=20000)]
Role = Literal["admin", "curator"]
ProjectStatus = Literal["active", "completed", "continuing"]
AssignmentStatus = Literal["active", "completed", "paused"]
PositiveId = Annotated[int, Field(gt=0, le=9223372036854775807)]


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class AccountCreate(Schema):
    full_name: Name
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    system_role: Role = "curator"


class AccountRead(Schema):
    id: int
    full_name: str
    email: str
    system_role: Role
    is_active: bool


class AccountAccessUpdate(Schema):
    system_role: Role | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def reject_null(self):
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class LoginRequest(Schema):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class Token(Schema):
    access_token: str
    token_type: str = "bearer"


class UniversityCreate(Schema):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class UniversityRead(UniversityCreate):
    id: int


class StudentCreate(Schema):
    university_id: PositiveId
    full_name: Name
    study_group: ShortText
    first_name: Name | None = None
    last_name: Name | None = None
    middle_name: Name | None = None

    @model_validator(mode="before")
    @classmethod
    def compose_name(cls, values):
        if isinstance(values, dict) and "full_name" not in values and values.get("first_name") and values.get("last_name"):
            values = dict(values)
            values["full_name"] = " ".join(str(values[k]).strip() for k in ("last_name", "first_name", "middle_name") if values.get(k))
        return values

    @model_validator(mode="after")
    def coherent_name(self):
        if any((self.first_name, self.last_name, self.middle_name)):
            if not self.first_name or not self.last_name:
                raise ValueError("first_name and last_name are required together")
            expected = " ".join(p for p in (self.last_name, self.first_name, self.middle_name) if p)
            if self.full_name != expected:
                raise ValueError("full_name must match the structured name")
        return self


class StudentUpdate(Schema):
    university_id: PositiveId | None = None
    full_name: Name | None = None
    study_group: ShortText | None = None
    first_name: Name | None = None
    last_name: Name | None = None
    middle_name: Name | None = None


class StudentRead(StudentCreate):
    id: int


class TeamCreate(Schema):
    name: Name
    university_id: PositiveId | None = None


class TeamRead(TeamCreate):
    id: int


class MembershipDates(Schema):
    joined_on: date
    left_on: date | None = None

    @model_validator(mode="after")
    def valid_dates(self):
        if self.left_on is not None and self.left_on < self.joined_on:
            raise ValueError("left_on must be on or after joined_on")
        return self


class MemberCreate(MembershipDates):
    student_id: PositiveId
    role: ShortText = "member"


class MemberUpdate(Schema):
    role: ShortText | None = None
    joined_on: date | None = None
    left_on: date | None = None


class MemberRead(MemberCreate):
    id: int
    team_id: int


class ProjectFields(Schema):
    title: Name
    description: LongText = ""
    expected_result: LongText = ""
    status: ProjectStatus = "active"


CuratorIds = Annotated[list[Annotated[int, Field(gt=0, le=9223372036854775807)]], Field(max_length=100)]


class ProjectCreate(ProjectFields):
    curator_ids: CuratorIds = Field(default_factory=list)


class ProjectUpdate(Schema):
    curator_ids: CuratorIds | None = None
    title: Name | None = None
    description: LongText | None = None
    expected_result: LongText | None = None
    status: ProjectStatus | None = None


class ProjectRead(ProjectCreate):
    id: int
    created_by: int


class MeetingCreate(Schema):
    title: Name
    starts_at: AwareDatetime
    description: LongText = ""


class MeetingUpdate(Schema):
    title: Name | None = None
    starts_at: AwareDatetime | None = None
    description: LongText | None = None


class MeetingRead(MeetingCreate):
    ktalk_url: str | None
    id: int
    team_id: int


class ProjectTeamCreate(Schema):
    project_id: PositiveId
    team_id: PositiveId
    period_name: ShortText
    starts_on: date
    ends_on: date | None = None
    status: AssignmentStatus = "active"
    result: LongText = ""

    @model_validator(mode="after")
    def valid_dates(self):
        if self.ends_on is not None and self.ends_on < self.starts_on:
            raise ValueError("ends_on must be on or after starts_on")
        return self


class ProjectTeamUpdate(Schema):
    period_name: ShortText | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    status: AssignmentStatus | None = None
    result: LongText | None = None


class ProjectTeamRead(ProjectTeamCreate):
    id: int


class CuratorCreate(MembershipDates):
    account_id: PositiveId


class CuratorUpdate(Schema):
    joined_on: date | None = None
    left_on: date | None = None


class CuratorRead(CuratorCreate):
    id: int
    project_team_id: int


class Page[T](Schema):
    total: int
    items: list[T]


class SearchRead(Schema):
    projects: Page[ProjectRead]
    teams: Page[TeamRead]
    students: Page[StudentRead]


class CalendarMeetingRead(MeetingRead):
    team_name: str


class MeetingPage(Page[CalendarMeetingRead]):
    pass


class StudentHistoryRead(Schema):
    membership_id: int
    team_id: int
    team_name: str
    role: str
    project_team_id: int | None
    project_id: int | None
    project_title: str | None
    period_name: str | None
    starts_on: date
    ends_on: date | None
    is_current: bool


class StudentHistoryPage(Page[StudentHistoryRead]):
    pass


class UniversityStatisticsRead(Schema):
    university_id: int
    university_name: str
    students_total: int


class StatisticsRead(Schema):
    projects_total: int
    projects_by_status: dict[ProjectStatus, int]
    project_teams_total: int
    project_teams_by_status: dict[AssignmentStatus, int]
    teams_total: int
    students_total: int
    universities_total: int
    meetings_upcoming: int
    students_by_university: list[UniversityStatisticsRead]


class AssignmentSummary(ProjectTeamRead):
    project_title: str


class CurrentMembershipRead(MemberRead):
    team_name: str
    projects: list[AssignmentSummary]


class StudentOverviewRead(Schema):
    student: StudentRead
    university: UniversityRead
    as_of: date
    memberships: Page[CurrentMembershipRead]


class PracticumRead(Schema):
    team_id: int
    team_name: str
    project_team_id: int
    project_title: str
    period_name: str
    starts_on: date
    ends_on: date | None


class RosterMemberRead(MemberRead):
    student: StudentRead
    university: UniversityRead
    is_current: bool
    other_practicums: list[PracticumRead]


class TeamOverviewRead(Schema):
    team: TeamRead
    as_of: date
    universities: list[UniversityRead]
    projects: Page[AssignmentSummary]
    members: Page[RosterMemberRead]
    next_meeting: MeetingRead | None


class TeamListItem(TeamRead):
    universities: list[UniversityRead]
    members_count: int
    active_projects: list[AssignmentSummary]
    status: Literal["active", "inactive"]


class TeamListRead(Page[TeamListItem]):
    as_of: date


class StudentListItem(StudentRead):
    university: UniversityRead
    current_memberships: list[CurrentMembershipRead]
    periods: list[PracticumRead]


class StudentListRead(Page[StudentListItem]):
    as_of: date


class ProjectAssignmentRead(ProjectTeamRead):
    team_name: str
    universities: list[UniversityRead]


class ProjectOverviewRead(Schema):
    project: ProjectRead
    curators: list[AccountRead]
    periods: list[str]
    assignments: Page[ProjectAssignmentRead]


class TeamFormCreate(TeamCreate):
    members: list[MemberCreate] = Field(default_factory=list, max_length=100)


class MemberEdit(MemberUpdate):
    id: PositiveId


class TeamFormUpdate(Schema):
    name: Name | None = None
    university_id: PositiveId | None = None
    new_members: list[MemberCreate] = Field(default_factory=list, max_length=100)
    member_updates: list[MemberEdit] = Field(default_factory=list, max_length=100)


class TeamFormRead(TeamRead):
    members: list[MemberRead]


class ProfileUpdate(Schema):
    full_name: Name | None = None
    email: EmailStr | None = None

    @model_validator(mode="after")
    def reject_null(self):
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Profile fields cannot be null")
        return self


class PasswordChange(Schema):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class ProjectListItem(ProjectRead):
    curators: list[AccountRead]
    current_teams: list[TeamRead]
    teams_total: int


class ProjectListRead(Page[ProjectListItem]):
    as_of: date


class DuplicateStudent(StudentRead):
    university: UniversityRead


class HomeRead(Schema):
    statistics: StatisticsRead
    my_projects: Page[ProjectRead]
    upcoming_meetings: list[CalendarMeetingRead]
