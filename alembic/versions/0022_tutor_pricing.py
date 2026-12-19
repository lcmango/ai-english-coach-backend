"""老师独立定价，套餐仅用于同节数比价。"""
import sqlalchemy as sa
from alembic import op

revision = "0022_tutor_pricing"
down_revision = "0021_lesson_packages"


def upgrade():
    op.add_column("tutors", sa.Column("unit_amount", sa.Integer(), comment="正式课单节原价，人民币分"))
    op.add_column("tutors", sa.Column(
        "purchase_enabled", sa.Boolean(), nullable=False, server_default=sa.false(), comment="是否开放正式课购买",
    ))
    op.create_check_constraint(
        "ck_tutor_pricing", "tutors", "unit_amount > 0 AND (NOT purchase_enabled OR unit_amount IS NOT NULL)",
    )
    # 只在迁移时继承旧版最低在售单节价。多节包可能含折扣，不能据此推断原价。
    op.execute("""
        UPDATE tutors AS t SET unit_amount = p.price, purchase_enabled = TRUE
        FROM (SELECT tutor_id, MIN(amount) AS price FROM lesson_packages
              WHERE is_active AND quantity = 1 GROUP BY tutor_id) AS p
        WHERE t.id = p.tutor_id
    """)


def downgrade():
    op.drop_constraint("ck_tutor_pricing", "tutors", type_="check")
    op.drop_column("tutors", "purchase_enabled")
    op.drop_column("tutors", "unit_amount")
