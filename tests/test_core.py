import os, sys, tempfile, sqlite3, unittest
from datetime import timedelta
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["SUPERADMIN_PASSWORD"] = "adminpass1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core as C

class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        C.init_db()
        cls.admin = C.row("SELECT * FROM users WHERE role='super_admin'")
        cls.oid = C.create_org(cls.admin, "Test MChJ", "Xojayin", "owner1", "secret12")
        cls.owner = C.row("SELECT * FROM users WHERE login='owner1'")
        cls.pid = C.add_product(cls.owner, "Metallolom", 3000)
        wid, code = C.add_worker(cls.owner, "Aziz", "aziz", "aziz123")
        cls.worker = C.row("SELECT * FROM users WHERE id=?", (wid,)); cls.code = code
        C.advance(cls.owner, wid, 1_000_000, "boshlang'ich")

    def buy(self, uid, kg=10, at=None, **k):
        return C.create_purchase(self.worker, {"client_uid": uid, "product_id": self.pid, "kg": kg, "purchased_at": at, **k})

    def test_1_login(self):
        self.assertIn("token", C.login("owner1", "secret12", "t1"))
        with self.assertRaises(C.AppError): C.login("owner1", "xato", "t2")
        u = C.user_from_token(C.login("aziz", "aziz123", "t3")["token"]); self.assertEqual(u["role"], "worker")

    def test_2_purchase_and_cash(self):
        p, new = self.buy("uid-00000001", 10)
        self.assertTrue(new); self.assertEqual(p["total_amount"], 30000)
        p2, new2 = self.buy("uid-00000001", 10)           # idempotent
        self.assertFalse(new2); self.assertEqual(p["id"], p2["id"])
        self.assertEqual(C.cash_of(self.worker["id"])["spent"], 30000)

    def test_3_time_based_price(self):
        past = C.iso(C.now() - timedelta(hours=2))
        C.set_price(self.owner, self.pid, 3500)           # hozirdan yangi narx
        old, _ = self.buy("uid-00000002", 10, at=past)    # eski vaqt -> eski narx
        cur, _ = self.buy("uid-00000003", 10)             # hozir -> yangi narx
        self.assertEqual(old["unit_price_locked"], 3000); self.assertEqual(cur["unit_price_locked"], 3500)
        with self.assertRaises(C.AppError): C.set_price(self.owner, self.pid, 4000, past)  # o'tmishga mumkin emas

    def test_4_immutable(self):
        c = C.connect()
        for sql in ("UPDATE purchases SET kg=1", "DELETE FROM purchases", "DELETE FROM audit_logs",
                    "UPDATE audit_logs SET details='x'", "DELETE FROM product_prices", "UPDATE cash_advances SET amount=1"):
            with self.assertRaises(sqlite3.DatabaseError, msg=sql): c.execute(sql)
        c.close()

    def test_5_audit_chain(self):
        self.assertTrue(C.verify_chain()["ok"])

    def test_6_void_and_correction(self):
        p, _ = self.buy("uid-00000004", 20)
        before = C.cash_of(self.worker["id"])["spent"]
        C.request_correction(self.worker, p["id"], "Vazn xato kiritildi")
        cr = C.list_corrections(self.oid, "pending")[0]
        C.resolve_correction(self.owner, cr["id"], "correct", new_kg=5, note="ok")
        after = C.cash_of(self.worker["id"])["spent"]
        self.assertEqual(before - after, p["total_amount"] - round(5 * p["unit_price_locked"]))

    def test_7_subscription(self):
        org = C.row("SELECT * FROM organizations WHERE id=?", (self.oid,))
        self.assertEqual(C.sub_info(org)["status"], "TRIAL")
        C.renew_org(self.admin, self.oid, 30)
        self.assertEqual(C.sub_info(C.row("SELECT * FROM organizations WHERE id=?", (self.oid,)))["status"], "ACTIVE")
        old = dict(org, paid_until=C.iso(C.now() - timedelta(days=1)))
        self.assertEqual(C.sub_info(old)["status"], "GRACE_PERIOD")
        old["paid_until"] = C.iso(C.now() - timedelta(days=4)); self.assertEqual(C.sub_info(old)["status"], "BLOCKED")
        C.block_org(self.admin, self.oid, True)
        with self.assertRaises(C.AppError): self.buy("uid-00000005", 1)
        C.block_org(self.admin, self.oid, False)

    def test_8_reports_alerts(self):
        org = C.row("SELECT * FROM organizations WHERE id=?", (self.oid,))
        for per in ("daily", "weekly", "monthly", "yearly"):
            r = C.report(self.oid, per); self.assertGreater(r["count"], 0)
        self.assertIn("KUNLIK HISOBOT", C.report_text(org))
        self.assertIsInstance(C.alerts(org), list)
        self.assertIn("Vaqt", C.report_csv(self.oid, None, None))

    def test_9_validation(self):
        for kg in (0, -5, "abc"):
            with self.assertRaises(C.AppError): self.buy("uid-0000000x" + str(kg), kg)
        with self.assertRaises(C.AppError): C.create_purchase(self.worker, {"client_uid": "uid-99999999", "product_id": 9999, "kg": 1})

    def test_91_tenant_isolation(self):
        o2 = C.create_org(self.admin, "Boshqa", "Y", "owner2", "secret12")
        other = C.row("SELECT * FROM users WHERE login='owner2'")
        with self.assertRaises(C.AppError): C.set_price(other, self.pid, 1)
        with self.assertRaises(C.AppError): C.void_purchase(other, 1, "x")

    # ---- tuzatilgan xatolar uchun testlar
    def test_92_login_rate_limit_counts_only_failures(self):
        for _ in range(12): C.login("owner1", "secret12", "rl")          # to'g'ri kirishlar bloklamaydi
        for _ in range(10):
            with self.assertRaises(C.AppError): C.login("owner1", "xato", "rl2")
        with self.assertRaises(C.AppError) as e: C.login("owner1", "secret12", "rl2")
        self.assertEqual(e.exception.status, 429)

    def test_93_online_backdating_blocked(self):
        p, _ = self.buy("uid-back0001", 1, at=C.iso(C.now() - timedelta(minutes=3)))   # onlayn, 3 daqiqa orqaga
        self.assertLess(abs((C.parse_iso(p["purchased_at"]) - C.now()).total_seconds()), 5)  # server vaqti qo'yildi
        old, _ = self.buy("uid-back0002", 1, at=C.iso(C.now() - timedelta(hours=2)))   # "onlayn" lekin 2 soat oldin
        self.assertEqual(old["is_offline"], 1)                                          # oflayn deb belgilandi

    def test_94_bad_numbers_and_photo(self):
        with self.assertRaises(C.AppError): C.advance(self.owner, self.worker["id"], float("nan"))
        with self.assertRaises(C.AppError): C.set_price(self.owner, self.pid, float("inf"))
        with self.assertRaises(C.AppError): self.buy("uid-photo001", 1, photo="data:image/png;base64,@@@")
        with self.assertRaises(C.AppError): self.buy("uid-photo002", 1, photo="data:image/png;base64,aGVsbG8=")  # rasm emas
        p, _ = self.buy("uid-gps00001", 1, lat=40.1)                                       # lng yo'q
        self.assertIsNone(p["lat"])

    def test_95_duplicate_photo_written_once(self):
        import base64
        img = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 30).decode()
        d = C.PHOTO_DIR / str(self.oid); before = len(list(d.iterdir())) if d.exists() else 0
        for _ in range(3): self.buy("uid-photo003", 1, photo=img)
        self.assertEqual(len(list(d.iterdir())) - before, 1)

    def test_96_correction_on_voided_and_auto_close(self):
        p, _ = self.buy("uid-void0001", 2)
        C.request_correction(self.worker, p["id"], "xato vazn")
        C.void_purchase(self.owner, p["id"], "o'zim bekor qildim")
        self.assertFalse([x for x in C.list_corrections(self.oid, "pending") if x["purchase_id"] == p["id"]])
        with self.assertRaises(C.AppError): C.request_correction(self.worker, p["id"], "yana")

    def test_97_scheduled_price_latest_wins(self):
        eff = C.iso(C.now() + timedelta(days=2))
        C.set_price(self.owner, self.pid, 7000, eff); C.set_price(self.owner, self.pid, 9000, eff)
        nxt = [x for x in C.list_products(self.oid) if x["id"] == self.pid][0]["next_price"]
        self.assertEqual(nxt["price_per_kg"], 9000)

    def test_98_link_code_bruteforce_limited(self):
        for i in range(5):
            with self.assertRaises(C.AppError): C.link_telegram(f"{i:06d}", 555)
        with self.assertRaises(C.AppError) as e: C.link_telegram(self.code, 555)
        self.assertEqual(e.exception.status, 429)

if __name__ == "__main__":
    unittest.main(verbosity=2)
