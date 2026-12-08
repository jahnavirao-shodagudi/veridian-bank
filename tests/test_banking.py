"""Unit and HTTP integration tests for Veridian Bank."""

from __future__ import annotations

from email.parser import BytesParser
import io
import json
from pathlib import Path
import unittest

from backend.auth import hash_password, verify_password
from backend.db import BankingError, Database
from backend.server import VeridianHandler


class _DummyServer:
    def __init__(self, db: Database, public_dir: Path) -> None:
        self.db = db
        self.public_dir = public_dir.resolve()


class _FakeSocket:
    def __init__(self, raw_request: bytes) -> None:
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        if "r" in mode:
            return self._rfile
        return self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def close(self) -> None:
        pass


def dispatch_http_request(
    db: Database,
    public_dir: Path,
    method: str,
    path: str,
    body: dict | None = None,
    token: str | None = None,
    cookie: str | None = None,
) -> tuple[int, dict[str, str], dict | str]:
    """Execute a full HTTP request through VeridianHandler in-process."""
    payload = b""
    headers = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1"]
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers.append("Content-Type: application/json")
        headers.append(f"Content-Length: {len(payload)}")
    if token:
        headers.append(f"Authorization: Bearer {token}")
    if cookie:
        headers.append(f"Cookie: {cookie}")

    raw_req = ("\r\n".join(headers) + "\r\n\r\n").encode("utf-8") + payload
    sock = _FakeSocket(raw_req)
    server = _DummyServer(db, public_dir)
    VeridianHandler(sock, ("127.0.0.1", 0), server)

    raw_resp = sock._wfile.getvalue()
    head_bytes, resp_body = raw_resp.split(b"\r\n\r\n", 1)
    status_line, _, header_block = head_bytes.partition(b"\r\n")
    status_code = int(status_line.decode("ascii").split(" ", 2)[1])
    parsed_headers = BytesParser().parsebytes(header_block)
    headers_dict = {k.lower(): v for k, v in parsed_headers.items()}

    if headers_dict.get("content-type", "").startswith("application/json"):
        return status_code, headers_dict, json.loads(resp_body.decode("utf-8"))
    return status_code, headers_dict, resp_body.decode("utf-8")


class BankingCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(":memory:")
        self.db.seed_demo_data()

    def tearDown(self) -> None:
        self.db.close()

    def test_password_hashing_and_verification(self) -> None:
        pw_hash = hash_password("StrongPass123!")
        self.assertTrue(verify_password("StrongPass123!", pw_hash))
        self.assertFalse(verify_password("WrongPass123!", pw_hash))
        with self.assertRaises(ValueError):
            hash_password("short")

    def test_register_duplicate_and_login(self) -> None:
        token, user = self.db.register_user("Jordan Taylor", "jordan@example.com", "SecretPass123!", 50_000)
        self.assertEqual(user["email"], "jordan@example.com")
        resolved = self.db.get_user_by_token(token)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["id"], user["id"])

        with self.assertRaises(BankingError) as ctx:
            self.db.register_user("Jordan Two", "JORDAN@example.com", "SecretPass123!")
        self.assertEqual(ctx.exception.status_code, 409)

        self.db.revoke_session(token)
        self.assertIsNone(self.db.get_user_by_token(token))

    def test_deposit_withdraw_and_overdraft_guard(self) -> None:
        _, demo = self.db.authenticate_user("demo@veridian.bank", "VeridianDemo123!")
        dash = self.db.get_dashboard_data(demo["id"])
        checking = next(a for a in dash["accounts"] if a["account_type"] == "checking")
        start_bal = checking["balance_cents"]

        dep = self.db.deposit(demo["id"], checking["id"], 25_000, "Bonus", "Deposit")
        self.assertEqual(dep["new_balance_cents"], start_bal + 25_000)

        wd = self.db.withdraw(demo["id"], checking["id"], 10_000, "ATM", "Withdrawal")
        self.assertEqual(wd["new_balance_cents"], start_bal + 15_000)

        with self.assertRaises(BankingError) as ctx:
            self.db.withdraw(demo["id"], checking["id"], start_bal + 999_999, "Too much")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_atomic_internal_and_p2p_transfers(self) -> None:
        _, alex = self.db.authenticate_user("demo@veridian.bank", "VeridianDemo123!")
        _, elena = self.db.authenticate_user("elena@veridian.bank", "ElenaSecure123!")

        alex_dash = self.db.get_dashboard_data(alex["id"])
        alex_chk = next(a for a in alex_dash["accounts"] if a["account_type"] == "checking")
        alex_sav = next(a for a in alex_dash["accounts"] if a["account_type"] == "savings")

        res_internal = self.db.transfer(
            user_id=alex["id"],
            from_account_id=alex_chk["id"],
            to_account_id=alex_sav["id"],
            amount_cents=50_000,
            description="Move to savings",
        )
        self.assertTrue(res_internal["reference_id"].startswith("VRD-"))

        elena_before = self.db.get_dashboard_data(elena["id"])["accounts"][0]["balance_cents"]
        res_p2p = self.db.transfer(
            user_id=alex["id"],
            from_account_id=alex_chk["id"],
            recipient_identifier="elena@veridian.bank",
            amount_cents=12_500,
            description="Dinner split",
        )
        self.assertTrue(res_p2p["reference_id"].startswith("VRD-"))
        elena_after = self.db.get_dashboard_data(elena["id"])["accounts"][0]["balance_cents"]
        self.assertEqual(elena_after, elena_before + 12_500)

        with self.assertRaises(BankingError):
            self.db.transfer(
                user_id=alex["id"],
                from_account_id=alex_chk["id"],
                to_account_id=alex_chk["id"],
                amount_cents=1_000,
            )

    def test_card_freeze_and_daily_limit(self) -> None:
        _, alex = self.db.authenticate_user("demo@veridian.bank", "VeridianDemo123!")
        card = self.db.get_dashboard_data(alex["id"])["cards"][0]
        updated = self.db.update_card(alex["id"], card["id"], frozen=True, daily_limit_cents=500_000)
        self.assertTrue(updated["frozen"])
        self.assertEqual(updated["daily_limit_cents"], 500_000)

        with self.assertRaises(BankingError):
            self.db.update_card(alex["id"], card["id"], daily_limit_cents=500)


class BankingHttpIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(":memory:")
        self.db.seed_demo_data()
        self.public_dir = Path(__file__).resolve().parent.parent / "public"

    def tearDown(self) -> None:
        self.db.close()

    def test_landing_page_and_health_endpoint(self) -> None:
        status, headers, html = dispatch_http_request(self.db, self.public_dir, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("Veridian Bank", html)

        h_status, _, h_json = dispatch_http_request(self.db, self.public_dir, "GET", "/api/health")
        self.assertEqual(h_status, 200)
        self.assertEqual(h_json["status"], "ok")

    def test_unauthenticated_dashboard_blocked_and_traversal_blocked(self) -> None:
        status, _, data = dispatch_http_request(self.db, self.public_dir, "GET", "/api/dashboard")
        self.assertEqual(status, 401)
        self.assertIn("error", data)

        t_status, _, _ = dispatch_http_request(self.db, self.public_dir, "GET", "/../backend/server.py")
        self.assertEqual(t_status, 403)

    def test_end_to_end_api_flow(self) -> None:
        status, headers, reg = dispatch_http_request(
            self.db,
            self.public_dir,
            "POST",
            "/api/auth/register",
            {
                "full_name": "Samira Patel",
                "email": "samira@example.com",
                "password": "Password123!",
                "initial_deposit_cents": 200_000,
            },
        )
        self.assertEqual(status, 201)
        self.assertIn("veridian_session=", headers["set-cookie"])
        token = reg["token"]

        status, _, dash = dispatch_http_request(self.db, self.public_dir, "GET", "/api/dashboard", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(dash["total_balance_cents"], 200_000)
        chk_id = dash["accounts"][0]["id"]
        card_id = dash["cards"][0]["id"]

        status, _, dep = dispatch_http_request(
            self.db,
            self.public_dir,
            "POST",
            "/api/transactions/deposit",
            {"account_id": chk_id, "amount_cents": 50_000, "description": "Client Retainer"},
            token=token,
        )
        self.assertEqual(status, 201)
        self.assertEqual(dep["new_balance_cents"], 250_000)

        status, _, tr = dispatch_http_request(
            self.db,
            self.public_dir,
            "POST",
            "/api/transactions/transfer",
            {
                "from_account_id": chk_id,
                "recipient_identifier": "elena@veridian.bank",
                "amount_cents": 25_000,
                "description": "Consulting fee",
            },
            token=token,
        )
        self.assertEqual(status, 201)
        self.assertEqual(tr["new_source_balance_cents"], 225_000)

        status, _, card_res = dispatch_http_request(
            self.db,
            self.public_dir,
            "PATCH",
            f"/api/cards/{card_id}",
            {"frozen": True, "daily_limit_cents": 300_000},
            token=token,
        )
        self.assertEqual(status, 200)
        self.assertTrue(card_res["card"]["frozen"])
        self.assertEqual(card_res["card"]["daily_limit_cents"], 300_000)


if __name__ == "__main__":
    unittest.main()