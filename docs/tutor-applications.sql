-- PostgreSQL 结构参考，基于 0023。部署使用 Alembic 0025，不要重复执行本脚本。
BEGIN;

CREATE TABLE tutor_applications (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id),
    status varchar(16) NOT NULL DEFAULT 'pending',
    real_name varchar(100) NOT NULL,
    contact varchar(150) NOT NULL,
    nationality varchar(80) NOT NULL,
    time_zone varchar(64) NOT NULL,
    education varchar(200) NOT NULL,
    english_level varchar(80) NOT NULL,
    teaching_years smallint NOT NULL CHECK (teaching_years BETWEEN 0 AND 100),
    experience text NOT NULL,
    name varchar(100) NOT NULL,
    bio text NOT NULL,
    specialties varchar(50)[] NOT NULL CHECK (cardinality(specialties) BETWEEN 1 AND 10),
    teaching_style text NOT NULL,
    target_students text NOT NULL,
    languages varchar(50)[] NOT NULL CHECK (cardinality(languages) BETWEEN 1 AND 10),
    avatar_key text NOT NULL,
    video_key text,
    certificate_keys text[] NOT NULL DEFAULT '{}' CHECK (cardinality(certificate_keys) <= 5),
    agreement_version varchar(64) NOT NULL,
    submitted_at timestamptz NOT NULL DEFAULT now(),
    reviewer_id uuid REFERENCES users(id),
    reviewed_at timestamptz,
    rejection_reason text,
    tutor_id uuid UNIQUE REFERENCES tutors(id),
    withdrawn_at timestamptz,
    notification_read_at timestamptz,
    CONSTRAINT ck_application_review CHECK (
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
    )
);

-- 保留每次驳回的原始快照，并发提交由唯一索引兜底。
CREATE UNIQUE INDEX uq_tutor_application_active ON tutor_applications (user_id)
    WHERE status IN ('pending', 'approved');
CREATE INDEX ix_tutor_application_latest ON tutor_applications (user_id, submitted_at DESC, id DESC);
CREATE INDEX ix_tutor_application_queue ON tutor_applications (status, submitted_at DESC, id DESC);

COMMENT ON TABLE tutor_applications IS '导师入驻申请及审核快照，每次提交一行，驳回重提新增记录';
COMMENT ON COLUMN tutor_applications.id IS '申请 ID，服务端生成 UUID';
COMMENT ON COLUMN tutor_applications.user_id IS '申请人登录账号，取自当前会话';
COMMENT ON COLUMN tutor_applications.withdrawn_at IS '申请人撤回时间';
COMMENT ON COLUMN tutor_applications.notification_read_at IS '申请人确认审核通知的时间';
COMMENT ON COLUMN tutor_applications.status IS 'pending 待审核，approved 已通过，rejected 已驳回，withdrawn 已撤回';

CREATE TABLE tutor_application_drafts (
    user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    profile jsonb NOT NULL,
    updated_at timestamptz NOT NULL
);
COMMENT ON TABLE tutor_application_drafts IS '本人未提交的入驻资料，每个账号一份';
COMMENT ON COLUMN tutor_applications.real_name IS '真实姓名，仅审核使用';
COMMENT ON COLUMN tutor_applications.contact IS '联系电话或邮箱，仅审核使用';
COMMENT ON COLUMN tutor_applications.nationality IS '国籍，仅审核使用';
COMMENT ON COLUMN tutor_applications.time_zone IS '申请人所在 IANA 时区，用于沟通排课';
COMMENT ON COLUMN tutor_applications.education IS '学历及教育背景，仅审核使用';
COMMENT ON COLUMN tutor_applications.english_level IS '英语水平或考试成绩，仅审核使用';
COMMENT ON COLUMN tutor_applications.teaching_years IS '完整教龄年数，无经验填零';
COMMENT ON COLUMN tutor_applications.experience IS '教学经历说明，仅审核使用';
COMMENT ON COLUMN tutor_applications.name IS '导师主页展示名，可与真名不同';
COMMENT ON COLUMN tutor_applications.bio IS '公开自我介绍';
COMMENT ON COLUMN tutor_applications.specialties IS '公开擅长方向编码，沿用老师档案标签';
COMMENT ON COLUMN tutor_applications.teaching_style IS '公开教学风格';
COMMENT ON COLUMN tutor_applications.target_students IS '公开适合的学员群体';
COMMENT ON COLUMN tutor_applications.languages IS '公开授课语言列表';
COMMENT ON COLUMN tutor_applications.avatar_key IS '头像的私有桶对象键，审核前不可公开读取';
COMMENT ON COLUMN tutor_applications.video_key IS '可选介绍视频对象键，不存临时链接';
COMMENT ON COLUMN tutor_applications.certificate_keys IS '资质证明对象键，最多五份，永不公开';
COMMENT ON COLUMN tutor_applications.agreement_version IS '提交时申请人明确同意的入驻协议版本';
COMMENT ON COLUMN tutor_applications.submitted_at IS '服务端收到申请及协议确认的时间';
COMMENT ON COLUMN tutor_applications.reviewer_id IS '执行审核的管理员账号，保留历史归属';
COMMENT ON COLUMN tutor_applications.reviewed_at IS '审核决定生效时间，待审为空';
COMMENT ON COLUMN tutor_applications.rejection_reason IS '驳回时必填，申请人可见';
COMMENT ON COLUMN tutor_applications.tutor_id IS '通过时创建的导师档案 ID，其他状态为空';

-- 旧档案保留 avatar_url。公开查询仅从 tutors 读取资料。
ALTER TABLE tutors
    ADD COLUMN avatar_key text,
    ADD COLUMN video_key text,
    ADD COLUMN teaching_style text,
    ADD COLUMN target_students text,
    ADD COLUMN languages varchar(50)[] NOT NULL DEFAULT '{}';
COMMENT ON COLUMN tutors.avatar_key IS '已审核头像对象键，空时回退原 avatar_url';
COMMENT ON COLUMN tutors.video_key IS '已审核介绍视频对象键，上架后生成短期播放地址';
COMMENT ON COLUMN tutors.teaching_style IS '导师主页教学风格';
COMMENT ON COLUMN tutors.target_students IS '导师主页适合学员群体';
COMMENT ON COLUMN tutors.languages IS '导师主页授课语言，旧档案默认空数组';

COMMIT;
