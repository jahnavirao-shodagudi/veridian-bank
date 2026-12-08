# Veridian Bank

Full-stack digital banking web application featuring a marketing landing page, interactive APY yield calculator, authenticated banking dashboard, and a zero-dependency Python + SQLite REST backend.

## Features

- **Landing Page & Yield Simulator**: Responsive fintech landing page with an interactive 4.65% APY vs. 0.45% APY compounding calculator.
- **Authentication & Sessions**: PBKDF2-HMAC-SHA256 salted password hashing and SHA-256 hashed `HttpOnly` session cookies.
- **Checking, High-Yield Savings & Goal Vaults**: Create sub-accounts, reveal/mask 10-digit account numbers, and monitor real-time consolidated liquidity.
- **Atomic Money Movement**: Deposits, withdrawals, internal transfers, and peer-to-peer (P2P) transfers by email or account number executed inside serialized SQLite `BEGIN IMMEDIATE` transactions.
- **Transactions Ledger & CSV Export**: Search and filter transactions by account, type, description, counterparty, or reference ID, and export statements as CSV.
- **Virtual Visa Card Controls**: Reveal card number/CVV, freeze/unfreeze cards immediately, and adjust daily spending limits.

## Project Structure

```text
veridian-bank/
├── backend/
│   ├── __init__.py
│   ├── auth.py        # PBKDF2 password hashing & session token helpers
│   ├── db.py          # SQLite schema, demo seeding, atomic banking operations
│   └── server.py      # ThreadingHTTPServer REST API & static file server
├── public/
│   ├── index.html     # Landing page, auth modal, and dashboard UI
│   ├── styles.css     # Responsive styles
│   └── app.js         # Client application & API integration
└── tests/
    └── test_banking.py
```

## Quick Start

Requires **Python 3.11+** (no external packages needed).

```bash
python -m backend.server
```

Then open **http://127.0.0.1:8080** in your browser.

### Demo Accounts

- **Primary Demo User**: `demo@veridian.bank` / `VeridianDemo123!` (or click **Try Interactive Demo** on the landing page)
- **Seeded P2P Recipient**: `elena@veridian.bank` (Account `4829209901`)

## Running Tests

```bash
python -m unittest discover -s tests -v
```