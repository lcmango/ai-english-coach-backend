"""只用模拟上游和内存数据库，不产生生成费用，也不访问真实存储。"""
from datetime import timedelta
from unittest import TestCase
from unittest.mock import call, patch
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.textbook import Listening, Textbook
from app.routers.materials import Exercise, listening_history, result
from app.routers.textbooks import library
from app.services.auth import now_utc
from app.services.textbooks import poll_one


class MaterialTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        for model in (Listening, Textbook):
            model.__table__.create(self.engine)
        self.user = uuid4()
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        engine = patch("app.services.textbooks.get_engine", return_value=self.engine)
        engine.start()
        self.addCleanup(engine.stop)

    @patch("app.services.textbooks.archive", side_effect=[OSError(), None])
    @patch("app.services.textbooks.upstream")
    def test_retry_only_copies_existing_pdf(self, api, archive):
        book = Textbook(user_id=self.user, session_id="s", title="test", created_at=now_utc(),
                        status="succeeded", download_url="https://example.org/book.pdf", next_poll=now_utc())
        self.db.add(book)
        self.db.commit()
        poll_one(Textbook)
        self.db.refresh(book)
        self.assertIsNone(book.object_key)
        self.assertIsNotNone(book.next_poll)
        book.next_poll = now_utc()
        self.db.commit()
        poll_one(Textbook)
        self.db.refresh(book)
        self.assertEqual(book.object_key, f"textbooks/{self.user}/{book.id}.pdf")
        self.assertIsNone(book.next_poll)
        self.assertIsNone(book.download_url)
        self.assertEqual(archive.call_count, 2)
        api.assert_not_called()

    @patch("app.routers.textbooks.require_user")
    def test_library_scope_search_and_order(self, auth):
        auth.return_value = self.user
        now = now_utc()
        self.db.add_all([
            Listening(user_id=self.user, job_id="a", material={"title": "Cafe_1", "answer": "secret"},
                      created_at=now),
            Textbook(user_id=self.user, session_id="s", title="CAFE 2", status="pending", created_at=now - timedelta(seconds=1)),
            Listening(user_id=self.user, job_id="b", created_at=now - timedelta(seconds=2)),
            Listening(user_id=uuid4(), job_id="x", material={"title": "cafe"}),
            Textbook(user_id=uuid4(), session_id="z", title="Cafe", status="pending", created_at=now),
        ])
        self.db.commit()
        result = library(Response(), self.db)
        self.assertEqual(result.total, 3)
        self.assertEqual([item.title for item in result.items], ["Cafe_1", "CAFE 2", None])
        self.assertNotIn("secret", result.model_dump_json())
        second = library(Response(), self.db, page=2, page_size=1, q=" cafe ")
        self.assertEqual((second.total, second.items[0].type), (2, "documents"))
        for category in ("documents", "audio"):
            result = library(Response(), self.db, category=category, q="cafe")
            self.assertEqual((result.total, result.items[0].type), (1, category))
        self.assertEqual(library(Response(), self.db, q="_").total, 1)
        self.assertEqual(library(Response(), self.db, q="%").total, 0)

    @patch("app.routers.materials.require_user")
    def test_listening_history_is_private(self, auth):
        auth.return_value = self.user
        other = uuid4()
        audio = Listening(user_id=self.user, job_id="mine", status="succeeded", object_key="private.mp3",
                          material={"title": "Lunch", "questions": [{"answer": "B"}], "transcript": "hidden"})
        self.db.add_all([audio, Listening(user_id=other, job_id="other")])
        self.db.commit()

        response = Response()
        history = listening_history(response, self.db).model_dump(mode="json")
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        # 对整个响应做断言，防止以后把签名链接或判分材料带进历史列表。
        self.assertEqual(history, {
            "items": [{"ticket": str(audio.id), "title": "Lunch", "status": "succeeded",
                       "created_at": audio.created_at.isoformat() + "Z"}],
            "total": 1, "page": 1, "page_size": 10,
        })
        auth.return_value = uuid4()
        empty = listening_history(Response(), self.db)
        self.assertEqual((empty.total, empty.items), (0, []))

    @patch("app.routers.materials.require_user")
    def test_listening_history_pagination(self, auth):
        auth.return_value = self.user
        now = now_utc()
        # 中间两条模拟同一批回填的旧记录，恰好分在两页，且插入顺序与预期相反。
        ids = sorted(uuid4() for _ in range(4))
        for ticket, status, seconds in [(ids[1], "running", 0), (ids[2], "failed", 0),
                                        (ids[3], "succeeded", -1), (ids[0], "pending", 1)]:
            self.db.add(Listening(id=ticket, user_id=self.user, job_id=str(ticket), status=status,
                                  created_at=now + timedelta(seconds=seconds)))
        self.db.commit()
        for page, expected in enumerate(([ids[0], ids[2]], [ids[1], ids[3]], []), start=1):
            history = listening_history(Response(), self.db, page=page, page_size=2)
            self.assertEqual((history.total, history.page, history.page_size), (4, page, 2))
            self.assertEqual([item.ticket for item in history.items], expected)
            self.assertTrue(all(item.title is None for item in history.items))

    @patch("app.routers.materials.require_user")
    @patch("app.routers.materials.signed", return_value="https://example.org/signed")
    @patch("app.services.textbooks.archive")
    @patch("app.services.textbooks.upstream")
    def test_listening_private_until_graded(self, api, archive, signed, auth):
        audio = Listening(user_id=self.user, job_id="a", next_poll=now_utc())
        self.db.add(audio)
        self.db.commit()
        api.return_value = dict(id="a", status="succeeded", title="test", audio_url="https://example.org/audio",
                                questions=[dict(question="?", options=["x", "y"], answer="B", lines=[], explanation="ok")],
                                transcript="hidden")
        poll_one(Listening)
        self.db.refresh(audio)
        archive.assert_called_once()
        request = Request({"type": "http", "headers": []})

        def read(answers=None):
            return result(Exercise(ticket=str(audio.id), answers=answers), request, Response(), self.db)

        auth.return_value = uuid4()
        with self.assertRaises(HTTPException) as error:
            read()
        self.assertEqual(error.exception.status_code, 404)
        auth.return_value = self.user
        signed.assert_not_called()
        signed.side_effect = ["play-url", "download-url"]
        public = read()
        self.assertEqual(signed.call_args_list, [
            call(audio.object_key, audio_title="test"),
            call(audio.object_key, audio_title="test", audio_download=True),
        ])
        self.assertEqual(public["audio"], "play-url")
        self.assertEqual(public["audio_download"], "download-url")
        self.assertNotIn("answer", public["questions"][0])
        self.assertNotIn("transcript", public)
        self.assertEqual(read(["B"])["score"], 1)
        self.assertEqual(read(["A"])["score"], 0)
        api.assert_called_once_with("listenings/a")
