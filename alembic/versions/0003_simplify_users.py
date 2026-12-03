"""将密码凭据与联系方式合并到学员主表。"""

import sqlalchemy as sa
from alembic import op

revision = "0003_simplify_users"
down_revision = "0002_password_and_contact"
branch_labels = None
depends_on = None


def upgrade():
    for name, size in (("username", 32), ("password_hash", 255), ("email", 254), ("phone", 16)):
        op.add_column("users", sa.Column(name, sa.String(size), nullable=True))
    op.add_column("users", sa.Column("contact_verified_at", sa.DateTime(timezone=True), nullable=True))

    # 保留 UUID、密码哈希和原验证状态。已录入的联系方式优先，没有时用旧手机号身份。
    op.execute("""
        UPDATE users AS u SET username = p.username, password_hash = p.password_hash
        FROM password_credentials AS p WHERE p.user_id = u.id
    """)
    op.execute("""
        UPDATE users AS u
        SET email = CASE WHEN c.kind = 'email' THEN lower(c.value) END,
            phone = CASE WHEN c.kind = 'phone' THEN c.value END,
            contact_verified_at = c.verified_at
        FROM user_contacts AS c WHERE c.user_id = u.id
    """)
    op.execute("""
        UPDATE users AS u SET phone = p.identifier, contact_verified_at = p.verified_at
        FROM (
            SELECT DISTINCT ON (user_id) user_id, identifier, verified_at
            FROM login_identities WHERE kind = 'phone'
            ORDER BY user_id, verified_at DESC, identifier
        ) AS p WHERE p.user_id = u.id AND u.phone IS NULL AND u.email IS NULL
    """)
    # 旧库允许重复联系方式。遇到冲突就回滚整次迁移，由运营确认归属。
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM users WHERE email IS NOT NULL GROUP BY email HAVING count(*) > 1
            ) OR EXISTS (
                SELECT 1 FROM users WHERE phone IS NOT NULL GROUP BY phone HAVING count(*) > 1
            ) OR EXISTS (
                SELECT 1 FROM users u JOIN login_identities i
                  ON i.kind = 'phone' AND i.identifier = u.phone AND i.user_id <> u.id
            ) OR EXISTS (
                SELECT 1 FROM users u JOIN users v
                  ON u.phone ~ '^[+]861[3-9][0-9]{9}$' AND v.username = substring(u.phone from 4)
                  AND u.id <> v.id
            ) THEN
                RAISE EXCEPTION 'Conflicting legacy contact identifiers; reconcile ownership before migration';
            END IF;
        END $$;
    """)
    for name in ("username", "email", "phone"):
        op.create_unique_constraint(f"uq_users_{name}", "users", [name])


def downgrade():
    # 新账号只写 users，回滚前需显式恢复或导出数据。
    raise RuntimeError("Restore a pre-migration backup before downgrading this revision")
