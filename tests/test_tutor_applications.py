"""入驻规则及附件验证。设置独立的 TUTOR_TEST_DATABASE_URL 时额外验证 PostgreSQL 事务。"""
import asyncio
import os
from datetime import timedelta
from io import BytesIO
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

import av
from fastapi import HTTPException, Request, Response
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.auth import User
from app.models.tutor import Tutor, TutorApplication
from app.routers import auth, tutor_applications as routes
from app.routers.admin_auth import AdminAccount
from app.routers.admin_tutors import Publication, publish
from app.routers.tutor import tutor_detail
from app.schemas.tutor_application import Draft, Review, Submission
from app.services import tutor_files
from app.services.auth import now_utc

DATA = dict(
    real_name="林晓", name="Lynn", contact="test@example.com", nationality="中国", time_zone="Asia/Shanghai",
    education="本科", english_level="C2", teaching_years=3, experience="成人英语", bio="英语教师",
    specialties=["business"], teaching_style="对话", target_students="成人", languages=["英语"],
    agreement_version="v1", agreement_accepted=True, avatar_key="avatar",
)


class ApplicationTests(TestCase):
    def test_partial_draft(self):
        user = uuid4()
        draft = Draft(name=" Lynn ", languages=["英语", "英语"])
        self.assertEqual(routes.prepare_files(user, draft, None, archive=False),
                         {"name": "Lynn", "languages": ["英语"]})
        for fields in ({"status": "approved"}, {"agreement_accepted": True}, {"time_zone": "invalid"},
                       {"teaching_years": -1}, {"bio": "x" * 2001}):
            with self.assertRaises(ValidationError):
                Draft(**fields)
        with self.assertRaises(HTTPException):
            routes.prepare_files(user, Draft(avatar_key="someone-else"), None, archive=False)

    @patch.object(routes, "now_utc")
    def test_submission_limits(self, clock):
        now = clock.return_value = now_utc()
        settings = Settings(_env_file=None, tutor_submission_daily_limit=2, tutor_submission_interval_seconds=60)
        db = Mock()
        for ages, wait in (([], 0), ([60], 0), ([59.1], 1), ([1, 100], 86300), ([10, 86399], 50)):
            with self.subTest(ages=ages):
                db.scalars.return_value.all.return_value = [now - timedelta(seconds=s) for s in ages]
                if not wait:
                    self.assertEqual(routes.check_limit(db, uuid4(), settings), now)
                    continue
                with self.assertRaises(HTTPException) as error:
                    routes.check_limit(db, uuid4(), settings)
                self.assertEqual(error.exception.status_code, 429)
                self.assertEqual(error.exception.headers["Retry-After"], str(wait))

    def test_submission_validation(self):
        for change in ({"agreement_accepted": False}, {"agreement_accepted": 1}, {"name": " "},
                       {"time_zone": "Invalid/Zone"}, {"status": "approved"}, {"specialties": []}):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                Submission(**(DATA | change))

    def test_review_validation(self):
        for decision, reason in (("approved", "理由"), ("rejected", None), ("rejected", " ")):
            with self.assertRaises(ValidationError):
                Review(decision=decision, rejection_reason=reason)

    def test_cross_account_and_kind(self):
        user = uuid4()
        key = f"staging/verified/{user}/avatar/{uuid4().hex}"
        # 旧直传路径可能含未经校验的文件，即使账号和用途正确也不能归档。
        for owner, kind, source in ((uuid4(), "avatar", key), (user, "video", key),
                                    (user, "avatar", key.replace("verified/", ""))):
            with self.assertRaises(HTTPException) as error:
                tutor_files.archive(owner, kind, source, [])
            self.assertEqual(error.exception.status_code, 422)

    def upload(self, user, mime, chunks):
        async def receive():
            return {"type": "http.request", "body": chunks.pop(0), "more_body": bool(chunks)}

        request = Request({"type": "http", "headers": [(b"content-type", mime)]}, receive)
        return asyncio.run(routes.upload(request, "avatar", user))

    @patch("app.services.storage.client")
    def test_file_limits(self, client):
        # 不传 Content-Length，确认分块累计超限时也不会写入 S3。
        for mime, chunks in ((b"image/png", [b""]), (b"image/png", [b"x" * (5 * 1024**2), b"x"]),
                             (b"video/mp4", [b"x"]), (b"image/png", [b"not an image"])):
            with self.assertRaises(HTTPException) as error:
                self.upload(uuid4(), mime, chunks)
            self.assertEqual(error.exception.status_code, 422)
        client.assert_not_called()

    @patch("app.services.storage.client")
    def test_archive_verified_bytes(self, client):
        user = uuid4()
        image = BytesIO()
        Image.new("RGB", (8, 8)).save(image, "PNG")
        raw = image.getvalue()
        s3 = client.return_value
        written = {}
        s3.put_object.side_effect = lambda **kw: written.update({kw["Key"]: kw["Body"].read()})
        source = self.upload(user, b"image/png", [raw[:10], raw[10:]]).key
        self.assertTrue(source.startswith(f"staging/verified/{user}/avatar/"))
        self.assertEqual(written, {source: raw})
        key = tutor_files.archive(user, "avatar", source, [])
        self.assertTrue(key.startswith(f"tutor-applications/{user}/avatar/"))
        self.assertEqual(s3.copy_object.call_args.kwargs["CopySource"]["Key"], source)
        self.assertEqual(s3.copy_object.call_args.kwargs["Key"], key)
        self.assertEqual(tutor_files.archive(user, "avatar", key, [key]), key)
        s3.copy_object.assert_called_once()
        s3.get_object.assert_not_called()

    def test_image_content(self):
        image = BytesIO()
        Image.new("RGB", (10, 10)).save(image, "PNG")
        image.seek(0)
        tutor_files.validate_content(image, "image/png")
        with self.assertRaises(HTTPException):
            tutor_files.validate_content(BytesIO(image.getvalue()), "image/jpeg")

    def test_video_duration(self):
        for seconds in (29, 30, 120, 121):
            video = BytesIO()
            with av.open(video, "w", format="mp4") as output:
                stream = output.add_stream("mpeg4", rate=1)
                stream.width = stream.height = 32
                for _ in range(seconds):
                    output.mux(stream.encode(av.VideoFrame(32, 32, "yuv420p")))
                output.mux(stream.encode())
            video.seek(0)
            if 30 <= seconds <= 120:
                tutor_files.validate_content(video, "video/mp4")
            else:
                with self.assertRaises(HTTPException):
                    tutor_files.validate_content(video, "video/mp4")


@skipUnless(os.environ.get("TUTOR_TEST_DATABASE_URL"), "需要已迁移的独立 PostgreSQL 测试库")
class ApplicationDatabaseTests(TestCase):
    @patch.object(tutor_files, "archive", return_value="private/avatar")
    @patch.object(routes, "require_user")
    def test_withdraw_cycle(self, require_user, archive):
        engine = create_engine(os.environ["TUTOR_TEST_DATABASE_URL"])
        self.addCleanup(engine.dispose)
        with engine.connect() as connection:
            transaction = connection.begin()
            with Session(connection, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                user, admin = uuid4(), uuid4()
                db.add_all([User(id=id, created_at=now_utc()) for id in (user, admin)])
                db.commit()
                account = AdminAccount(id=admin, username="admin", role="admin")
                settings = Settings(_env_file=None, tutor_submission_daily_limit=1)
                data = Submission(**DATA)
                require_user.return_value = user
                first = routes.submit(data, db, settings)
                require_user.return_value = admin
                with self.assertRaises(HTTPException) as denied:
                    routes.withdraw(first.id, db)
                self.assertEqual(denied.exception.status_code, 404)
                require_user.return_value = user
                result = routes.withdraw(first.id, db)
                self.assertEqual(result.status, "withdrawn")
                self.assertIsNotNone(result.withdrawn_at)
                self.assertIsNone(result.reviewed_at)
                self.assertEqual(routes.notifications(db), [])
                self.assertEqual(routes.applications(db, account, user_id=user).total, 0)
                with self.assertRaises(HTTPException):
                    routes.review(first.id, Review(decision="approved"), db, account)
                with self.assertRaises(HTTPException):
                    routes.withdraw(first.id, db)
                routes.save_draft(Draft(avatar_key="private/avatar"), db)
                with self.assertRaises(HTTPException) as limited:
                    routes.submit(data, db, settings)
                self.assertEqual(limited.exception.status_code, 429)
                self.assertIsNotNone(routes.get_draft(db))
                with patch.object(routes, "now_utc", return_value=result.submitted_at + timedelta(days=1)):
                    second = routes.submit(data, db, settings)
                self.assertNotEqual(first.id, second.id)
                self.assertEqual(routes.history(db).total, 2)
                self.assertIsNone(routes.get_draft(db))
            transaction.rollback()

    @patch.object(tutor_files, "preview", side_effect=lambda key: "signed" if key else None)
    @patch.object(tutor_files, "archive", return_value="private/avatar")
    @patch.object(routes, "require_user")
    def test_review_cycle(self, require_user, archive, preview):
        # 外层事务始终回滚，路由内提交只释放保存点。
        engine = create_engine(os.environ["TUTOR_TEST_DATABASE_URL"])
        self.addCleanup(engine.dispose)
        with engine.connect() as connection:
            transaction = connection.begin()
            with Session(connection, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                user, admin = uuid4(), uuid4()
                require_user.return_value = user
                db.add_all([User(id=id, created_at=now_utc()) for id in (user, admin)])
                db.commit()
                account = AdminAccount(id=admin, username="admin", role="admin")
                settings = Settings(_env_file=None)
                data = Submission(**DATA)
                def check_session(status, is_tutor=False):
                    # 与 /auth/me 的序列化方式一致，未申请时也必须保留显式 null。
                    with patch.object(auth, "require_user", return_value=user):
                        account = auth.me(Response(), db).model_dump(exclude_unset=True)
                    self.assertEqual(account["tutor_application_status"], status)
                    self.assertEqual(account["is_tutor"], is_tutor)
                    self.assertNotIn("phone", account)

                check_session(None)
                routes.save_draft(Draft(name="Lynn"), db)
                self.assertEqual(routes.get_draft(db).name, "Lynn")
                self.assertEqual(routes.history(db).total, 0)
                first = routes.submit(data, db, settings)
                check_session("pending")
                self.assertIsNone(routes.get_draft(db))
                with self.assertRaises(HTTPException):
                    routes.save_draft(Draft(name="Edit"), db)
                self.assertEqual(routes.applications(db, account).items[0].id, first.id)
                with self.assertRaises(HTTPException) as duplicate:
                    routes.submit(data, db, settings)
                self.assertEqual(duplicate.exception.status_code, 409)
                approve = Review(decision="approved")
                with self.assertRaises(HTTPException) as own:
                    routes.review(first.id, approve, db, account.model_copy(update={"id": user}))
                self.assertEqual(own.exception.status_code, 403)
                routes.review(first.id, Review(decision="rejected", rejection_reason="补资料"), db, account)
                self.assertEqual(routes.mine(db).rejection_reason, "补资料")
                check_session("rejected")
                self.assertEqual([n.id for n in routes.notifications(db)], [first.id])
                require_user.return_value = admin
                with self.assertRaises(HTTPException):
                    routes.mark_read(first.id, db)
                require_user.return_value = user
                routes.mark_read(first.id, db)
                routes.mark_read(first.id, db)
                self.assertEqual(routes.notifications(db), [])
                with self.assertRaises(HTTPException) as limited:
                    routes.submit(data, db, settings)
                self.assertEqual(limited.exception.status_code, 429)
                # 在测试中推进业务时间，避免真实等待限流窗口。
                with patch.object(routes, "now_utc", return_value=now_utc() + timedelta(minutes=2)):
                    second = routes.submit(data, db, settings)
                check_session("pending")
                with patch.object(routes, "now_utc", return_value=now_utc() + timedelta(minutes=3)):
                    result = routes.review(second.id, approve, db, account)
                self.assertEqual(routes.notifications(db)[0].status, "approved")
                with self.assertRaises(HTTPException):
                    routes.withdraw(second.id, db)
                check_session("approved", True)
                self.assertEqual(db.get(TutorApplication, first.id).status, "rejected")
                self.assertEqual(routes.history(db, page_size=1).items[0].id, second.id)
                records = routes.applications(db, account, status="all", user_id=user)
                self.assertEqual([item.id for item in records.items], [second.id, first.id])
                self.assertEqual(routes.applications(db, account, user_id=user).total, 0)
                self.assertEqual(routes.applications(db, account, status="all", user_id=admin).total, 0)
                self.assertEqual(routes.applications(db, account, status="rejected", user_id=user).total, 1)
                older = routes.history(db, page=2, page_size=1)
                self.assertEqual(older.total, 2)
                self.assertEqual([item.id for item in older.items], [first.id])
                self.assertEqual(routes.history_detail(first.id, db).rejection_reason, "补资料")
                require_user.return_value = admin
                self.assertEqual(routes.history(db).model_dump(), {"items": [], "total": 0})
                for missing in (first.id, uuid4()):
                    with self.assertRaises(HTTPException) as error:
                        routes.history_detail(missing, db)
                    self.assertEqual(error.exception.status_code, 404)
                require_user.return_value = user
                tutor = db.get(Tutor, result.tutor_id)
                self.assertEqual(tutor.user_id, user)
                self.assertFalse(tutor.is_published or tutor.purchase_enabled)
                with self.assertRaises(HTTPException):
                    tutor_detail(tutor.id, db)
                publish(tutor.id, Publication(is_published=True), Request({"type": "http", "headers": []}), Response(), db)
                public = tutor_detail(tutor.id, db).model_dump()
                self.assertEqual(public["avatar_url"], "signed")
                self.assertNotIn("real_name", public)
                with self.assertRaises(HTTPException) as repeated:
                    routes.review(second.id, approve, db, account)
                self.assertEqual(repeated.exception.status_code, 409)
                # 历史导师由运营直接绑定，未申请也应能使用工作台。
                db.add(Tutor(user_id=admin, name="Legacy"))
                db.commit()
                with patch.object(auth, "require_user", return_value=admin):
                    legacy = auth.me(Response(), db)
                self.assertTrue(legacy.is_tutor)
                self.assertIsNone(legacy.tutor_application_status)
            transaction.rollback()
