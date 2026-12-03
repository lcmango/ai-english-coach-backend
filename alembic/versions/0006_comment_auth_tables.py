"""为认证表和字段添加数据库注释。"""

from alembic import op

revision = "0006_comment_auth_tables"
down_revision = "0005_create_tutors"
branch_labels = None
depends_on = None

AUTH_COMMENTS = {
    "users": (
        "学员账号及联系方式",
        {
            "id": "学员账号 ID",
            "created_at": "账号创建时间",
            "username": "登录用户名，旧短信账号可为空",
            "password_hash": "登录密码的哈希值",
            "email": "学员联系邮箱",
            "phone": "学员联系手机号",
            "contact_verified_at": "当前联系方式完成验证的时间，未验证时为空",
        },
    ),
    "login_identities": (
        "已验证的登录标识及其关联的学员账号",
        {
            "id": "登录标识记录 ID",
            "user_id": "关联的学员账号 ID",
            "kind": "登录标识类型，目前使用 phone",
            "identifier": "登录标识的值，目前为手机号",
            "verified_at": "登录标识完成验证的时间",
        },
    ),
    "verification_codes": (
        "短信验证码的发放和校验记录",
        {
            "id": "验证码记录 ID",
            "phone": "接收验证码的手机号",
            "source": "发码请求的客户端 IP，用于限流",
            "digest": "验证码摘要",
            "created_at": "验证码发放时间",
            "expires_at": "验证码失效时间",
            "consumed_at": "验证码成功使用的时间，未使用时为空",
            "attempts": "验证码校验失败次数",
        },
    ),
    "login_sessions": (
        "学员登录会话",
        {
            "digest": "会话 Cookie 中随机令牌的摘要",
            "user_id": "关联的学员账号 ID",
            "expires_at": "会话失效时间",
        },
    ),
    "password_rate_limits": (
        "注册和密码登录的请求限流记录",
        {
            "key": "按操作和来源或账号生成的限流键摘要",
            "window_started_at": "当前限流窗口的开始时间",
            "attempts": "当前窗口内计入限流的请求次数",
        },
    ),
}


def upgrade():
    # PostgreSQL 只更新表和列的注释，保留原有数据与约束。
    for table, (table_comment, columns) in AUTH_COMMENTS.items():
        op.create_table_comment(table, table_comment)
        for column, comment in columns.items():
            op.alter_column(table, column, comment=comment)


def downgrade():
    for table, (_, columns) in AUTH_COMMENTS.items():
        for column in columns:
            op.alter_column(table, column, comment=None)
        op.drop_table_comment(table)
