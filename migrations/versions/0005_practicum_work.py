"""Persist meeting records and assignment work, enforce calendar integrity."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def identity():
    return sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True)


def reference(table, *, nullable=False, primary_key=False, ondelete="RESTRICT"):
    return sa.Column(
        f"{table}_id", sa.BigInteger(), sa.ForeignKey(f"{table}.id", ondelete=ondelete),
        nullable=nullable, primary_key=primary_key,
    )


def upgrade():
    op.add_column("project_curator", sa.Column("joined_on", sa.Date()))
    op.create_table(
        "former_project_curator",
        reference("project", primary_key=True, ondelete="CASCADE"),
        sa.Column("account_id", sa.BigInteger(), sa.ForeignKey("account.id"), primary_key=True),
        sa.Column("left_on", sa.Date(), primary_key=True),
        sa.Column("joined_on", sa.Date()),
    )

    op.add_column("meeting", sa.Column("project_team_id", sa.BigInteger()))
    op.create_foreign_key(
        "fk_meeting_project_team_id_project_team", "meeting", "project_team",
        ["project_team_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_index("ix_meeting_project_team_id", "meeting", ["project_team_id"])
    op.add_column("meeting", sa.Column("ends_at", sa.DateTime(timezone=True)))
    op.add_column("meeting", sa.Column("status", sa.String(20), nullable=False, server_default="scheduled"))
    op.add_column("meeting", sa.Column("version", sa.BigInteger(), nullable=False, server_default="1"))
    for name in ("location", "minutes"):
        op.add_column("meeting", sa.Column(name, sa.Text(), nullable=False, server_default=""))
    op.create_check_constraint("times", "meeting", "ends_at IS NULL OR ends_at > starts_at")
    op.create_check_constraint(
        "status", "meeting", "status IN ('scheduled', 'inProgress', 'completed', 'canceled')"
    )
    op.create_table(
        "meeting_attendance",
        identity(),
        reference("meeting", ondelete="CASCADE"),
        reference("student", nullable=True),
        reference("account", nullable=True),
        sa.Column("present", sa.Boolean(), nullable=False),
        sa.CheckConstraint("num_nonnulls(student_id, account_id) = 1", name="participant"),
        sa.UniqueConstraint("meeting_id", "student_id", name="uq_meeting_attendance_student"),
        sa.UniqueConstraint("meeting_id", "account_id", name="uq_meeting_attendance_account"),
    )
    op.create_table(
        "meeting_task",
        identity(),
        reference("meeting", ondelete="CASCADE"),
        reference("student", nullable=True),
        reference("account", nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("role", sa.String(100)),
        sa.Column("done", sa.Boolean(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint("num_nonnulls(student_id, account_id) <= 1", name="owner"),
        sa.CheckConstraint("length(btrim(title)) > 0", name="title"),
    )
    op.create_index("ix_meeting_task_meeting_id", "meeting_task", ["meeting_id"])
    op.create_table(
        "artifact",
        identity(),
        reference("project_team"),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("url", sa.String(2083), nullable=False),
        sa.CheckConstraint("url ~* '^https?://'", name="url"),
    )
    op.create_index("ix_artifact_project_team_id", "artifact", ["project_team_id"])
    op.create_table(
        "grade",
        reference("project_team", primary_key=True),
        reference("student", primary_key=True),
        sa.Column("checkpoint", sa.SmallInteger(), primary_key=True),
        sa.Column("score", sa.SmallInteger()),
        sa.Column("comment", sa.Text(), nullable=False),
        reference("account"),
        sa.CheckConstraint("checkpoint BETWEEN 1 AND 3", name="checkpoint"),
        sa.CheckConstraint("score BETWEEN 0 AND 100", name="score"),
    )

    # Never guess between two parallel projects or change the timestamps/IDs of old meetings.
    op.execute("""
        UPDATE meeting m SET project_team_id = (
            SELECT min(p.id) FROM project_team p
            WHERE p.team_id = m.team_id
              AND daterange(p.starts_on, p.ends_on, '[]') @>
                  (m.starts_at AT TIME ZONE 'Asia/Yekaterinburg')::date
            HAVING count(*) = 1
        )
    """)
    install_calendar_guards()


def install_calendar_guards():
    # Earlier versions allowed overlapping date ranges. Keep all existing rows and
    # guard new/changed dates. Lock the same parent even when no child exists yet,
    # then check the interval in a fresh READ COMMITTED snapshot.
    op.execute("""
        CREATE FUNCTION check_team_membership() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM 1 FROM team WHERE id = NEW.team_id FOR NO KEY UPDATE;
            IF EXISTS (
                SELECT 1 FROM team_member t
                WHERE t.team_id = NEW.team_id AND t.student_id = NEW.student_id
                  AND t.id <> NEW.id
                  AND daterange(t.joined_on, t.left_on, '[]') &&
                      daterange(NEW.joined_on, NEW.left_on, '[]')
            ) THEN
                RAISE exclusion_violation USING CONSTRAINT = 'member_overlap';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER team_membership_dates
        BEFORE INSERT OR UPDATE OF team_id, student_id, joined_on, left_on ON team_member
        FOR EACH ROW EXECUTE FUNCTION check_team_membership()
    """)
    op.execute("""
        CREATE FUNCTION check_assignment_dates() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            period daterange := daterange(NEW.starts_on, NEW.ends_on, '[]');
        BEGIN
            PERFORM 1 FROM team WHERE id = NEW.team_id FOR NO KEY UPDATE;
            IF EXISTS (
                SELECT 1 FROM project_team p
                WHERE p.team_id = NEW.team_id AND p.project_id = NEW.project_id
                  AND p.id <> NEW.id AND daterange(p.starts_on, p.ends_on, '[]') && period
            ) THEN
                RAISE exclusion_violation USING CONSTRAINT = 'assignment_overlap';
            END IF;
            IF TG_OP = 'UPDATE' THEN
                IF EXISTS (
                    SELECT 1 FROM project_team_curator c WHERE c.project_team_id = NEW.id
                      AND (NOT period @> c.joined_on OR NOT period @> c.left_on)
                ) THEN
                    RAISE check_violation USING CONSTRAINT = 'curator_outside_assignment';
                END IF;
                IF EXISTS (
                    SELECT 1 FROM meeting m WHERE m.project_team_id = NEW.id AND (
                        m.team_id <> NEW.team_id OR NOT period @>
                        (m.starts_at AT TIME ZONE 'Asia/Yekaterinburg')::date
                    )
                ) THEN
                    RAISE check_violation USING CONSTRAINT = 'meeting_outside_assignment';
                END IF;
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER assignment_dates
        BEFORE INSERT OR UPDATE OF team_id, project_id, starts_on, ends_on ON project_team
        FOR EACH ROW EXECUTE FUNCTION check_assignment_dates()
    """)
    op.execute("""
        CREATE FUNCTION check_curator_dates() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            period daterange;
        BEGIN
            SELECT daterange(starts_on, ends_on, '[]') INTO period FROM project_team
            WHERE id = NEW.project_team_id FOR NO KEY UPDATE;
            IF NOT period @> NEW.joined_on OR NOT period @> NEW.left_on THEN
                RAISE check_violation USING CONSTRAINT = 'curator_outside_assignment';
            END IF;
            IF EXISTS (
                SELECT 1 FROM project_team_curator c
                WHERE c.project_team_id = NEW.project_team_id AND c.account_id = NEW.account_id
                  AND c.id <> NEW.id
                  AND daterange(c.joined_on, c.left_on, '[]') &&
                      daterange(NEW.joined_on, NEW.left_on, '[]')
            ) THEN
                RAISE exclusion_violation USING CONSTRAINT = 'curator_overlap';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER curator_dates
        BEFORE INSERT OR UPDATE OF project_team_id, account_id, joined_on, left_on
        ON project_team_curator FOR EACH ROW EXECUTE FUNCTION check_curator_dates()
    """)


def downgrade():
    for table, trigger, function in (
        ("project_team_curator", "curator_dates", "check_curator_dates"),
        ("project_team", "assignment_dates", "check_assignment_dates"),
        ("team_member", "team_membership_dates", "check_team_membership"),
    ):
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
        op.execute(f"DROP FUNCTION {function}()")
    for table in ("grade", "artifact", "meeting_task", "meeting_attendance"):
        op.drop_table(table)
    op.drop_constraint(op.f("ck_meeting_status"), "meeting", type_="check")
    op.drop_constraint(op.f("ck_meeting_times"), "meeting", type_="check")
    op.drop_index("ix_meeting_project_team_id", table_name="meeting")
    op.drop_constraint("fk_meeting_project_team_id_project_team", "meeting", type_="foreignkey")
    for name in ("minutes", "location", "version", "status", "ends_at", "project_team_id"):
        op.drop_column("meeting", name)
    op.drop_table("former_project_curator")
    op.drop_column("project_curator", "joined_on")
