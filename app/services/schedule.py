from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.lesson import TutorLessonOccupancy

BOOKING_WINDOW = timedelta(days=21)
CANCELLATION_NOTICE = timedelta(hours=24)
TRIAL_DURATION = timedelta(minutes=25)
LESSON_DURATION = timedelta(minutes=50)
SCHEDULE_CELL = timedelta(minutes=30)


def tutor_is_occupied(tutor_id, starts_at, ends_at):
    occupancy = TutorLessonOccupancy
    return select(occupancy.id).where(
        occupancy.tutor_id == tutor_id,
        occupancy.starts_at < ends_at,
        occupancy.ends_at > starts_at,
    ).exists()


def is_schedule_conflict(error: IntegrityError) -> bool:
    return getattr(getattr(error.orig, "diag", None), "constraint_name", None) == "excl_tutor_occupancy_overlap"
