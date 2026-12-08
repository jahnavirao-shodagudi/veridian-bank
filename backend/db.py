"""SQLite persistence layer and atomic banking operations for Veridian Bank."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import secrets
import sqlite3
import threading
from typing import Any

from backend.auth import (
    generate_session_token,
    hash_password,
    hash_token,
    verify_password,
)

ROUTING_NUMBER = "021000021"
SESSION_TTL_DAYS = 7


class BankingError(Exception):
    """Domain error mapped cleanly to HTTP status codes."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _generate_account_number(conn: sqlite3.Connection) -> str:
    while True:
        candidate = "4829" + "".join(str(secrets.randbelow(10)) for _ in range(6))
        row = conn.execute(
            "SELECT 1 FROM accounts WHERE account_number = ?",
            (candidate,),
        ).fetchone()
        if row is None:
            return candidate


def _generate_card_number() -> str:
    # Synthetic non-real virtual Visa prefix 4532 for demo/sandbox display
    body = "".join(str(secrets.randbelow(10)) for _ in range(12))
    return "4532" + body


def _generate_reference_id() -> str:
    return f"VRD-{secrets.token_hex(4).upper()}"


class Database:
    """Thread-safe SQLite database wrapper for Veridian Bank."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.conn.execute("PRAGMA journal_mode = WAL;" if db_path != ":memory:" else "PRAGMA temp_store = MEMORY;")
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    token_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    account_number TEXT NOT NULL UNIQUE,
                    routing_number TEXT NOT NULL,
                    name TEXT NOT NULL,
                    account_type TEXT NOT NULL CHECK(account_type IN ('checking', 'savings', 'vault')),
                    apy_bps INTEGER NOT NULL DEFAULT 0,
                    balance_cents INTEGER NOT NULL DEFAULT 0 CHECK(balance_cents >= 0),
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reference_id TEXT NOT NULL,
                    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    tx_type TEXT NOT NULL CHECK(tx_type IN ('deposit', 'withdrawal', 'transfer_in', 'transfer_out')),
                    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                    balance_after_cents INTEGER NOT NULL CHECK(balance_after_cents >= 0),
                    category TEXT NOT NULL,
                    description TEXT NOT NULL,
                    counterparty TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    card_number TEXT NOT NULL,
                    last4 TEXT NOT NULL,
                    expiry TEXT NOT NULL,
                    cvv TEXT NOT NULL,
                    cardholder_name TEXT NOT NULL,
                    brand TEXT NOT NULL DEFAULT 'Veridian Virtual Visa',
                    frozen INTEGER NOT NULL DEFAULT 0,
                    daily_limit_cents INTEGER NOT NULL DEFAULT 250000,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id);
                CREATE INDEX IF NOT EXISTS idx_tx_account_created ON transactions(account_id, created_at DESC, id DESC);
                CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token_hash);
                """
            )

    def seed_demo_data(self) -> None:
        """Populate realistic demo accounts and transactions idempotently."""
        with self._lock:
            existing = self.conn.execute(
                "SELECT id FROM users WHERE email = ?",
                ("demo@veridian.bank",),
            ).fetchone()
            if existing is not None:
                return

            now = datetime.now(timezone.utc)
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                # Primary Demo User: Alex Mercer
                cur = self.conn.execute(
                    "INSERT INTO users (full_name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (
                        "Alex Mercer",
                        "demo@veridian.bank",
                        hash_password("VeridianDemo123!"),
                        (now - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                )
                alex_id = cur.lastrowid

                checking_cur = self.conn.execute(
                    """
                    INSERT INTO accounts (user_id, account_number, routing_number, name, account_type, apy_bps, balance_cents, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        alex_id,
                        "4829104412",
                        ROUTING_NUMBER,
                        "Veridian Checking",
                        "checking",
                        25,
                        642050,
                        (now - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                )
                alex_checking_id = checking_cur.lastrowid

                savings_cur = self.conn.execute(
                    """
                    INSERT INTO accounts (user_id, account_number, routing_number, name, account_type, apy_bps, balance_cents, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        alex_id,
                        "4829104413",
                        ROUTING_NUMBER,
                        "High-Yield Savings",
                        "savings",
                        465,
                        2485000,
                        (now - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                )
                alex_savings_id = savings_cur.lastrowid

                self.conn.execute(
                    """
                    INSERT INTO cards (user_id, account_id, card_number, last4, expiry, cvv, cardholder_name, brand, frozen, daily_limit_cents, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        alex_id,
                        alex_checking_id,
                        "4532891044124912",
                        "4912",
                        "09/29",
                        "418",
                        "ALEX MERCER",
                        "Veridian Virtual Visa",
                        0,
                        250000,
                        (now - timedelta(days=88)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                )

                demo_txs = [
                    (alex_checking_id, "deposit", 425000, 681495, "Payroll", "Northstar Labs Payroll", "Northstar Labs Inc.", 14),
                    (alex_checking_id, "withdrawal", 685, 680810, "Dining", "Blue Bottle Coffee", "Blue Bottle SF", 11),
                    (alex_checking_id, "withdrawal", 14290, 666520, "Groceries", "Whole Foods Market", "Whole Foods #104", 8),
                    (alex_checking_id, "transfer_out", 25000, 641520, "Savings", "Auto-Save to High-Yield", "High-Yield Savings", 5),
                    (alex_savings_id, "transfer_in", 25000, 2475420, "Savings", "Auto-Save from Checking", "Veridian Checking", 5),
                    (alex_checking_id, "withdrawal", 4900, 636620, "Software", "Cloud Compute Hosting", "CloudHost Services", 3),
                    (alex_checking_id, "deposit", 5430, 642050, "Refund", "Airline Ticket Adjustment", "Delta Air Lines", 1),
                    (alex_savings_id, "deposit", 9580, 2485000, "Interest", "Monthly APY Dividend (4.65%)", "Veridian Treasury", 1),
                ]
                for acct_id, tx_type, amt, bal_after, cat, desc, counter, days_ago in demo_txs:
                    self.conn.execute(
                        """
                        INSERT INTO transactions (reference_id, account_id, tx_type, amount_cents, balance_after_cents, category, description, counterparty, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            _generate_reference_id(),
                            acct_id,
                            tx_type,
                            amt,
                            bal_after,
                            cat,
                            desc,
                            counter,
                            (now - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        ),
                    )

                # Secondary Seeded User for P2P Transfers: Elena Vance
                elena_cur = self.conn.execute(
                    "INSERT INTO users (full_name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (
                        "Elena Vance",
                        "elena@veridian.bank",
                        hash_password("ElenaSecure123!"),
                        (now - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                )
                elena_id = elena_cur.lastrowid

                elena_chk = self.conn.execute(
                    """
                    INSERT INTO accounts (user_id, account_number, routing_number, name, account_type, apy_bps, balance_cents, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        elena_id,
                        "4829209901",
                        ROUTING_NUMBER,
                        "Veridian Checking",
                        "checking",
                        25,
                        325000,
                        (now - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                ).lastrowid

                self.conn.execute(
                    """
                    INSERT INTO accounts (user_id, account_number, routing_number, name, account_type, apy_bps, balance_cents, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        elena_id,
                        "4829209902",
                        ROUTING_NUMBER,
                        "High-Yield Savings",
                        "savings",
                        465,
                        1140000,
                        (now - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                )

                self.conn.execute(
                    """
                    INSERT INTO transactions (reference_id, account_id, tx_type, amount_cents, balance_after_cents, category, description, counterparty, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _generate_reference_id(),
                        elena_chk,
                        "deposit",
                        325000,
                        325000,
                        "Deposit",
                        "Opening Deposit",
                        "External ACH",
                        (now - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                )

                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def register_user(
        self,
        full_name: str,
        email: str,
        password: str,
        initial_deposit_cents: int = 100_000,
    ) -> tuple[str, dict[str, Any]]:
        """Create a new user with Checking, High-Yield Savings, and Virtual Visa card."""
        clean_name = full_name.strip()
        clean_email = email.strip().lower()
        if len(clean_name) < 2:
            raise BankingError("Full name must be at least 2 characters.", 400)
        if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
            raise BankingError("Please provide a valid email address.", 400)
        if initial_deposit_cents < 0 or initial_deposit_cents > 10_000_000:
            raise BankingError("Initial deposit must be between $0.00 and $100,000.00.", 400)

        try:
            pw_hash = hash_password(password)
        except ValueError as exc:
            raise BankingError(str(exc), 400) from exc

        now_iso = _utc_now_iso()
        token = generate_session_token()
        token_digest = hash_token(token)
        expires_iso = (datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self.conn.execute(
                    "SELECT id FROM users WHERE email = ?",
                    (clean_email,),
                ).fetchone()
                if existing is not None:
                    raise BankingError("An account with this email already exists.", 409)

                user_id = self.conn.execute(
                    "INSERT INTO users (full_name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (clean_name, clean_email, pw_hash, now_iso),
                ).lastrowid

                chk_num = _generate_account_number(self.conn)
                chk_id = self.conn.execute(
                    """
                    INSERT INTO accounts (user_id, account_number, routing_number, name, account_type, apy_bps, balance_cents, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, chk_num, ROUTING_NUMBER, "Veridian Checking", "checking", 25, initial_deposit_cents, now_iso),
                ).lastrowid

                sav_num = _generate_account_number(self.conn)
                self.conn.execute(
                    """
                    INSERT INTO accounts (user_id, account_number, routing_number, name, account_type, apy_bps, balance_cents, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, sav_num, ROUTING_NUMBER, "High-Yield Savings", "savings", 465, 0, now_iso),
                )

                card_num = _generate_card_number()
                cvv = f"{secrets.randbelow(900) + 100:03d}"
                self.conn.execute(
                    """
                    INSERT INTO cards (user_id, account_id, card_number, last4, expiry, cvv, cardholder_name, brand, frozen, daily_limit_cents, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        chk_id,
                        card_num,
                        card_num[-4:],
                        "12/29",
                        cvv,
                        clean_name.upper()[:26],
                        "Veridian Virtual Visa",
                        0,
                        250000,
                        now_iso,
                    ),
                )

                if initial_deposit_cents > 0:
                    self.conn.execute(
                        """
                        INSERT INTO transactions (reference_id, account_id, tx_type, amount_cents, balance_after_cents, category, description, counterparty, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            _generate_reference_id(),
                            chk_id,
                            "deposit",
                            initial_deposit_cents,
                            initial_deposit_cents,
                            "Welcome Bonus",
                            "Opening Account Funding",
                            "Veridian Onboarding",
                            now_iso,
                        ),
                    )

                self.conn.execute(
                    "INSERT INTO sessions (user_id, token_hash, created_at, expires_at) VALUES (?, ?, ?, ?)",
                    (user_id, token_digest, now_iso, expires_iso),
                )
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

        return token, {"id": user_id, "full_name": clean_name, "email": clean_email, "created_at": now_iso}

    def authenticate_user(self, email: str, password: str) -> tuple[str, dict[str, Any]]:
        """Validate user credentials and issue a new session token."""
        clean_email = email.strip().lower()
        with self._lock:
            row = self.conn.execute(
                "SELECT id, full_name, email, password_hash, created_at FROM users WHERE email = ?",
                (clean_email,),
            ).fetchone()
            if row is None or not verify_password(password, row["password_hash"]):
                raise BankingError("Invalid email or password.", 401)

            now_iso = _utc_now_iso()
            token = generate_session_token()
            token_digest = hash_token(token)
            expires_iso = (datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "INSERT INTO sessions (user_id, token_hash, created_at, expires_at) VALUES (?, ?, ?, ?)",
                    (row["id"], token_digest, now_iso, expires_iso),
                )
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

            return token, {
                "id": row["id"],
                "full_name": row["full_name"],
                "email": row["email"],
                "created_at": row["created_at"],
            }

    def get_user_by_token(self, token: str) -> dict[str, Any] | None:
        """Resolve an active, non-expired session token to its user."""
        if not token:
            return None
        token_digest = hash_token(token)
        now_iso = _utc_now_iso()
        with self._lock:
            row = self.conn.execute(
                """
                SELECT u.id, u.full_name, u.email, u.created_at, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_digest,),
            ).fetchone()
            if row is None:
                return None
            if row["expires_at"] < now_iso:
                self.conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_digest,))
                return None
            return {
                "id": row["id"],
                "full_name": row["full_name"],
                "email": row["email"],
                "created_at": row["created_at"],
            }

    def revoke_session(self, token: str) -> None:
        if not token:
            return
        token_digest = hash_token(token)
        with self._lock:
            self.conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_digest,))

    def get_dashboard_data(self, user_id: int) -> dict[str, Any]:
        """Return user profile, accounts, cards, and transaction history."""
        with self._lock:
            user = self.conn.execute(
                "SELECT id, full_name, email, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if user is None:
                raise BankingError("User not found.", 404)

            accounts = [
                dict(r)
                for r in self.conn.execute(
                    """
                    SELECT id, account_number, routing_number, name, account_type, apy_bps, balance_cents, status, created_at
                    FROM accounts
                    WHERE user_id = ?
                    ORDER BY CASE account_type WHEN 'checking' THEN 0 WHEN 'savings' THEN 1 ELSE 2 END, id ASC
                    """,
                    (user_id,),
                ).fetchall()
            ]

            cards = [
                {
                    **dict(r),
                    "frozen": bool(r["frozen"]),
                }
                for r in self.conn.execute(
                    """
                    SELECT id, account_id, card_number, last4, expiry, cvv, cardholder_name, brand, frozen, daily_limit_cents, created_at
                    FROM cards
                    WHERE user_id = ?
                    ORDER BY id ASC
                    """,
                    (user_id,),
                ).fetchall()
            ]

            transactions = [
                dict(r)
                for r in self.conn.execute(
                    """
                    SELECT t.id, t.reference_id, t.account_id, a.name AS account_name, a.account_number,
                           t.tx_type, t.amount_cents, t.balance_after_cents, t.category, t.description,
                           t.counterparty, t.created_at
                    FROM transactions t
                    JOIN accounts a ON a.id = t.account_id
                    WHERE a.user_id = ?
                    ORDER BY t.created_at DESC, t.id DESC
                    LIMIT 200
                    """,
                    (user_id,),
                ).fetchall()
            ]

            total_balance_cents = sum(a["balance_cents"] for a in accounts)
            return {
                "user": dict(user),
                "total_balance_cents": total_balance_cents,
                "accounts": accounts,
                "cards": cards,
                "transactions": transactions,
            }

    def create_sub_account(self, user_id: int, name: str, account_type: str = "vault") -> dict[str, Any]:
        clean_name = name.strip()
        if len(clean_name) < 2 or len(clean_name) > 40:
            raise BankingError("Account name must be between 2 and 40 characters.", 400)
        if account_type not in ("checking", "savings", "vault"):
            raise BankingError("Invalid account type.", 400)

        apy_bps = 465 if account_type in ("savings", "vault") else 25
        now_iso = _utc_now_iso()

        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                count_row = self.conn.execute(
                    "SELECT COUNT(*) AS cnt FROM accounts WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                if count_row["cnt"] >= 6:
                    raise BankingError("Maximum of 6 accounts per profile reached.", 400)

                acct_num = _generate_account_number(self.conn)
                acct_id = self.conn.execute(
                    """
                    INSERT INTO accounts (user_id, account_number, routing_number, name, account_type, apy_bps, balance_cents, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (user_id, acct_num, ROUTING_NUMBER, clean_name, account_type, apy_bps, now_iso),
                ).lastrowid
                row = self.conn.execute(
                    "SELECT id, account_number, routing_number, name, account_type, apy_bps, balance_cents, status, created_at FROM accounts WHERE id = ?",
                    (acct_id,),
                ).fetchone()
                self.conn.execute("COMMIT")
                return dict(row)
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def deposit(
        self,
        user_id: int,
        account_id: int,
        amount_cents: int,
        description: str = "Direct Deposit",
        category: str = "Deposit",
    ) -> dict[str, Any]:
        if not isinstance(amount_cents, int) or amount_cents <= 0:
            raise BankingError("Deposit amount must be greater than $0.00.", 400)
        if amount_cents > 25_000_000:
            raise BankingError("Single deposit cannot exceed $250,000.00.", 400)

        clean_desc = (description or "Direct Deposit").strip()[:120]
        clean_cat = (category or "Deposit").strip()[:40]
        now_iso = _utc_now_iso()
        ref_id = _generate_reference_id()

        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                acct = self.conn.execute(
                    "SELECT id, user_id, balance_cents, name FROM accounts WHERE id = ?",
                    (account_id,),
                ).fetchone()
                if acct is None or acct["user_id"] != user_id:
                    raise BankingError("Account not found.", 404)

                new_balance = acct["balance_cents"] + amount_cents
                self.conn.execute(
                    "UPDATE accounts SET balance_cents = ? WHERE id = ?",
                    (new_balance, account_id),
                )
                tx_id = self.conn.execute(
                    """
                    INSERT INTO transactions (reference_id, account_id, tx_type, amount_cents, balance_after_cents, category, description, counterparty, created_at)
                    VALUES (?, ?, 'deposit', ?, ?, ?, ?, 'External ACH', ?)
                    """,
                    (ref_id, account_id, amount_cents, new_balance, clean_cat, clean_desc, now_iso),
                ).lastrowid
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

        return {"reference_id": ref_id, "transaction_id": tx_id, "new_balance_cents": new_balance}

    def withdraw(
        self,
        user_id: int,
        account_id: int,
        amount_cents: int,
        description: str = "ATM / ACH Withdrawal",
        category: str = "Withdrawal",
    ) -> dict[str, Any]:
        if not isinstance(amount_cents, int) or amount_cents <= 0:
            raise BankingError("Withdrawal amount must be greater than $0.00.", 400)

        clean_desc = (description or "ATM / ACH Withdrawal").strip()[:120]
        clean_cat = (category or "Withdrawal").strip()[:40]
        now_iso = _utc_now_iso()
        ref_id = _generate_reference_id()

        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                acct = self.conn.execute(
                    "SELECT id, user_id, balance_cents, name FROM accounts WHERE id = ?",
                    (account_id,),
                ).fetchone()
                if acct is None or acct["user_id"] != user_id:
                    raise BankingError("Account not found.", 404)
                if acct["balance_cents"] < amount_cents:
                    raise BankingError("Insufficient funds for this withdrawal.", 400)

                new_balance = acct["balance_cents"] - amount_cents
                self.conn.execute(
                    "UPDATE accounts SET balance_cents = ? WHERE id = ?",
                    (new_balance, account_id),
                )
                tx_id = self.conn.execute(
                    """
                    INSERT INTO transactions (reference_id, account_id, tx_type, amount_cents, balance_after_cents, category, description, counterparty, created_at)
                    VALUES (?, ?, 'withdrawal', ?, ?, ?, ?, 'External Disbursement', ?)
                    """,
                    (ref_id, account_id, amount_cents, new_balance, clean_cat, clean_desc, now_iso),
                ).lastrowid
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

        return {"reference_id": ref_id, "transaction_id": tx_id, "new_balance_cents": new_balance}

    def transfer(
        self,
        user_id: int,
        from_account_id: int,
        amount_cents: int,
        description: str = "Funds Transfer",
        to_account_id: int | None = None,
        recipient_identifier: str | None = None,
    ) -> dict[str, Any]:
        """Atomically move funds between own accounts or to another Veridian user."""
        if not isinstance(amount_cents, int) or amount_cents <= 0:
            raise BankingError("Transfer amount must be greater than $0.00.", 400)
        if to_account_id is None and not (recipient_identifier and recipient_identifier.strip()):
            raise BankingError("Specify a destination account or recipient email/account number.", 400)

        clean_desc = (description or "Funds Transfer").strip()[:120]
        now_iso = _utc_now_iso()
        ref_id = _generate_reference_id()

        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                src = self.conn.execute(
                    """
                    SELECT a.id, a.user_id, a.name, a.account_number, a.balance_cents, u.full_name, u.email
                    FROM accounts a
                    JOIN users u ON u.id = a.user_id
                    WHERE a.id = ?
                    """,
                    (from_account_id,),
                ).fetchone()
                if src is None or src["user_id"] != user_id:
                    raise BankingError("Source account not found.", 404)

                if to_account_id is not None:
                    dst = self.conn.execute(
                        """
                        SELECT a.id, a.user_id, a.name, a.account_number, a.balance_cents, u.full_name, u.email
                        FROM accounts a
                        JOIN users u ON u.id = a.user_id
                        WHERE a.id = ?
                        """,
                        (to_account_id,),
                    ).fetchone()
                    if dst is None or dst["user_id"] != user_id:
                        raise BankingError("Destination account not found.", 404)
                else:
                    ident = recipient_identifier.strip()
                    if "@" in ident:
                        dst = self.conn.execute(
                            """
                            SELECT a.id, a.user_id, a.name, a.account_number, a.balance_cents, u.full_name, u.email
                            FROM accounts a
                            JOIN users u ON u.id = a.user_id
                            WHERE LOWER(u.email) = LOWER(?)
                            ORDER BY CASE a.account_type WHEN 'checking' THEN 0 ELSE 1 END, a.id ASC
                            LIMIT 1
                            """,
                            (ident,),
                        ).fetchone()
                    else:
                        dst = self.conn.execute(
                            """
                            SELECT a.id, a.user_id, a.name, a.account_number, a.balance_cents, u.full_name, u.email
                            FROM accounts a
                            JOIN users u ON u.id = a.user_id
                            WHERE a.account_number = ?
                            """,
                            (ident,),
                        ).fetchone()
                    if dst is None:
                        raise BankingError("Recipient account or email was not found.", 404)

                if src["id"] == dst["id"]:
                    raise BankingError("Source and destination accounts must be different.", 400)
                if src["balance_cents"] < amount_cents:
                    raise BankingError("Insufficient funds in source account.", 400)

                new_src_balance = src["balance_cents"] - amount_cents
                new_dst_balance = dst["balance_cents"] + amount_cents

                self.conn.execute(
                    "UPDATE accounts SET balance_cents = ? WHERE id = ?",
                    (new_src_balance, src["id"]),
                )
                self.conn.execute(
                    "UPDATE accounts SET balance_cents = ? WHERE id = ?",
                    (new_dst_balance, dst["id"]),
                )

                is_internal = src["user_id"] == dst["user_id"]
                category = "Internal Transfer" if is_internal else "P2P Transfer"
                src_counterparty = dst["name"] if is_internal else f"{dst['full_name']} ({dst['email']})"
                dst_counterparty = src["name"] if is_internal else f"{src['full_name']} ({src['email']})"

                self.conn.execute(
                    """
                    INSERT INTO transactions (reference_id, account_id, tx_type, amount_cents, balance_after_cents, category, description, counterparty, created_at)
                    VALUES (?, ?, 'transfer_out', ?, ?, ?, ?, ?, ?)
                    """,
                    (ref_id, src["id"], amount_cents, new_src_balance, category, clean_desc, src_counterparty, now_iso),
                )
                self.conn.execute(
                    """
                    INSERT INTO transactions (reference_id, account_id, tx_type, amount_cents, balance_after_cents, category, description, counterparty, created_at)
                    VALUES (?, ?, 'transfer_in', ?, ?, ?, ?, ?, ?)
                    """,
                    (ref_id, dst["id"], amount_cents, new_dst_balance, category, clean_desc, dst_counterparty, now_iso),
                )
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

        return {
            "reference_id": ref_id,
            "from_account_id": src["id"],
            "to_account_id": dst["id"],
            "new_source_balance_cents": new_src_balance,
        }

    def update_card(
        self,
        user_id: int,
        card_id: int,
        frozen: bool | None = None,
        daily_limit_cents: int | None = None,
    ) -> dict[str, Any]:
        if daily_limit_cents is not None:
            if not isinstance(daily_limit_cents, int) or daily_limit_cents < 10_000 or daily_limit_cents > 2_500_000:
                raise BankingError("Daily limit must be between $100.00 and $25,000.00.", 400)

        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                card = self.conn.execute(
                    "SELECT id, user_id, frozen, daily_limit_cents FROM cards WHERE id = ?",
                    (card_id,),
                ).fetchone()
                if card is None or card["user_id"] != user_id:
                    raise BankingError("Card not found.", 404)

                next_frozen = int(frozen) if frozen is not None else card["frozen"]
                next_limit = daily_limit_cents if daily_limit_cents is not None else card["daily_limit_cents"]
                self.conn.execute(
                    "UPDATE cards SET frozen = ?, daily_limit_cents = ? WHERE id = ?",
                    (next_frozen, next_limit, card_id),
                )
                updated = self.conn.execute(
                    """
                    SELECT id, account_id, card_number, last4, expiry, cvv, cardholder_name, brand, frozen, daily_limit_cents, created_at
                    FROM cards WHERE id = ?
                    """,
                    (card_id,),
                ).fetchone()
                self.conn.execute("COMMIT")
                return {**dict(updated), "frozen": bool(updated["frozen"])}
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def change_password(self, user_id: int, current_password: str, new_password: str) -> None:
        with self._lock:
            row = self.conn.execute(
                "SELECT id, password_hash FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if row is None:
                raise BankingError("User not found.", 404)
            if not verify_password(current_password, row["password_hash"]):
                raise BankingError("Current password is incorrect.", 401)
            try:
                new_hash = hash_password(new_password)
            except ValueError as exc:
                raise BankingError(str(exc), 400) from exc

            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?",
                    (new_hash, user_id),
                )
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise