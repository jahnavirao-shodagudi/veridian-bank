"""HTTP server and REST API for Veridian Bank."""

from __future__ import annotations

from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from backend.db import BankingError, Database

SESSION_COOKIE_NAME = "veridian_session"
MAX_BODY_BYTES = 1_048_576  # 1 MiB


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class VeridianServer(ThreadingHTTPServer):
    """Threading HTTP server carrying shared Database and static directory config."""

    def __init__(self, server_address: tuple[str, int], db: Database, public_dir: Path) -> None:
        self.db = db
        self.public_dir = public_dir.resolve()
        super().__init__(server_address, VeridianHandler)


class VeridianHandler(BaseHTTPRequestHandler):
    """Request handler routing /api/* JSON endpoints and static assets."""

    server: VeridianServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress noisy default stderr logs during tests unless VERIDIAN_VERBOSE=1
        if os.environ.get("VERIDIAN_VERBOSE") == "1":
            super().log_message(format, *args)

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            return {}
        try:
            length = int(length_header)
        except ValueError as exc:
            raise BankingError("Invalid Content-Length header.", 400) from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise BankingError("Request payload size is invalid or too large.", 413)
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BankingError("Malformed JSON request body.", 400) from exc
        if not isinstance(data, dict):
            raise BankingError("JSON body must be an object.", 400)
        return data

    def _extract_token(self) -> str | None:
        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
            if token:
                return token
        cookie_header = self.headers.get("Cookie", "")
        if cookie_header:
            cookie = SimpleCookie()
            cookie.load(cookie_header)
            if SESSION_COOKIE_NAME in cookie:
                return cookie[SESSION_COOKIE_NAME].value
        return None

    def _require_user(self) -> dict[str, Any]:
        token = self._extract_token()
        if not token:
            raise BankingError("Authentication required.", 401)
        user = self.server.db.get_user_by_token(token)
        if user is None:
            raise BankingError("Session expired or invalid.", 401)
        return user

    def _session_cookie_header(self, token: str, clear: bool = False) -> tuple[str, str]:
        if clear:
            return (
                "Set-Cookie",
                f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
            )
        return (
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={7 * 86400}",
        )

    def _serve_static(self, raw_path: str) -> None:
        rel_path = "index.html" if raw_path in ("", "/", "/app") else raw_path.lstrip("/")
        candidate = (self.server.public_dir / rel_path).resolve()
        try:
            candidate.relative_to(self.server.public_dir)
        except ValueError:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Access denied."})
            return

        if not candidate.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Resource not found."})
            return

        mime_type, _ = mimetypes.guess_type(str(candidate))
        if candidate.suffix == ".js":
            mime_type = "application/javascript; charset=utf-8"
        elif candidate.suffix == ".css":
            mime_type = "text/css; charset=utf-8"
        elif candidate.suffix == ".html":
            mime_type = "text/html; charset=utf-8"
        elif mime_type is None:
            mime_type = "application/octet-stream"

        data = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(len(data)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        try:
            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"status": "ok", "service": "veridian-bank"})
                return

            if path == "/api/auth/me":
                user = self._require_user()
                self._send_json(HTTPStatus.OK, {"user": user})
                return

            if path == "/api/dashboard":
                user = self._require_user()
                dashboard = self.server.db.get_dashboard_data(user["id"])
                self._send_json(HTTPStatus.OK, dashboard)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
        except BankingError as err:
            self._send_json(err.status_code, {"error": err.message})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()

            if path == "/api/auth/register":
                full_name = str(body.get("full_name", ""))
                email = str(body.get("email", ""))
                password = str(body.get("password", ""))
                initial_deposit = body.get("initial_deposit_cents", 100_000)
                if not _is_strict_int(initial_deposit):
                    raise BankingError("initial_deposit_cents must be an integer.", 400)
                token, user = self.server.db.register_user(
                    full_name=full_name,
                    email=email,
                    password=password,
                    initial_deposit_cents=initial_deposit,
                )
                self._send_json(
                    HTTPStatus.CREATED,
                    {"user": user, "token": token},
                    extra_headers=[self._session_cookie_header(token)],
                )
                return

            if path == "/api/auth/login":
                email = str(body.get("email", ""))
                password = str(body.get("password", ""))
                token, user = self.server.db.authenticate_user(email=email, password=password)
                self._send_json(
                    HTTPStatus.OK,
                    {"user": user, "token": token},
                    extra_headers=[self._session_cookie_header(token)],
                )
                return

            if path == "/api/auth/logout":
                token = self._extract_token()
                if token:
                    self.server.db.revoke_session(token)
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True},
                    extra_headers=[self._session_cookie_header("", clear=True)],
                )
                return

            if path == "/api/auth/password":
                user = self._require_user()
                current_pw = str(body.get("current_password", ""))
                new_pw = str(body.get("new_password", ""))
                self.server.db.change_password(user["id"], current_pw, new_pw)
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            if path == "/api/accounts":
                user = self._require_user()
                name = str(body.get("name", ""))
                account_type = str(body.get("account_type", "vault"))
                acct = self.server.db.create_sub_account(user["id"], name=name, account_type=account_type)
                self._send_json(HTTPStatus.CREATED, {"account": acct})
                return

            if path == "/api/transactions/deposit":
                user = self._require_user()
                account_id = body.get("account_id")
                amount_cents = body.get("amount_cents")
                if not _is_strict_int(account_id) or not _is_strict_int(amount_cents):
                    raise BankingError("account_id and amount_cents must be integers.", 400)
                result = self.server.db.deposit(
                    user_id=user["id"],
                    account_id=account_id,
                    amount_cents=amount_cents,
                    description=str(body.get("description", "Direct Deposit")),
                    category=str(body.get("category", "Deposit")),
                )
                self._send_json(HTTPStatus.CREATED, result)
                return

            if path == "/api/transactions/withdraw":
                user = self._require_user()
                account_id = body.get("account_id")
                amount_cents = body.get("amount_cents")
                if not _is_strict_int(account_id) or not _is_strict_int(amount_cents):
                    raise BankingError("account_id and amount_cents must be integers.", 400)
                result = self.server.db.withdraw(
                    user_id=user["id"],
                    account_id=account_id,
                    amount_cents=amount_cents,
                    description=str(body.get("description", "ATM / ACH Withdrawal")),
                    category=str(body.get("category", "Withdrawal")),
                )
                self._send_json(HTTPStatus.CREATED, result)
                return

            if path == "/api/transactions/transfer":
                user = self._require_user()
                from_account_id = body.get("from_account_id")
                to_account_id = body.get("to_account_id")
                amount_cents = body.get("amount_cents")
                recipient_identifier = body.get("recipient_identifier")
                if not _is_strict_int(from_account_id) or not _is_strict_int(amount_cents):
                    raise BankingError("from_account_id and amount_cents must be integers.", 400)
                if to_account_id is not None and not _is_strict_int(to_account_id):
                    raise BankingError("to_account_id must be an integer.", 400)
                result = self.server.db.transfer(
                    user_id=user["id"],
                    from_account_id=from_account_id,
                    amount_cents=amount_cents,
                    description=str(body.get("description", "Funds Transfer")),
                    to_account_id=to_account_id,
                    recipient_identifier=str(recipient_identifier) if recipient_identifier is not None else None,
                )
                self._send_json(HTTPStatus.CREATED, result)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
        except BankingError as err:
            self._send_json(err.status_code, {"error": err.message})

    def do_PATCH(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
            match = re.fullmatch(r"/api/cards/(\d+)", path)
            if match:
                user = self._require_user()
                card_id = int(match.group(1))
                frozen = body.get("frozen")
                daily_limit = body.get("daily_limit_cents")
                if frozen is not None and not isinstance(frozen, bool):
                    raise BankingError("frozen must be a boolean.", 400)
                if daily_limit is not None and not _is_strict_int(daily_limit):
                    raise BankingError("daily_limit_cents must be an integer.", 400)
                card = self.server.db.update_card(
                    user_id=user["id"],
                    card_id=card_id,
                    frozen=frozen,
                    daily_limit_cents=daily_limit,
                )
                self._send_json(HTTPStatus.OK, {"card": card})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
        except BankingError as err:
            self._send_json(err.status_code, {"error": err.message})


def run_server(host: str = "127.0.0.1", port: int = 8080, db_path: str | None = None) -> None:
    root_dir = Path(__file__).resolve().parent.parent
    resolved_db = db_path or str(root_dir / "veridian.db")
    public_dir = root_dir / "public"

    db = Database(resolved_db)
    db.seed_demo_data()
    server = VeridianServer((host, port), db=db, public_dir=public_dir)
    print(f"Veridian Bank server listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        db.close()


if __name__ == "__main__":
    listen_host = os.environ.get("VERIDIAN_HOST", "127.0.0.1")
    listen_port = int(os.environ.get("VERIDIAN_PORT", "8080"))
    run_server(host=listen_host, port=listen_port)