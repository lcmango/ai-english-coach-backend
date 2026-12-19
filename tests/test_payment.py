"""只模拟网关网络边界。SQLite 不提供 PostgreSQL 事务咨询锁，竞态以交错响应验证。"""
import hmac
import json
import time
from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.auth import User
from app.models.lesson import LessonBooking, LessonCredit, LessonCreditEvent, LessonSlot
from app.models.payment import LessonPackage, Payment, PurchasedCredit
from app.models.trial import TrialSlot
from app.services import lesson
from app.routers import packages
from app.routers.payment import query_order
from app.schemas.payment import CreatePayment, GatewayOrder, PackageInput
from app.services import pay_gateway, payment
from app.services.auth import now_utc


class PaymentTests(TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        # SQLite 无法创建 PostgreSQL 数组、时间网格和排期排斥约束，仅替换相关表的 DDL。
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE tutors (id TEXT PRIMARY KEY, is_published BOOLEAN, "
                                 "unit_amount INTEGER, purchase_enabled BOOLEAN)")
            conn.exec_driver_sql("CREATE TABLE trial_slots (id TEXT PRIMARY KEY, tutor_id TEXT, "
                                 "starts_at DATETIME, is_open BOOLEAN, meeting_url TEXT)")
            conn.exec_driver_sql("CREATE TABLE tutor_lesson_occupancy (id TEXT PRIMARY KEY, tutor_id TEXT, "
                                 "starts_at DATETIME, ends_at DATETIME, trial_booking_id TEXT, lesson_booking_id TEXT)")
            self.tutor = uuid4()
            conn.exec_driver_sql("INSERT INTO tutors VALUES (?, 1, 10000, 1)", (self.tutor.hex,))
        for model in (User, LessonPackage, Payment, LessonCredit, PurchasedCredit, LessonSlot,
                      LessonBooking, LessonCreditEvent):
            model.__table__.create(engine)
        self.db = Session(engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.user, self.key = uuid4(), uuid4()
        self.package = LessonPackage(tutor_id=self.tutor, amount=89900, quantity=10, subject="正式课十节", is_active=True)
        self.db.add(self.package)
        self.db.add(User(id=self.user, created_at=now_utc()))
        self.db.commit()
        self.settings = Settings(_env_file=None, pay_key="key", pay_notify_secret="secret")
        self.data = CreatePayment(product_id=self.package.id, purchase_id=uuid4(), channel="wechat")
        self.enterContext(patch("app.services.payment.lock"))
        self.enterContext(patch("app.services.lesson.lock"))
        self.gateway = self.enterContext(patch("app.services.pay_gateway.request", side_effect=self.pending))

    def pending(self, settings, path, payload):
        return dict(payload, order_no="B" + payload["out_trade_no"], status="pending",
                    expire_at="2026-12-20T12:00:00Z", code_url="weixin://wxpay/test",
                    pay_url="https://example.com/alipay")

    def create(self, **changes):
        return payment.checkout(self.db, self.settings, self.user, changes.pop("key", self.key),
                                self.data.model_copy(update=changes))

    def notice(self, view, **changes):
        data = dict(event="order.paid", order_no="B" + view.out_trade_no, out_trade_no=view.out_trade_no,
                    trade_no="T" + view.out_trade_no, paid_at="2026-12-20T11:00:00Z",
                    amount=view.amount, channel=view.channel)
        data.update(changes)
        raw = json.dumps(data, indent=2).encode()
        stamp = str(int(time.time()))
        sig = hmac.new(b"secret", stamp.encode() + b"." + raw, "sha256").hexdigest()
        for stale, body in [(stamp, raw + b" "), ("0", raw), ("bad", raw)]:
            with self.assertRaises(HTTPException) as exc:
                pay_gateway.verify_notice(self.settings, stale, sig, body)
            self.assertEqual(exc.exception.status_code, 401)
        return pay_gateway.verify_notice(self.settings, stamp, sig, raw)

    def set_pricing(self, amount, enabled=True):
        self.db.connection().exec_driver_sql("UPDATE tutors SET unit_amount=?, purchase_enabled=?", (amount, enabled))
        self.db.commit()

    def enable_custom(self, quantity=5):
        self.data = CreatePayment(tutor_id=self.tutor, quantity=quantity, purchase_id=uuid4(), channel="wechat")

    def test_no_packages_required(self):
        self.db.delete(self.package)
        self.db.commit()
        self.enable_custom(1)
        self.assertEqual(self.create().amount, 10000)

    def test_selected_package_cannot_override_lower_base_price(self):
        self.package.amount = 110000
        self.db.commit()
        self.assertEqual(self.create().amount, 100000)

    def test_quote_uses_exact_lower_price_only(self):
        self.enable_custom()
        self.db.add_all([
            LessonPackage(tutor_id=self.tutor, subject="五节", quantity=5, amount=48000, is_active=True),
            LessonPackage(tutor_id=self.tutor, subject="旧五节", quantity=5, amount=100, is_active=False),
            LessonPackage(tutor_id=self.tutor, subject="高价包", quantity=6, amount=70000, is_active=True),
            LessonPackage(tutor_id=self.tutor, subject="另一五节", quantity=5, amount=49000, is_active=True),
        ])
        self.db.commit()
        for count, price in [(1, 10000), (3, 30000), (5, 48000), (6, 60000), (10, 89900)]:
            with self.subTest(count=count):
                quote = packages.preview_lessons(self.tutor, self.db, Response(), count)
                self.assertEqual((quote.quantity, quote.amount), (count, price))
                self.assertEqual(quote.matched_product_id is not None, count in (5, 10))
        self.gateway.assert_not_called()
        self.assertIsNone(self.db.scalar(select(Payment)))

    def test_purchase_switch_and_valid_total(self):
        self.set_pricing(10000, False)
        self.assertEqual(packages.public_packages(self.tutor, self.db, Response()), [])
        with self.assertRaises(HTTPException):
            self.create()
        with self.assertRaises(HTTPException) as exc:
            payment.quote_lessons(self.db, self.tutor, 10)
        self.assertEqual(exc.exception.status_code, 404)
        self.enable_custom()
        with self.assertRaises(HTTPException):
            payment.quote_lessons(self.db, uuid4(), 5)
        self.set_pricing(2_147_483_647)
        self.db.commit()
        with self.assertRaises(HTTPException) as exc:
            self.create()
        self.assertEqual(exc.exception.status_code, 422)
        self.gateway.assert_not_called()

    def test_custom_rejects_invalid_inputs(self):
        base = dict(purchase_id=uuid4(), channel="wechat", tutor_id=self.tutor, quantity=3)
        for change in ({"quantity": 0}, {"quantity": 10001}, {"quantity": True}, {"quantity": 1.5},
                       {"quantity": "3"}, {"quantity": None}, {"tutor_id": None},
                       {"product_id": self.package.id}, {"amount": 1}):
            with self.assertRaises(ValidationError):
                CreatePayment(**(base | change))

    def test_custom_retry_grant_and_refund(self):
        self.enable_custom(10)
        view = self.create()
        self.assertEqual((view.tutor_id, view.quantity, view.amount), (self.tutor, 10, 89900))
        self.assertEqual(self.gateway.call_args.args[2]["amount"], 89900)
        self.package.is_active = False
        self.set_pricing(12000)
        self.db.commit()
        self.assertEqual(self.create().amount, 89900)
        for changes in ({"quantity": 9}, {"key": uuid4(), "channel": "alipay"}):
            with self.assertRaises(HTTPException) as exc:
                self.create(**changes)
            self.assertEqual(exc.exception.status_code, 409)
        for _ in range(2):
            payment.reconcile(self.db, view.out_trade_no, self.notice(view))
        self.assertEqual(self.db.get(LessonCredit, self.user).available, 10)
        self.gateway.side_effect = None
        self.gateway.return_value = {"refund": {"status": "success"}}
        payment.refund_payment(self.db, self.settings, view.out_trade_no, self.user, "退款")
        self.assertEqual(self.db.get(LessonCredit, self.user).available, 0)

    def test_custom_non_package_quantity(self):
        self.enable_custom(7)
        view = self.create()
        self.assertEqual((view.amount, view.quantity), (70000, 7))
        self.assertIn("7节", view.subject)
        payment.reconcile(self.db, view.out_trade_no, self.notice(view))
        self.assertEqual(self.db.get(PurchasedCredit, view.out_trade_no).available, 7)

    def test_package_publication_and_checkout(self):
        request = Request({"type": "http", "headers": []})
        data = PackageInput(subject="单节正式课", amount=9900, quantity=1)
        item = packages.create_package(self.tutor, data, self.db, None, request)

        def visible():
            return [p.id for p in packages.public_packages(self.tutor, self.db, Response())]

        self.assertNotIn(item.id, visible())
        data.is_active = True
        packages.update_package(self.tutor, item.id, data, self.db, None, request)
        self.assertIn(item.id, visible())
        view = self.create(product_id=item.id)
        self.assertEqual((view.amount, view.quantity), (9900, 1))
        data.is_active = False
        packages.update_package(self.tutor, item.id, data, self.db, None, request)
        self.assertNotIn(item.id, visible())
        payment.reconcile(self.db, view.out_trade_no, self.notice(view))
        self.assertEqual(self.db.get(LessonCredit, self.user).available, 1)

    def test_server_pricing_and_access(self):
        with self.assertRaises(ValidationError):
            CreatePayment(**self.data.model_dump(), amount=2)
        self.package.is_active = False
        self.db.commit()
        with self.assertRaises(HTTPException) as exc:
            self.create()
        self.assertEqual(exc.exception.status_code, 404)
        self.settings.pay_key = None
        with self.assertRaises(HTTPException) as exc:
            self.create()
        self.assertEqual(exc.exception.status_code, 503)
        self.gateway.assert_not_called()

    def test_timeout_reuses_order(self):
        self.gateway.side_effect = HTTPException(502)
        with self.assertRaises(HTTPException):
            self.create()
        self.db.rollback()
        saved = self.db.scalars(select(Payment)).one()
        self.gateway.side_effect = self.pending
        view = self.create()
        self.assertEqual(view.out_trade_no, saved.out_trade_no)
        self.assertEqual(view.amount, 89900)
        self.assertIsNone(view.pay_url)
        self.assertTrue(view.code_url)
        with self.assertRaises(HTTPException) as exc:
            self.create(channel="alipay")
        self.assertEqual(exc.exception.status_code, 409)
        with self.assertRaises(HTTPException) as exc:
            payment.get_payment(self.db, view.out_trade_no, uuid4())
        self.assertEqual(exc.exception.status_code, 404)

    def test_reject_mismatched_notice(self):
        view = self.create()
        for changes in (dict(amount=2), dict(channel="alipay"), dict(order_no="other")):
            with self.assertRaises(HTTPException):
                payment.reconcile(self.db, view.out_trade_no, self.notice(view, **changes))
            self.db.rollback()
        self.assertEqual(self.db.get(Payment, view.out_trade_no).status, "pending")

    def test_poll_then_replayed_notification(self):
        view = self.create()
        notice = self.notice(view)
        paid = dict(notice.model_dump(), status="paid", expire_at=view.expire_at)
        self.gateway.side_effect = None
        self.gateway.return_value = paid
        with patch("app.services.payment.on_first_payment") as hook:
            with patch("app.routers.payment.require_user", return_value=self.user):
                result = query_order(view.out_trade_no, self.db, self.settings)
            self.assertEqual(result.status, "paid")
            payment.reconcile(self.db, view.out_trade_no, notice)
            stale = GatewayOrder.model_validate({**paid, "status": "pending"})
            row = payment.reconcile(self.db, view.out_trade_no, stale)
            self.assertEqual(row.status, "paid")
            hook.assert_called_once()
        self.assertIsNone(self.create().code_url)

    def test_switch_channel_late_payment_refunded_once(self):
        first, second = self.create(), self.create(key=uuid4(), channel="alipay")
        self.assertTrue(second.pay_url)
        self.assertIsNone(second.code_url)
        closed = GatewayOrder(**self.notice(first).model_dump(), status="closed", expire_at=first.expire_at)
        payment.reconcile(self.db, first.out_trade_no, closed)
        with patch("app.services.payment.on_first_payment") as hook:
            for view in (second, first, first):
                row = payment.reconcile(self.db, view.out_trade_no, self.notice(view))
            hook.assert_called_once()
        self.assertEqual((row.status, row.refund_by), ("refunding", "duplicate"))
        self.gateway.side_effect = None
        self.gateway.return_value = {"refund": {"status": "success"}}
        with patch("app.services.payment.get_engine", return_value=self.db.bind):
            payment.retry_due_refunds(self.settings)
            payment.retry_due_refunds(self.settings)
        row = payment.reconcile(self.db, first.out_trade_no, self.notice(first))
        self.assertEqual(row.status, "refunded")
        self.assertEqual(self.gateway.call_count, 3)

    def test_business_failure_rolls_back_payment(self):
        view = self.create()
        with patch("app.services.payment.on_first_payment", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                payment.reconcile(self.db, view.out_trade_no, self.notice(view))
        self.db.rollback()
        self.assertEqual(self.db.get(Payment, view.out_trade_no).status, "pending")
        row = payment.reconcile(self.db, view.out_trade_no, self.notice(view))
        self.assertEqual(row.status, "paid")

    def test_refund_rejected_stops_retry(self):
        view = self.create()
        number = view.out_trade_no
        payment.reconcile(self.db, number, self.notice(view))
        self.gateway.side_effect = HTTPException(400)
        with self.assertLogs("app.services.payment", level="ERROR"), self.assertRaises(HTTPException):
            payment.refund_payment(self.db, self.settings, number, self.user, "联调")
        row = self.db.get(Payment, number)
        self.assertEqual(row.status, "paid")
        self.assertIsNone(row.refund_next_at)
        self.assertEqual(self.db.get(LessonCredit, self.user).available, 10)
        self.assertEqual(self.db.get(PurchasedCredit, number).available, 10)

    def test_refund_processing_and_unknown_result(self):
        view = self.create()
        number = view.out_trade_no
        payment.reconcile(self.db, number, self.notice(view))
        self.gateway.side_effect = [HTTPException(502), {"refund": {"status": "processing"}},
                                    {"refund": {"status": "success"}}]
        with self.assertRaises(HTTPException):
            payment.refund_payment(self.db, self.settings, number, uuid4(), "联调")
        self.assertEqual(self.db.get(LessonCredit, self.user).available, 0)
        for expected in ("refunding", "refunded"):
            row = self.db.get(Payment, number)
            row.refund_next_at = now_utc() - timedelta(seconds=1)
            self.db.commit()
            self.assertEqual(payment.refund_payment(self.db, self.settings, number).status, expected)
        self.assertEqual(payment.refund_payment(self.db, self.settings, number, self.user).status, "refunded")
        self.assertEqual(self.gateway.call_count, 4)
        self.assertEqual(self.db.get(LessonCredit, self.user).available, 0)

    def test_snapshot_and_teacher_isolation(self):
        view = self.create()
        self.package.amount, self.package.quantity = 19900, 2
        self.db.commit()
        self.assertEqual(self.create().amount, 89900)
        with self.assertRaises(HTTPException):
            self.create(key=uuid4(), channel="alipay")
        for _ in range(2):
            payment.reconcile(self.db, view.out_trade_no, self.notice(view))
        credit = self.db.get(LessonCredit, self.user)
        self.assertEqual(credit.available, 10)
        other = uuid4()
        with self.assertRaises(lesson.LessonError):
            lesson.choose_batch(self.db, credit, other)
        lesson.grant_credit(self.db, self.user, 1, "gift", "admin")
        self.assertIsNone(lesson.choose_batch(self.db, credit, other))
        self.assertEqual(lesson.choose_batch(self.db, credit, self.tutor).number, view.out_trade_no)

    def test_booking_cancel_settle_and_refund_guard(self):
        view = self.create()
        number = view.out_trade_no
        payment.reconcile(self.db, number, self.notice(view))
        now = now_utc().replace(tzinfo=None, minute=0, second=0, microsecond=0)
        first = TrialSlot(tutor_id=self.tutor, starts_at=now + timedelta(days=2), is_open=True)
        self.db.add_all([first, TrialSlot(tutor_id=self.tutor, starts_at=first.starts_at + timedelta(minutes=30),
                                         is_open=True)])
        self.db.commit()
        with patch("app.services.lesson.now_utc", return_value=now) as clock:
            for action in ("student_cancelled", "completed"):
                booking, _, _ = lesson.reserve(self.db, self.user, first.id, uuid4())
                self.db.commit()
                self.assertEqual(booking.payment_no, number)
                batch = self.db.get(PurchasedCredit, number)
                self.assertEqual((batch.available, batch.frozen), (9, 1))
                with self.assertRaises(HTTPException):
                    payment.refund_payment(self.db, self.settings, number, self.user, "退款")
                self.db.rollback()
                if action == "completed":
                    clock.return_value = now + timedelta(days=3)
                lesson.resolve(self.db, booking.id, self.user, action, "student")
                self.db.commit()
                self.assertEqual(batch.frozen, 0)
                self.assertEqual(batch.available, 10 if action == "student_cancelled" else 9)
        self.assertEqual(batch.consumed, 1)
        with self.assertRaises(HTTPException):
            payment.refund_payment(self.db, self.settings, number, self.user, "退款")
        self.assertEqual(self.gateway.call_count, 1)


class GatewayTests(TestCase):
    def setUp(self):
        self.settings = Settings(_env_file=None, pay_key="key")

    def test_gateway_does_not_follow_redirects(self):
        with patch("app.services.pay_gateway.HTTPSConnection") as connection:
            connection.return_value.getresponse.return_value.status = 302
            with self.assertRaises(HTTPException):
                pay_gateway.request(self.settings, "/P123")
            connection.return_value.request.assert_called_once_with(
                "GET", "/pay/external/orders/P123", None, {"X-Pay-Key": "key", "Content-Type": "application/json"},
            )
