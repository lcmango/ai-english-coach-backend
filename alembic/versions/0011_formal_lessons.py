"""新增正式课课时、预约及试听共用的老师排期约束。"""

from alembic import op

revision = "0011_formal_lessons"
down_revision = "0010_update_users_comment"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    # 阻止试听写入直至占用回填和触发器安装均提交，避免切换中漏记预约。
    op.execute("LOCK TABLE trial_bookings IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
CREATE TABLE lesson_credits (
	user_id UUID NOT NULL,
	available INTEGER DEFAULT '0' NOT NULL,
	frozen INTEGER DEFAULT '0' NOT NULL,
	consumed INTEGER DEFAULT '0' NOT NULL,
	PRIMARY KEY (user_id),
	CONSTRAINT ck_lesson_credit_nonnegative CHECK (available >= 0 AND frozen >= 0 AND consumed >= 0),
	FOREIGN KEY(user_id) REFERENCES users (id)
)
    """)
    op.execute("""
CREATE TABLE lesson_slots (
	id UUID NOT NULL,
	tutor_id UUID NOT NULL,
	starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
	ends_at TIMESTAMP WITH TIME ZONE NOT NULL,
	meeting_url VARCHAR(2048) NOT NULL,
	is_open BOOLEAN DEFAULT true NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_lesson_slot_start UNIQUE (tutor_id, starts_at),
	CONSTRAINT ck_lesson_slot_range CHECK (ends_at > starts_at),
	FOREIGN KEY(tutor_id) REFERENCES tutors (id)
)
    """)
    op.execute("""
CREATE TABLE lesson_bookings (
	id UUID NOT NULL,
	user_id UUID NOT NULL,
	slot_id UUID NOT NULL,
	request_key UUID NOT NULL,
	status VARCHAR(20) DEFAULT 'confirmed' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	resolved_at TIMESTAMP WITH TIME ZONE,
	resolved_by VARCHAR(128),
	resolution VARCHAR(20),
	PRIMARY KEY (id),
	CONSTRAINT uq_lesson_booking_request UNIQUE (user_id, request_key),
	CONSTRAINT ck_lesson_booking_status CHECK (status IN ('confirmed', 'cancelled', 'completed', 'student_no_show')),
	FOREIGN KEY(user_id) REFERENCES lesson_credits (user_id),
	FOREIGN KEY(slot_id) REFERENCES lesson_slots (id)
)
    """)
    op.execute("""
CREATE TABLE lesson_credit_events (
	id UUID NOT NULL,
	user_id UUID NOT NULL,
	booking_id UUID,
	reference VARCHAR(128),
	phase VARCHAR(10) NOT NULL,
	actor VARCHAR(128) NOT NULL,
	available_delta INTEGER NOT NULL,
	frozen_delta INTEGER NOT NULL,
	consumed_delta INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_lesson_credit_event_phase UNIQUE (booking_id, phase),
	CONSTRAINT ck_lesson_credit_event_source CHECK ((phase = 'grant' AND booking_id IS NULL AND reference IS NOT NULL) OR (phase IN ('freeze', 'settle') AND booking_id IS NOT NULL AND reference IS NULL)),
	FOREIGN KEY(user_id) REFERENCES lesson_credits (user_id),
	FOREIGN KEY(booking_id) REFERENCES lesson_bookings (id),
	UNIQUE (reference)
)
    """)
    op.execute("""
CREATE TABLE tutor_lesson_occupancy (
	id UUID NOT NULL,
	tutor_id UUID NOT NULL,
	starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
	ends_at TIMESTAMP WITH TIME ZONE NOT NULL,
	trial_booking_id UUID,
	lesson_booking_id UUID,
	PRIMARY KEY (id),
	CONSTRAINT ck_tutor_occupancy_range CHECK (ends_at > starts_at),
	CONSTRAINT ck_tutor_occupancy_source CHECK ((trial_booking_id IS NULL) <> (lesson_booking_id IS NULL)),
	CONSTRAINT excl_tutor_occupancy_overlap EXCLUDE USING gist (tutor_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&),
	FOREIGN KEY(tutor_id) REFERENCES tutors (id),
	UNIQUE (trial_booking_id),
    FOREIGN KEY(trial_booking_id) REFERENCES trial_bookings (id) ON DELETE CASCADE,
	UNIQUE (lesson_booking_id),
	FOREIGN KEY(lesson_booking_id) REFERENCES lesson_bookings (id)
)
    """)
    op.execute("CREATE INDEX ix_tutor_occupancy_tutor_start ON tutor_lesson_occupancy (tutor_id, starts_at)")
    op.execute("""
        INSERT INTO tutor_lesson_occupancy (id, tutor_id, starts_at, ends_at, trial_booking_id)
        SELECT b.id, s.tutor_id, s.starts_at, s.starts_at + interval '25 minutes', b.id
        FROM trial_bookings b JOIN trial_slots s ON s.id = b.slot_id
        WHERE b.cancelled_at IS NULL
    """)
    # 触发器让旧版服务在滚动部署时也能登记试听占用。
    op.execute("""
        CREATE FUNCTION sync_trial_lesson_occupancy() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                DELETE FROM tutor_lesson_occupancy WHERE trial_booking_id = OLD.id;
            END IF;
            IF NEW.cancelled_at IS NULL THEN
                INSERT INTO tutor_lesson_occupancy (id, tutor_id, starts_at, ends_at, trial_booking_id)
                SELECT NEW.id, tutor_id, starts_at, starts_at + interval '25 minutes', NEW.id
                FROM trial_slots WHERE id = NEW.slot_id;
            END IF;
            RETURN NULL;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER trial_lesson_occupancy_sync
        AFTER INSERT OR UPDATE OF cancelled_at, slot_id ON trial_bookings
        FOR EACH ROW EXECUTE FUNCTION sync_trial_lesson_occupancy()
    """)


def downgrade():
    op.execute("DROP TRIGGER trial_lesson_occupancy_sync ON trial_bookings")
    op.execute("DROP FUNCTION sync_trial_lesson_occupancy()")
    op.drop_table("tutor_lesson_occupancy")
    op.drop_table("lesson_credit_events")
    op.drop_table("lesson_bookings")
    op.drop_table("lesson_slots")
    op.drop_table("lesson_credits")
