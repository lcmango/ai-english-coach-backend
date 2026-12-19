"""保留原支付与预约数据，只为新付费课时建立批次。"""
import sqlalchemy as sa
from alembic import op

revision = "0021_lesson_packages"
down_revision = "0020_payments"


def event_sources(phases):
    op.drop_constraint("ck_lesson_credit_event_source", "lesson_credit_events", type_="check")
    op.create_check_constraint(
        "ck_lesson_credit_event_source", "lesson_credit_events",
        f"(phase IN ({phases}) AND booking_id IS NULL AND reference IS NOT NULL) OR "
        "(phase IN ('freeze','settle') AND booking_id IS NOT NULL AND reference IS NULL)",
    )


def upgrade():
    op.create_table('lesson_packages',
        sa.Column('id', sa.Uuid(), nullable=False, comment='课时包商品 ID'),
        sa.Column('tutor_id', sa.Uuid(), nullable=False, comment='归属老师，创建后不可更换'),
        sa.Column('subject', sa.String(length=64), nullable=False, comment='支付页面商品名称'),
        sa.Column('quantity', sa.Integer(), nullable=False, comment='购买一次发放的课时数'),
        sa.Column('amount', sa.Integer(), nullable=False, comment='整包售价，人民币分'),
        sa.Column('is_active', sa.Boolean(), nullable=False, comment='上架后且老师公开时可购买'),
        sa.CheckConstraint('quantity > 0 AND amount > 0', name='ck_lesson_package_positive'),
        sa.ForeignKeyConstraint(['tutor_id'], ['tutors.id'], ),
        sa.PrimaryKeyConstraint('id'),
        comment='老师独立定价的正式课时包，下架保留历史订单'
    )
    op.create_index(op.f('ix_lesson_packages_tutor_id'), 'lesson_packages', ['tutor_id'], unique=False)
    op.create_table('purchased_credits',
        sa.Column('number', sa.String(length=64), nullable=False, comment='实际发课的支付单'),
        sa.Column('user_id', sa.Uuid(), nullable=False, comment='学员账号'),
        sa.Column('tutor_id', sa.Uuid(), nullable=False, comment='仅限该老师'),
        sa.Column('available', sa.Integer(), nullable=False, comment='未预约且未申请退款的课时'),
        sa.Column('frozen', sa.Integer(), nullable=False, comment='已预约待结算'),
        sa.Column('consumed', sa.Integer(), nullable=False, comment='已消耗'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment='到账发放时间'),
        sa.CheckConstraint('available >= 0 AND frozen >= 0 AND consumed >= 0', name='ck_purchased_nonnegative'),
        sa.ForeignKeyConstraint(['number'], ['payments.out_trade_no'], ),
        sa.ForeignKeyConstraint(['tutor_id'], ['tutors.id'], ),
        sa.ForeignKeyConstraint(['user_id'], ['lesson_credits.user_id'], ),
        sa.PrimaryKeyConstraint('number'),
        comment='已发放的付费课时明细，属于学员总账户的一部分，按原支付单追踪退款'
    )
    op.create_index(op.f('ix_purchased_credits_user_id'), 'purchased_credits', ['user_id'], unique=False)
    op.add_column("payments", sa.Column("tutor_id", sa.Uuid(), sa.ForeignKey("tutors.id"), comment="成交老师，旧订单可为空"))
    op.add_column("payments", sa.Column("quantity", sa.Integer(), comment="下单时课时数快照，旧订单可为空"))
    op.add_column("lesson_bookings", sa.Column(
        "payment_no", sa.String(64), sa.ForeignKey("purchased_credits.number"), comment="冻结的原支付单，通用赠课为空",
    ))
    event_sources("'grant','refund','restore'")


def downgrade():
    # 有正式交易后不能静默丢弃老师归属，否则回退会把付费课时变成通用余额。
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM payments WHERE tutor_id IS NOT NULL) THEN
            RAISE EXCEPTION '存在课时包订单，不能直接回退';
        END IF;
    END $$""")
    event_sources("'grant'")
    op.drop_column("lesson_bookings", "payment_no")
    op.drop_column("payments", "quantity")
    op.drop_column("payments", "tutor_id")
    op.drop_table("purchased_credits")
    op.drop_table("lesson_packages")
