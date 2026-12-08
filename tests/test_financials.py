"""SU Financials: the figures, order shipping, CSV export, the seed script, the SU nav and the page."""
import contextlib
import csv
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ANJS_CATALOG", "sample")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from gui import auth, chat_actions, data, financials, llm, reports  # noqa: E402
from gui.checkout import ReceiptOrder, money, quote  # noqa: E402
from gui.data import User  # noqa: E402
from gui.pages.chat import ChatPage  # noqa: E402
from gui.pages.financials import FinancialsPage, MonthlyChart  # noqa: E402
from gui.session import Session  # noqa: E402
from gui.shell import GUEST_TABS, SU_TABS, USER_TABS, AppShell  # noqa: E402
from gui.store import STATUS_FLOW, STATUS_PROGRESS, Store  # noqa: E402
from gui.tax import tax_for_zip  # noqa: E402
from gui.theme import build_qss, theme  # noqa: E402

app = QApplication.instance() or QApplication([])

_spec = importlib.util.spec_from_file_location("seed_demo_data", ROOT / "scripts" / "seed_demo_data.py")
seed_demo_data = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed_demo_data)

TODAY = date(2026, 12, 7)
SU = User("Sam Super", "sam@example.com", "SU")
RC = User("Rita Reader", "rita@example.com", "RC")


def make_store(folder: str) -> Store:
    store = Store(Path(folder) / "store.json")
    for name, email, role in (("Sam Super", "sam@example.com", "SU"), ("Rita Reader", "rita@example.com", "RC")):
        auth.register(store, name, email, "password123")
        store.set_role(email, role)
    return store


def put_order(store: Store, number: int, placed: str, total: float, *, email: str | None = "rita@example.com",
              grand: float | None = None, status: str = "processing", books=(1,), discount: float = 0.0,
              tax: float | None = None, contact: str = "guest@example.com") -> None:
    order = {
        "number": number, "placed": placed, "status": status, "progress": STATUS_PROGRESS.get(status, 0.15),
        "book_ids": list(books), "total": total, "discount_amount": discount,
    }
    if grand is not None:
        order.update({"grand_total": grand, "tax_amount": tax or 0.0, "subtotal": total + discount,
                      "billing_address": {"zip": "10001"}})

    def add(d: dict) -> None:
        if email is None:
            d["guest_orders"].append({**order, "guest": True, "contact_email": contact})
        else:
            d["orders"].setdefault(email, []).append(order)
        d["next_order"] = max(d["next_order"], number + 1)

    store.update(add)


class Sandbox(unittest.TestCase):
    def setUp(self):
        fast = mock.patch.object(auth, "_ITERATIONS", 1000)  # password hashing is slow, and the demo data has many users
        fast.start()
        self.addCleanup(fast.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.store = make_store(self.folder)


class SmallShop(Sandbox):
    """A few hand-made orders with known figures (today is 2026-12-07)."""

    def setUp(self):
        super().setUp()
        put_order(self.store, 1001, "2026-10-05", 20.0, grand=21.0, tax=1.0, status="delivered")
        put_order(self.store, 1002, "2026-11-10", 30.0, grand=32.0, tax=2.0, status="shipped", books=(1, 2))
        put_order(self.store, 1003, "2026-11-20", 10.0, grand=10.0, status="ready to ship", email=None)  # guest
        put_order(self.store, 1004, "2026-12-02", 50.0, grand=54.0, tax=4.0, discount=5.0)
        put_order(self.store, 1005, "2026-12-03", 15.0)  # an older order saved before tax existed


class MathTests(SmallShop):
    def test_monthly_buckets_include_empty_months(self):
        months = financials.overview(self.store, SU, TODAY)["months"]
        self.assertEqual(len(months), 12)
        self.assertEqual([m["month"] for m in months][0], "2026-01")
        self.assertEqual(months[-1]["month"], "2026-12")
        by = {m["month"]: m for m in months}
        self.assertEqual(by["2026-03"]["orders"], 0)  # empty months are there
        self.assertEqual(by["2026-03"]["revenue"], 0.0)
        self.assertEqual(by["2026-10"]["revenue"], 21.0)
        self.assertEqual(by["2026-11"]["revenue"], 42.0)
        self.assertEqual(by["2026-12"]["revenue"], 69.0)  # 54 + 15 (no grand_total: falls back to total)

    def test_month_over_month(self):
        by = {m["month"]: m for m in financials.overview(self.store, SU, TODAY)["months"]}
        self.assertEqual(by["2026-11"]["change"], 21.0)
        self.assertEqual(by["2026-11"]["change_pct"], 100.0)
        self.assertEqual(by["2026-12"]["change_pct"], 64.3)  # (69 - 42) / 42
        self.assertIsNone(by["2026-10"]["change_pct"])  # nothing in September to compare with
        self.assertEqual(by["2026-09"]["change"], 0.0)

    def test_kpis(self):
        o = financials.overview(self.store, SU, TODAY)
        self.assertEqual(o["total_revenue"], 21 + 32 + 10 + 54 + 15)
        self.assertEqual(o["orders"], 5)
        self.assertEqual(o["average_order_value"], 26.4)
        self.assertEqual(o["tax_collected"], 7.0)
        self.assertEqual(o["discounts_given"], 5.0)
        self.assertEqual(o["this_month"], 69.0)
        self.assertEqual(o["last_month"], 42.0)
        self.assertEqual(o["month_change_pct"], 64.3)

    def test_guest_vs_member_share(self):
        o = financials.overview(self.store, SU, TODAY)
        self.assertEqual((o["guest_orders"], o["member_orders"]), (1, 4))
        self.assertEqual(o["guest_revenue"], 10.0)
        self.assertEqual(o["guest_share_pct"], 7.6)  # 10 / 132
        self.assertAlmostEqual(o["guest_share_pct"] + o["member_share_pct"], 100.0, places=1)

    def test_monthly_summary_spans_first_order_to_now(self):
        rows = financials.monthly_summary(self.store, SU, TODAY)
        self.assertEqual([r["month"] for r in rows], ["2026-10", "2026-11", "2026-12"])
        self.assertAlmostEqual(sum(r["revenue"] for r in rows), financials.overview(self.store, SU, TODAY)["total_revenue"])

    def test_top_books_and_categories(self):
        o = financials.overview(self.store, SU, TODAY)
        self.assertTrue(o["top_books"])
        self.assertTrue(o["top_categories"])
        self.assertAlmostEqual(sum(b["revenue"] for b in reports.top_books(self.store.all_orders(), 99)),
                               sum(x["total"] for x in self.store.all_orders()), places=1)

    def test_no_orders(self):
        empty = make_store(tempfile.mkdtemp())
        o = financials.overview(empty, SU, TODAY)
        self.assertEqual((o["orders"], o["total_revenue"], o["average_order_value"]), (0, 0.0, 0.0))
        self.assertEqual(len(o["months"]), 12)
        self.assertEqual(financials.insights(empty, SU, TODAY)[0]["title"], "No orders yet")

    def test_rule_based_insights(self):
        titles = [i["title"] for i in financials.insights(self.store, SU, TODAY)]
        for expected in ("Best month", "Slowest month", "Average order value", "VIP customers",
                         "Guest conversion", "Orders ready to ship"):
            self.assertIn(expected, titles)

    def test_ai_report_has_no_personal_data(self):
        text = json.dumps(financials.ai_report(self.store, SU, TODAY))
        for private in ("rita@example.com", "guest@example.com", "Rita Reader"):
            self.assertNotIn(private, text)
        self.assertIn("monthly_revenue", text)
        prompt = json.dumps(financials.ai_messages(financials.ai_report(self.store, SU, TODAY)))
        self.assertNotIn("rita@example.com", prompt)


class PermissionTests(SmallShop):
    def calls(self):
        s = self.store
        return [
            lambda a: financials.overview(s, a),
            lambda a: financials.monthly_summary(s, a),
            lambda a: financials.order_rows(s, a),
            lambda a: financials.status_counts(s, a),
            lambda a: financials.advance_orders(s, a, [1001]),
            lambda a: financials.insights(s, a),
            lambda a: financials.ai_report(s, a),
            lambda a: financials.order_csv_rows(s, a),
            lambda a: financials.monthly_csv_rows(s, a),
            lambda a: financials.write_orders_csv(s, a, Path(self.folder) / "x.csv"),
            lambda a: financials.export_all(s, a, self.folder),
            lambda a: list(financials.stream_ai_insights(s, a)),
        ]

    def test_only_an_su_may_call(self):
        impostor = User("Rita Reader", "rita@example.com", "SU")  # claims SU, but the store says RC
        for actor in (None, RC, User("", "", "VS"), User("Nobody", "nobody@example.com", "SU"), impostor):
            for call in self.calls():
                with self.subTest(actor=actor):
                    with self.assertRaises(PermissionError):
                        call(actor)

    def test_suspended_su_is_refused(self):
        self.store.update_user("sam@example.com", lambda r: r.__setitem__("suspended", True))
        with self.assertRaises(PermissionError):
            financials.overview(self.store, SU)

    def test_su_is_allowed(self):
        financials.overview(self.store, SU, TODAY)
        self.assertFalse((Path(self.folder) / "x.csv").exists())


class StatusTests(SmallShop):
    def test_flow_and_progress_for_member_and_guest(self):
        member, guest = 1004, 1003  # processing member order; guest order that is ready to ship
        self.assertEqual(financials.advance_orders(self.store, SU, [member, guest]), [member, guest])
        orders = {o["number"]: o for o in self.store.all_orders()}
        self.assertEqual((orders[member]["status"], orders[member]["progress"]), ("ready to ship", 0.45))
        self.assertEqual((orders[guest]["status"], orders[guest]["progress"]), ("shipped", 0.75))
        financials.advance_orders(self.store, SU, [member, guest])
        orders = {o["number"]: o for o in self.store.all_orders()}
        self.assertEqual((orders[member]["status"], orders[member]["progress"]), ("shipped", 0.75))
        self.assertEqual((orders[guest]["status"], orders[guest]["progress"]), ("delivered", 1.0))
        # delivered is the end: nothing more to do
        self.assertEqual(financials.advance_orders(self.store, SU, [guest]), [])

    def test_customer_tracking_follows(self):
        financials.advance_orders(self.store, SU, [1004])
        record = next(o for o in self.store.orders_for("rita@example.com") if o["number"] == 1004)
        order = ReceiptOrder.from_record(record)
        self.assertEqual((order.status, order.progress, order.active), ("ready to ship", 0.45, True))
        financials.advance_orders(self.store, SU, [1004], to="delivered")
        record = next(o for o in self.store.orders_for("rita@example.com") if o["number"] == 1004)
        self.assertFalse(ReceiptOrder.from_record(record).active)

    def test_jump_never_goes_backwards_and_unknown_is_ignored(self):
        self.assertEqual(financials.advance_orders(self.store, SU, [1002], to="processing"), [])  # was shipped
        self.assertEqual(financials.advance_orders(self.store, SU, [999999]), [])
        with self.assertRaises(ValueError):
            financials.advance_orders(self.store, SU, [1004], to="lost")

    def test_unknown_old_status_counts_as_processing(self):
        self.store.update(lambda d: d["orders"]["rita@example.com"][0].__setitem__("status", "placed"))
        counts = financials.status_counts(self.store, SU)
        self.assertEqual(counts["processing"], 3)  # 1004, 1005 and the "placed" one
        self.assertEqual(financials.advance_orders(self.store, SU, [1001]), [1001])
        self.assertEqual(self.store.orders_for("rita@example.com")[0]["status"], "ready to ship")

    def test_counts_and_rows(self):
        self.assertEqual(financials.status_counts(self.store, SU),
                         {"processing": 2, "ready to ship": 1, "shipped": 1, "delivered": 1})
        rows = financials.order_rows(self.store, SU)
        self.assertEqual([r["number"] for r in rows], [1005, 1004, 1003, 1002, 1001])  # newest first
        self.assertEqual([r["number"] for r in financials.order_rows(self.store, SU, "shipped")], [1002])
        guest = next(r for r in rows if r["number"] == 1003)
        self.assertEqual(guest["customer"], "Guest guest@example.com")
        member = next(r for r in rows if r["number"] == 1001)
        self.assertEqual(member["customer"], "Rita Reader (rita@example.com)")
        self.assertEqual(member["total"], 21.0)

    def test_next_status(self):
        self.assertEqual([financials.next_status(s) for s in STATUS_FLOW], ["ready to ship", "shipped", "delivered", None])

    def test_new_orders_start_at_processing(self):
        order = self.store.add_order("rita@example.com", [1])
        self.assertEqual((order["status"], order["progress"]), ("processing", STATUS_PROGRESS["processing"]))


class CsvTests(SmallShop):
    def read(self, path):
        raw = Path(path).read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "needs a UTF-8 byte-order mark for Excel")
        with open(path, newline="", encoding="utf-8-sig") as handle:
            return list(csv.reader(handle))

    def test_orders_csv(self):
        path = financials.write_orders_csv(self.store, SU, Path(self.folder) / "orders.csv")
        rows = self.read(path)
        self.assertEqual(rows[0], financials.ORDER_COLUMNS)
        self.assertEqual(rows[0], ["order_number", "date", "month", "customer_type", "customer", "status", "item_count",
                                   "book_titles", "subtotal", "discount", "tax", "total", "billing_zip"])
        self.assertEqual(len(rows), 6)
        by = {r[0]: dict(zip(rows[0], r)) for r in rows[1:]}
        self.assertEqual(by["1004"]["date"], "2026-12-02")
        self.assertEqual(by["1004"]["month"], "2026-12")
        self.assertEqual(by["1004"]["subtotal"], "55.00")
        self.assertEqual(by["1004"]["discount"], "5.00")
        self.assertEqual(by["1004"]["tax"], "4.00")
        self.assertEqual(by["1004"]["total"], "54.00")
        self.assertEqual(by["1004"]["billing_zip"], "10001")
        self.assertEqual(by["1003"]["customer_type"], "guest")
        self.assertEqual(by["1002"]["item_count"], "2")
        self.assertEqual(by["1002"]["book_titles"], f"{data.book_by_id(1).title}; {data.book_by_id(2).title}")
        self.assertEqual(by["1005"]["total"], "15.00")  # an order without tax details
        for row in rows[1:]:
            for value in row[8:12]:
                self.assertNotIn("$", value)
                float(value)

    def test_monthly_csv(self):
        rows = self.read(financials.write_monthly_csv(self.store, SU, Path(self.folder) / "m.csv", TODAY))
        self.assertEqual(rows[0], ["month", "orders", "revenue", "change_vs_previous", "change_pct"])
        self.assertEqual(rows[1], ["2026-10", "1", "21.00", "21.00", ""])
        self.assertEqual(rows[3], ["2026-12", "2", "69.00", "27.00", "64.3"])
        self.assertNotIn("'", "".join(r[3] + r[4] for r in rows[1:]))  # negative numbers are not "escaped"

    def test_negative_change_is_a_plain_number(self):
        put_order(self.store, 1100, "2027-01-04", 1.0, grand=1.0)
        rows = financials.monthly_csv_rows(self.store, SU, date(2027, 1, 20))
        self.assertEqual(rows[-1][3], "-68.00")
        self.assertEqual(rows[-1][4], "-98.6")

    def test_formula_injection_is_defused(self):
        for bad in ("=1+1", "+1", "-1", "@SUM(A1)", "\tx", "\rx"):
            self.assertEqual(financials.csv_safe(bad), "'" + bad)
        self.assertEqual(financials.csv_safe("Dune"), "Dune")
        self.assertEqual(financials.csv_safe(None), "")
        put_order(self.store, 1200, "2026-12-05", 9.0, grand=9.0, email=None, contact="=HYPERLINK(\"http://x\")@example.com")
        rows = financials.order_csv_rows(self.store, SU)
        cell = next(r for r in rows if r[0] == "1200")[4]
        self.assertTrue(cell.startswith("'="), cell)
        self.assertFalse(any(c.startswith("=") for r in rows for c in r))

    def test_export_all_and_reconciliation(self):
        paths = financials.export_all(self.store, SU, Path(self.folder) / "out", TODAY)
        self.assertEqual([p.name for p in paths], ["orders.csv", "monthly_summary.csv"])
        orders = self.read(paths[0])[1:]
        monthly = self.read(paths[1])[1:]
        total = financials.overview(self.store, SU, TODAY)["total_revenue"]
        self.assertAlmostEqual(sum(float(r[11]) for r in orders), total, places=2)
        self.assertAlmostEqual(sum(float(r[2]) for r in monthly), total, places=2)
        self.assertEqual(sum(int(r[1]) for r in monthly), len(orders))


class SeedTests(Sandbox):
    def seed(self, **kw):
        return seed_demo_data.seed(self.store, today=TODAY, **kw)

    def test_creates_and_tags_everything(self):
        summary = self.seed()
        self.assertTrue(25 <= summary["customers"] <= 40)
        self.assertTrue(300 <= summary["member_orders"] + summary["guest_orders"] <= 500)
        self.assertGreater(summary["guest_orders"], 0)
        self.assertGreater(summary["vip"], 0)
        users = [u for u in self.store.list_users() if u.get("demo")]
        self.assertEqual(len(users), summary["customers"])
        self.assertTrue(all(u["email"].endswith("@example.com") for u in users))
        self.assertEqual({u["role"] for u in users}, {"RC", "VC"})
        self.assertFalse(self.store.get_user("sam@example.com").get("demo"))  # real accounts are untouched
        orders = self.store.all_orders()
        self.assertTrue(all(o.get("demo") for o in orders))
        self.assertTrue(all(r.get("demo") for b in self.store.review_book_ids() for r in self.store.get_reviews(b)))
        # the shared password works through the app's own sign-in
        self.assertIsNotNone(auth.authenticate_password(self.store, users[0]["email"], seed_demo_data.DEMO_PASSWORD))
        # a year of orders, none in the future
        placed = sorted(o["placed"] for o in orders)
        self.assertGreaterEqual(placed[0], "2026-01-01")
        self.assertLessEqual(placed[-1], TODAY.isoformat())

    def test_totals_match_quote(self):
        self.seed()
        for order in self.store.all_orders():
            books = [data.book_by_id(i) for i in order["book_ids"]]
            zip_code = order["billing_address"]["zip"]
            discounted = order["discount_amount"] > 0
            self.assertFalse(discounted and order["guest"])
            expected = quote(books, "VC" if discounted else "RC", zip_code)
            self.assertEqual(order["subtotal"], float(expected.subtotal))
            self.assertEqual(order["total"], float(expected.taxable) if discounted else float(expected.taxable))
            self.assertEqual(order["tax_amount"], float(expected.tax_amount))
            self.assertEqual(order["grand_total"], float(expected.grand_total))
            self.assertEqual(Decimal(str(order["grand_total"])), money(order["total"] + order["tax_amount"]))

    def test_taxes_cover_taxed_and_untaxed_zips(self):
        self.seed()
        zips = {o["billing_address"]["zip"] for o in self.store.all_orders()}
        rates = {tax_for_zip(z).rate for z in zips}
        self.assertIn(None, rates)
        self.assertTrue(any(r is not None for r in rates))

    def test_statuses_follow_age(self):
        self.seed()
        orders = self.store.all_orders()
        for o in orders:
            age = (TODAY - date.fromisoformat(o["placed"])).days
            self.assertIn(o["status"], STATUS_FLOW)
            self.assertEqual(o["progress"], STATUS_PROGRESS[o["status"]])
            if age > 21:
                self.assertEqual(o["status"], "delivered")
        counts = reports.status_counts(orders)
        for status in ("processing", "ready to ship", "shipped", "delivered"):
            self.assertGreater(counts.get(status, 0), 0, status)

    def test_customer_side_stays_consistent(self):
        self.seed()
        for user in self.store.list_users():
            if not user.get("demo"):
                continue
            mine = self.store.orders_for(user["email"])
            self.assertEqual(user["purchase_count"], len(mine))
            self.assertAlmostEqual(user["total_spent"], sum(o["total"] for o in mine), places=1)
            self.assertEqual(user["role"] == "VC", user["purchase_count"] > 3 or user["total_spent"] > 200)
            for record in mine:
                ReceiptOrder.from_record(record)  # what the Orders tab builds
            self.assertEqual(user["purchase_count"] > 0, bool(mine))

    def test_orders_page_and_session_work_for_a_demo_customer(self):
        self.seed()
        email = next(u["email"] for u in self.store.list_users() if u.get("demo") and u["role"] == "VC")
        session = Session(self.store)
        session.sign_in(User("Demo", email, "VC"))
        self.assertTrue(session.orders)
        self.assertTrue(session.purchases)
        from gui.pages.orders import OrdersPage
        page = OrdersPage(session)
        page.refresh()

    def test_report_with_demo_data(self):
        self.seed()
        report = self.store.financial_summary()
        self.assertEqual(report["total_orders"], len(self.store.all_orders()))
        self.assertTrue(report["top_selling_books"])
        from gui.reviews import ReviewService  # the To-Order and No-Order lists come out of the demo reviews
        service = ReviewService(self.store)
        self.assertTrue(service.to_order_books())
        self.assertTrue(service.no_order_books())

    def test_refuses_to_run_twice(self):
        self.seed()
        before = json.dumps(self.store.all_orders(), sort_keys=True)
        with self.assertRaises(RuntimeError):
            self.seed()
        self.assertEqual(json.dumps(self.store.all_orders(), sort_keys=True), before)

    def test_remove_restores_the_store(self):
        self.store.add_order("rita@example.com", [1, 2])
        self.store.add_review(1, {"author_name": "Rita", "author_email": "rita@example.com", "stars": 4, "comment": "ok"})
        before = json.loads(self.store.path.read_text(encoding="utf-8"))
        self.seed()
        self.assertNotEqual(json.loads(self.store.path.read_text(encoding="utf-8")), before)
        done = seed_demo_data.remove(self.store)
        self.assertGreater(done["customers"], 0)
        self.assertEqual(json.loads(self.store.path.read_text(encoding="utf-8")), before)
        seed_demo_data.seed(self.store, today=TODAY)  # and it can be added again

    def test_remove_leaves_real_orders_made_in_between(self):
        # Customers pay from their balance; going below $0 suspends the account.
        self.store.update_user("rita@example.com", lambda u: u.update(balance=500.0))
        self.seed()
        real = self.store.add_order("rita@example.com", [3])
        seed_demo_data.remove(self.store)
        self.assertEqual([o["number"] for o in self.store.all_orders()], [real["number"]])
        self.assertEqual(self.store.add_order("rita@example.com", [1])["number"], real["number"] + 1)

    def test_main_backs_up_and_reports(self):
        path = self.store.path
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(seed_demo_data.main(["--store", str(path)]), 0)
            self.assertEqual(seed_demo_data.main(["--store", str(path)]), 1)  # already seeded
        self.assertIn(seed_demo_data.DEMO_PASSWORD, out.getvalue())
        self.assertTrue(list(path.parent.glob("store.json.bak-*")))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(seed_demo_data.main(["--remove", "--store", str(path)]), 0)
        self.assertEqual(self.store.all_orders(), [])

    def test_never_touches_the_default_store_when_a_path_is_given(self):
        with mock.patch.object(seed_demo_data, "default_path", side_effect=AssertionError("used the default store")):
            with contextlib.redirect_stdout(io.StringIO()):
                seed_demo_data.main(["--store", str(self.store.path)])

    def test_reconciles_three_ways(self):
        self.seed()
        total = financials.overview(self.store, SU, TODAY)["total_revenue"]
        monthly = financials.monthly_summary(self.store, SU, TODAY)
        paths = financials.export_all(self.store, SU, Path(self.folder) / "csv", TODAY)
        with open(paths[0], newline="", encoding="utf-8-sig") as handle:
            from_orders = sum(float(r["total"]) for r in csv.DictReader(handle))
        with open(paths[1], newline="", encoding="utf-8-sig") as handle:
            from_months = sum(float(r["revenue"]) for r in csv.DictReader(handle))
        chart = sum(m["revenue"] for m in financials.overview(self.store, SU, TODAY)["months"])
        self.assertAlmostEqual(sum(m["revenue"] for m in monthly), total, places=1)
        self.assertAlmostEqual(from_orders, total, places=1)
        self.assertAlmostEqual(from_months, total, places=1)
        self.assertAlmostEqual(chart, total, places=1)  # everything is inside the last 12 months


class AskReportTests(SmallShop):
    def test_richer_report_keeps_old_keys(self):
        report = self.store.financial_summary()
        for key in ("total_orders", "guest_orders", "total_sales", "total_discounts", "total_tax", "books_sold",
                    "orders_by_day", "top_selling_books", "vip_customers", "registered_customers"):
            self.assertIn(key, report)
        self.assertEqual(report["guest_orders"], 1)
        self.assertEqual(report["total_sales"], 125.0)
        for key in ("monthly_revenue", "month_over_month_pct", "status_counts", "top_books_by_revenue",
                    "top_categories_by_revenue", "guest_vs_member", "total_revenue_with_tax", "this_month", "last_month"):
            self.assertIn(key, report)
        self.assertEqual(len(report["monthly_revenue"]), 12)
        self.assertEqual(report["guest_vs_member"]["guest"]["orders"], 1)
        self.assertEqual(report["total_revenue_with_tax"], 132.0)
        self.assertEqual(report["status_counts"]["shipped"], 1)

    def test_prompt_and_answer_still_work(self):
        report = self.store.financial_summary()
        prompt = llm.system_prompt(data.BOOKS, role="SU", financial_summary=report)
        self.assertIn("Bookstore financial report:", prompt)
        self.assertIn("monthly_revenue", prompt)
        self.assertIn("Super-users don't shop", prompt)
        self.assertNotIn("[[add_to_cart", prompt)
        self.assertNotIn("Cart actions:", prompt)
        self.assertIn("[[suggest", llm.system_prompt(data.BOOKS, role="RC"))
        self.assertIn("$125.00", llm.financial_answer("What was total revenue?", "SU", report))

    def test_prompt_keeps_only_recent_days(self):
        report = {"orders_by_day": {f"2026-01-{d:02d}": 1 for d in range(1, 29)} | {f"2026-02-{d:02d}": 1 for d in range(1, 29)}}
        trimmed = reports.prompt_report(report)
        self.assertEqual(len(trimmed["orders_by_day"]), reports.PROMPT_DAYS)
        self.assertEqual(len(report["orders_by_day"]), 56)  # the original is untouched
        self.assertLess(len(json.dumps(trimmed)), len(json.dumps(report)))


class NoShoppingForSuTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: theme.set_theme("dark"))
        self.session = Session(self.store)
        self.shell = AppShell(self.session)

    def sign_in(self, user):
        self.session.sign_in(user)

    def test_su_nav(self):
        self.sign_in(SU)
        keys = self.shell.nav.keys()
        self.assertEqual(keys, ["home", "search", "ask", "financials", "addbook", "account"])
        self.assertEqual([k for k, _l, _i in SU_TABS], keys)
        self.assertNotIn("cart", keys)
        self.assertNotIn("orders", keys)

    def test_other_roles_are_unchanged(self):
        self.assertEqual(self.shell.nav.keys(), [k for k, _l, _i in GUEST_TABS])
        for role in ("RC", "VC"):
            self.sign_in(User("Rita Reader", "rita@example.com", role))
            self.assertEqual(self.shell.nav.keys(), ["home", "search", "ask", "cart", "orders", "account"])
        self.assertEqual(self.shell.nav.keys(), [k for k, _l, _i in USER_TABS])
        self.assertNotIn("financials", self.shell.nav.keys())

    def test_show_tab_refuses_cart_and_orders_for_su(self):
        self.sign_in(SU)
        self.shell.show_tab("home")
        for tab in ("cart", "orders"):
            self.shell.show_tab(tab)
            self.assertEqual(self.shell.current_tab(), "home")
        self.shell.show_tab("financials")
        self.assertEqual(self.shell.current_tab(), "financials")
        self.shell.show_orders("tracking")
        self.assertNotEqual(self.shell.current_tab(), "orders")

    def test_financials_is_su_only(self):
        for user in (None, RC):
            if user:
                self.sign_in(user)
            self.shell.show_tab("financials")
            self.assertNotEqual(self.shell.current_tab(), "financials")

    def test_su_in_the_cart_tab_is_sent_home_when_signing_in(self):
        self.sign_in(RC)
        self.shell.show_tab("cart")
        self.sign_in(SU)  # e.g. the account changed role
        self.assertEqual(self.shell.current_tab(), "home")

    def test_session_refuses_cart_and_checkout(self):
        self.sign_in(SU)
        with self.assertRaises(PermissionError):
            self.session.add_to_cart(data.BOOKS[0])
        self.assertEqual(self.session.cart, [])
        with self.assertRaises(PermissionError):
            self.session.checkout(contact_email="x@example.com")
        self.assertEqual(self.store.all_orders(), [])
        self.assertFalse(self.session.can_shop)

    def test_customers_and_guests_can_still_shop(self):
        self.session.add_to_cart(data.BOOKS[0])  # a guest
        self.assertEqual(len(self.session.cart), 1)
        self.sign_in(RC)
        self.session.add_to_cart(data.BOOKS[1])
        self.assertIsNotNone(self.session.checkout())

    def test_a_guest_cart_does_not_follow_an_su_in(self):
        self.session.add_to_cart(data.BOOKS[0])
        self.sign_in(SU)
        self.assertEqual(self.session.cart, [])

    def add_buttons(self, widget):
        return [b for b in widget.findChildren(QPushButton) if b.text().strip() == "Add to cart"]

    def test_home_and_book_page_hide_shopping_for_su(self):
        self.sign_in(RC)
        self.assertTrue(self.add_buttons(self.shell.home))
        self.assertFalse(self.shell.home.cart_btn.isHidden())
        self.sign_in(SU)
        self.assertFalse(self.add_buttons(self.shell.home))
        self.assertTrue(self.shell.home.cart_btn.isHidden())
        self.assertTrue(self.shell.home.order_card.isHidden())
        self.shell.show_book(data.BOOKS[0])
        self.assertTrue(self.shell.book.add_btn.isHidden())
        self.shell.book._add_to_cart()  # even if it were triggered, nothing happens
        self.assertEqual(self.session.cart, [])
        self.sign_out_and_check_guest()

    def sign_out_and_check_guest(self):
        self.session.sign_out()
        self.assertTrue(self.add_buttons(self.shell.home))
        self.assertFalse(self.shell.home.cart_btn.isHidden())

    def test_su_with_active_orders_sees_no_tracker(self):
        self.store.add_order("sam@example.com", [1])  # e.g. an account that shopped before becoming an SU
        self.sign_in(SU)
        self.assertTrue(self.shell.home.order_card.isHidden())

    def test_chat_refuses_cart_actions_for_su(self):
        self.sign_in(SU)
        reply, books = chat_actions.offer_requests(self.session, chat_actions.explicit_add_request(
            f"add {data.BOOKS[0].title} to my cart", data.BOOKS))
        self.assertEqual((reply, books), (chat_actions.SU_REFUSAL, []))
        self.assertEqual(self.session.cart, [])

    def test_chat_page_refuses_for_su_but_not_rc(self):
        self.sign_in(SU)
        chat = ChatPage(self.session)
        chat.send(f"add {data.BOOKS[0].title} to my cart")
        self.assertEqual(self.session.cart, [])
        self.assertEqual(chat._history[-1]["content"], chat_actions.SU_REFUSAL)
        self.assertFalse(chat.busy)
        self.sign_in(RC)
        chat.reset()
        chat.send(f"add {data.BOOKS[0].title} to my cart")
        self.assertEqual(self.session.cart, [])  # the chat never adds; a button does
        bubble = chat.messages.itemAt(chat.messages.count() - 1).widget()
        self.assertEqual(len(bubble.findChildren(QPushButton)), 2)  # Add to cart + View book

    def test_models_cart_marker_is_refused_for_su(self):
        self.sign_in(SU)
        chat = ChatPage(self.session)
        text, books = chat._finish_reply(f"Sure! [[suggest: {data.BOOKS[0].id}]]", with_books=True)
        self.assertEqual(books, [])  # no buttons for a super-user
        self.assertNotIn("[[", text)
        self.assertEqual(self.session.cart, [])


class PageTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: (theme.set_theme("dark"), app.setStyleSheet("")))
        seed_demo_data.seed(self.store, today=date.today())
        self.session = Session(self.store)
        self.session.sign_in(SU)
        theme.set_theme("dark")
        app.setStyleSheet(build_qss(theme.palette))
        self.page = FinancialsPage(self.session)
        self.page.resize(430, 900)
        self.page.show()
        self.page.refresh()

    def wait_for(self, condition, seconds=5):
        end = time.time() + seconds
        while time.time() < end and not condition():
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_overview_builds_with_seeded_data(self):
        self.page.show_view("overview")
        o = self.page.last_overview
        self.assertEqual(len(self.page.tiles._widgets), 8)
        self.assertEqual(len(self.page.chart._months), 12)
        self.assertEqual(len(self.page.tops._widgets), 2)
        self.assertEqual(self.page.tiles.columns, 2)  # phone width
        self.page.resize(1100, 900)
        app.processEvents()
        self.assertEqual(self.page.tiles.columns, 4)
        self.assertEqual(o["orders"], len(self.store.all_orders()))

    def test_chart_matches_the_data_and_has_tooltips(self):
        chart = self.page.chart
        months = financials.overview(self.store, SU)["months"]
        self.assertEqual([m["revenue"] for m in chart._months], [m["revenue"] for m in months])
        tip = chart.tooltip_for(5)
        self.assertIn(f"${months[5]['revenue']:,.2f}", tip)
        self.assertIn(f"{months[5]['orders']} orders", tip)
        self.assertIn("so far", chart.tooltip_for(11))
        rect = chart.bar_rect(3)
        self.assertEqual(chart.bar_at(rect.center().x()), 3)
        self.assertIsNone(chart.bar_at(1))

    def test_chart_paints_in_every_theme_and_follows_the_theme(self):
        images = {}
        for key in ("dark", "mint"):
            theme.set_theme(key)
            app.setStyleSheet(build_qss(theme.palette))
            app.processEvents()
            image = self.page.chart.grab().toImage()
            self.assertFalse(image.isNull())
            images[key] = image
        self.assertNotEqual(images["dark"], images["mint"])
        empty = MonthlyChart()
        empty.resize(300, 200)
        self.assertFalse(empty.grab().isNull())  # no data: still paints

    def test_orders_view_filter_counts_and_advance(self):
        page = self.page
        page.show_view("orders")
        total = len(self.store.all_orders())
        self.assertEqual(page.table.rowCount(), total)
        numbers = [int(page.table.item(r, 0).text()[1:]) for r in range(page.table.rowCount())]
        self.assertEqual(numbers, sorted(numbers, reverse=True))
        counts = financials.status_counts(self.store, SU)
        self.assertEqual(page.status_chips["all"].text(), f"All {total}")
        self.assertEqual(page.status_chips["ready to ship"].text(), f"Ready to ship {counts['ready to ship']}")
        page.set_status_filter("ready to ship")
        self.assertEqual(page.table.rowCount(), counts["ready to ship"])
        self.assertTrue(all(page.table.item(r, 5).text() == "Ready to ship" for r in range(page.table.rowCount())))
        self.assertFalse(page.advance_btn.isEnabled())
        page.table.selectAll()
        self.assertTrue(page.advance_btn.isEnabled())
        picked = page.selected_numbers()
        changed = page.advance_selected()
        self.assertEqual(sorted(changed), sorted(picked))
        self.assertEqual(page.table.rowCount(), 0)  # they're shipped now
        after = financials.status_counts(self.store, SU)
        self.assertEqual(after["shipped"], counts["shipped"] + counts["ready to ship"])
        self.assertEqual(after["ready to ship"], 0)

    def test_advance_a_guest_order_from_the_page(self):
        page = self.page
        page.show_view("orders")
        guest = next(o for o in self.store.all_orders() if o["guest"] and o["status"] == "processing")
        page.select_numbers([guest["number"]])
        self.assertEqual(page.selected_numbers(), [guest["number"]])
        self.assertEqual(page.advance_selected(), [guest["number"]])
        now = next(o for o in self.store.all_orders() if o["number"] == guest["number"])
        self.assertEqual(now["status"], "ready to ship")

    def test_insights_view_lists_rule_based_suggestions(self):
        self.page.show_view("insights")
        self.assertGreaterEqual(self.page.insight_list.count(), 5)
        self.assertTrue(self.page.ai_btn.isEnabled())

    def test_ai_insights_stream_in(self):
        def fake(messages, **_kw):
            self.assertNotIn("@example.com", json.dumps(messages))  # no emails go to the model
            yield "1. Promote "
            yield "Dracula."

        with mock.patch("gui.pages.financials.llm.stream_chat", fake):
            self.page.generate_ai()
            self.assertFalse(self.page.ai_btn.isEnabled())
            self.wait_for(lambda: self.page.ai_btn.isEnabled())
        self.assertEqual(self.page._ai_text, "1. Promote Dracula.")
        self.assertFalse(self.page.ai_text.isHidden())

    def test_ai_insights_friendly_error_when_ollama_is_off(self):
        def down(messages, **_kw):
            raise llm.LLMError("Can't reach the local model at http://localhost:11434. Start it with: ollama serve")
            yield  # pragma: no cover

        with mock.patch("gui.pages.financials.llm.stream_chat", down):
            self.page.generate_ai()
            self.wait_for(lambda: self.page.ai_btn.isEnabled())
        self.assertFalse(self.page.ai_status.isHidden())
        self.assertIn("ollama serve", self.page.ai_status.text())
        self.assertIn("still work without it", self.page.ai_status.text())

    def test_export_csv_button_writes_both_files(self):
        out = Path(self.folder) / "export"
        paths = self.page.export_csv(out)
        self.assertEqual([p.name for p in paths], ["orders.csv", "monthly_summary.csv"])
        self.assertTrue(all(p.read_bytes().startswith(b"\xef\xbb\xbf") for p in paths))
        self.assertFalse(self.page.export_status.isHidden())
        self.assertIn("orders.csv", self.page.export_status.text())

    def test_chart_numbers_equal_the_monthly_csv(self):
        paths = self.page.export_csv(Path(self.folder) / "export")
        with open(paths[1], newline="", encoding="utf-8-sig") as handle:
            monthly = {r["month"]: float(r["revenue"]) for r in csv.DictReader(handle)}
        for m in self.page.chart._months:
            self.assertAlmostEqual(monthly.get(m["month"], 0.0), m["revenue"], places=2)

    def test_page_refuses_a_non_su(self):
        self.session.sign_out()
        self.session.sign_in(RC)
        self.assertFalse(self.page.denied.isHidden())
        self.assertTrue(self.page.overview_panel.isHidden())
        self.session.sign_out()
        self.session.sign_in(SU)
        self.assertTrue(self.page.denied.isHidden())
        self.assertFalse(self.page.overview_panel.isHidden())

    def test_page_builds_on_an_empty_store(self):
        empty = make_store(tempfile.mkdtemp())
        session = Session(empty)
        session.sign_in(SU)
        page = FinancialsPage(session)
        page.show()
        page.refresh()
        for view in ("overview", "orders", "insights"):
            page.show_view(view)
        self.assertEqual(page.table.rowCount(), 0)
        self.assertFalse(page.grab().isNull())


if __name__ == "__main__":
    unittest.main()
