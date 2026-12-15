"""为已部署的运营后台角色和会话表补充数据库注释。"""

from alembic import op

revision = "0015_comment_admin_auth"
down_revision = "0014_admin_auth"
branch_labels = None
depends_on = None

TABLES = {
    "admin_memberships": (
        "运营后台角色分配，每个用户最多一条；未分配时无后台权限",
        {
            "user_id": "被授予后台角色的用户账号 ID",
            "role": "后台角色代码，目前支持 admin",
        },
    ),
    "admin_sessions": (
        "独立于官网的运营后台登录会话；撤销后台角色时级联清除",
        {
            "digest": "后台 Cookie 令牌的摘要",
            "user_id": "会话所属的后台成员账号 ID",
            "expires_at": "后台会话失效时间",
        },
    ),
}


def upgrade() -> None:
    for table, (comment, columns) in TABLES.items():
        op.create_table_comment(table, comment)
        for column, description in columns.items():
            op.alter_column(table, column, comment=description)


def downgrade() -> None:
    for table, (_, columns) in TABLES.items():
        for column in columns:
            op.alter_column(table, column, comment=None)
        op.drop_table_comment(table)
