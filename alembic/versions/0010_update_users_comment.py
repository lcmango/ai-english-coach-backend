"""更新用户表注释，涵盖学员和老师账号。"""

from alembic import op

revision = "0010_update_users_comment"
down_revision = "0009_tutor_accounts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table_comment("users", "用户账号及联系方式", existing_comment="学员账号及联系方式")


def downgrade():
    op.create_table_comment("users", "学员账号及联系方式", existing_comment="用户账号及联系方式")
