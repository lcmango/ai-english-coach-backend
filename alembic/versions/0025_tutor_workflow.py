"""导师撤回、草稿与审核通知。"""
from alembic import op

revision = "0025_tutor_workflow"
down_revision = "0024_tutor_applications"


def upgrade():
    op.execute("""
ALTER TABLE tutor_applications
    DROP CONSTRAINT ck_application_review,
    ADD COLUMN withdrawn_at timestamptz,
    ADD COLUMN notification_read_at timestamptz;
-- 上线前已完成的审核不补发通知。
UPDATE tutor_applications SET notification_read_at = reviewed_at WHERE reviewed_at IS NOT NULL;
ALTER TABLE tutor_applications ADD CONSTRAINT ck_application_review CHECK (
        (((status = 'pending' AND withdrawn_at IS NULL)
            OR (status = 'withdrawn' AND withdrawn_at IS NOT NULL AND withdrawn_at >= submitted_at))
            AND notification_read_at IS NULL AND reviewer_id IS NULL AND reviewed_at IS NULL
            AND rejection_reason IS NULL AND tutor_id IS NULL)
        OR (withdrawn_at IS NULL AND reviewer_id IS NOT NULL AND reviewer_id <> user_id
            AND reviewed_at IS NOT NULL AND reviewed_at >= submitted_at AND (
                (status = 'approved' AND tutor_id IS NOT NULL AND rejection_reason IS NULL)
                OR (status = 'rejected' AND tutor_id IS NULL AND rejection_reason IS NOT NULL
                    AND length(btrim(rejection_reason)) BETWEEN 1 AND 500)
            ))
    );
COMMENT ON COLUMN tutor_applications.withdrawn_at IS '申请人撤回时间';
COMMENT ON COLUMN tutor_applications.notification_read_at IS '申请人确认审核通知的时间';
COMMENT ON COLUMN tutor_applications.status IS 'pending 待审核，approved 已通过，rejected 已驳回，withdrawn 已撤回';
CREATE TABLE tutor_application_drafts (
    user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    profile jsonb NOT NULL,
    updated_at timestamptz NOT NULL
);
COMMENT ON TABLE tutor_application_drafts IS '本人未提交的入驻资料，每个账号一份';
""")


def downgrade():
    # 旧版无法表达撤回状态，拒绝静默篡改历史或丢弃未提交的资料。
    op.execute("""
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM tutor_applications WHERE status = 'withdrawn')
        OR EXISTS (SELECT 1 FROM tutor_application_drafts) THEN
        RAISE EXCEPTION '请先处理已撤回申请和草稿再降级';
    END IF;
END $$;
DROP TABLE tutor_application_drafts;
ALTER TABLE tutor_applications DROP CONSTRAINT ck_application_review,
    DROP COLUMN withdrawn_at, DROP COLUMN notification_read_at;
ALTER TABLE tutor_applications ADD CONSTRAINT ck_application_review CHECK (
        (status = 'pending' AND reviewer_id IS NULL AND reviewed_at IS NULL
            AND rejection_reason IS NULL AND tutor_id IS NULL)
        OR (reviewer_id IS NOT NULL AND reviewer_id <> user_id
            AND reviewed_at IS NOT NULL AND reviewed_at >= submitted_at AND (
                (status = 'approved' AND tutor_id IS NOT NULL AND rejection_reason IS NULL)
                OR (status = 'rejected' AND tutor_id IS NULL AND rejection_reason IS NOT NULL
                    AND length(btrim(rejection_reason)) BETWEEN 1 AND 500)
            ))
    );
COMMENT ON COLUMN tutor_applications.status IS 'pending 待审核，approved 已通过，rejected 已驳回';
""")
