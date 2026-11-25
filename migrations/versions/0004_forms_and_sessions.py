"""Persist form fields and allow revocation of account sessions."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("account", sa.Column("token_version", sa.BigInteger(), nullable=False, server_default="0"))
    for field in ("first_name", "last_name", "middle_name"):
        op.add_column("student", sa.Column(field, sa.String(200), nullable=True))
    op.add_column("team", sa.Column("university_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_team_university_id_university", "team", "university", ["university_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_team_university_id", "team", ["university_id"])
    op.add_column("meeting", sa.Column("description", sa.Text(), nullable=False, server_default=""))


def downgrade():
    op.drop_column("meeting", "description")
    op.drop_index("ix_team_university_id", "team")
    op.drop_constraint("fk_team_university_id_university", "team", type_="foreignkey")
    op.drop_column("team", "university_id")
    for field in ("middle_name", "last_name", "first_name"):
        op.drop_column("student", field)
    op.drop_column("account", "token_version")
