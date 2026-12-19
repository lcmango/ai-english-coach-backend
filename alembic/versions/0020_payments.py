"""记录网关支付和待确认的退款，不改动现有课时账户。"""
import sqlalchemy as sa
from alembic import op

revision = "0020_payments"
down_revision = "0019_material_comments"


def upgrade():
    op.create_table(
        'payments',
        sa.Column('out_trade_no', sa.String(length=64), nullable=False, comment='本站生成的支付单号'),
        sa.Column('user_id', sa.Uuid(), nullable=False, comment='付款账号'),
        sa.Column('request_key', sa.Uuid(), nullable=False, comment='同一账号同一次请求的重试凭据'),
        sa.Column('purchase_id', sa.Uuid(), nullable=False, comment='同一账号一次购买的各渠道尝试共用此编号'),
        sa.Column('product_id', sa.String(length=64), nullable=False, comment='服务端商品标识'),
        sa.Column('subject', sa.String(length=128), nullable=False, comment='下单时的商品名快照'),
        sa.Column('amount', sa.Integer(), nullable=False, comment='下单时的应付金额，单位分'),
        sa.Column('channel', sa.String(length=10), nullable=False, comment='微信或支付宝'),
        sa.Column('status', sa.String(length=16), nullable=False, comment='本地确认的支付或退款状态'),
        sa.Column('order_no', sa.String(length=128), nullable=True, comment='网关订单号'),
        sa.Column('trade_no', sa.String(length=128), nullable=True, comment='渠道交易流水号'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment='本地下单时间'),
        sa.Column('expire_at', sa.DateTime(timezone=True), nullable=True, comment='网关支付过期时间'),
        sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True, comment='网关确认到账时间，退款后保留'),
        sa.Column('refund_by', sa.String(length=64), nullable=True, comment='发起退款的管理员 ID 或 duplicate'),
        sa.Column('refund_reason', sa.String(length=26), nullable=True, comment='首次退款原因，重试沿用'),
        sa.Column('refund_next_at', sa.DateTime(timezone=True), nullable=True, comment='待确认退款的下次重试时间'),
        sa.CheckConstraint("channel IN ('wechat','alipay')", name='ck_payment_channel'),
        sa.CheckConstraint("status IN ('pending','closed','paid','refunding','refunded')", name='ck_payment_status'),
        sa.CheckConstraint('amount > 0', name='ck_payment_amount'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('out_trade_no'),
        sa.UniqueConstraint('order_no'),
        sa.UniqueConstraint('user_id', 'request_key', name='uq_payment_request'),
        comment='网关支付记录，每次切换渠道生成新记录，不存密钥或支付链接'
    )
    op.create_index(op.f('ix_payments_refund_next_at'), 'payments', ['refund_next_at'], unique=False)
    op.create_index(op.f('ix_payments_user_id'), 'payments', ['user_id'], unique=False)


def downgrade():
    op.drop_table("payments")
