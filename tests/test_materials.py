"""只用模拟上游和内存数据库，不产生生成费用，也不访问真实存储。"""
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.textbook import Listening, Textbook
from app.routers.materials import Exercise, result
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
        public = read()
        self.assertNotIn("answer", public["questions"][0])
        self.assertNotIn("transcript", public)
        self.assertEqual(read(["B"])["score"], 1)
        self.assertEqual(read(["A"])["score"], 0)
        api.assert_called_once_with("listenings/a")
