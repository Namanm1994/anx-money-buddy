"""SQLite store. One Store per session: a file locally, ':memory:' on the hosted demo.

Only redacted descriptions are stored. The token map lives here so the UI process
and the MCP stdio process share tokens (F13).
"""
from __future__ import annotations

import sqlite3
import threading
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

from fincore.models import AccountKind, Direction, Statement, Transaction, TxnKind
from fincore.parsers.cas import Holding
from fincore.redact import TokenMap

SCHEMA = """
CREATE TABLE IF NOT EXISTS statements (
  file_id TEXT PRIMARY KEY, account_id TEXT, account_kind TEXT, institution TEXT,
  period_start TEXT, period_end TEXT, opening TEXT, closing TEXT, source TEXT,
  format_id TEXT, reconciled INTEGER, gap TEXT, txn_count INTEGER,
  due_date TEXT, min_due TEXT, credit_limit TEXT, currency TEXT
);
CREATE TABLE IF NOT EXISTS transactions (
  id TEXT PRIMARY KEY, file_id TEXT, account_id TEXT, account_kind TEXT, date TEXT,
  description TEXT, amount TEXT, direction TEXT, balance TEXT, kind TEXT,
  category TEXT, merchant TEXT, category_source TEXT
);
CREATE INDEX IF NOT EXISTS ix_txn_date ON transactions(date);
CREATE TABLE IF NOT EXISTS token_map (key TEXT PRIMARY KEY, token TEXT);
CREATE TABLE IF NOT EXISTS holdings (
  scheme TEXT, asset_class TEXT, units TEXT, value TEXT, invested TEXT, sip_monthly TEXT
);
CREATE TABLE IF NOT EXISTS merchant_cache (merchant TEXT PRIMARY KEY, category TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS seen_messages (message_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS llm_cache (key TEXT PRIMARY KEY, payload TEXT);
"""


def _d(v: str | None) -> Decimal | None:
    return Decimal(v) if v not in (None, "") else None


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            have = {r[1] for r in self._conn.execute("PRAGMA table_info(statements)")}
            for col in ("due_date", "min_due", "credit_limit", "currency"):  # migrate older local DBs
                if col not in have:
                    self._conn.execute(f"ALTER TABLE statements ADD COLUMN {col} TEXT")
            self._conn.commit()
        self.token_map = TokenMap()
        self.token_map.load(self._rows("SELECT key, token FROM token_map"))

    # ---------- low level ----------
    def _rows(self, sql: str, params: tuple = ()) -> list[tuple]:
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    def _exec(self, sql: str, params: tuple = ()) -> None:
        with self._lock:
            self._conn.execute(sql, params)
            self._conn.commit()

    def save_token_map(self) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO token_map(key, token) VALUES (?, ?)", list(self.token_map.tokens.items())
            )
            self._conn.commit()

    # ---------- statements ----------
    def has_statement(self, file_id: str) -> bool:
        return bool(self._rows("SELECT 1 FROM statements WHERE file_id=?", (file_id,)))

    def duplicate_statement(self, stmt: Statement) -> str | None:
        """D5 file-level dedup: same account + period + closing balance."""
        rows = self._rows(
            "SELECT file_id FROM statements WHERE account_id=? AND period_start=? AND period_end=? AND closing IS ?",
            (stmt.account_id, stmt.period_start.isoformat(), stmt.period_end.isoformat(),
             str(stmt.closing_balance) if stmt.closing_balance is not None else None),
        )
        return rows[0][0] if rows else None

    def add_statement(self, stmt: Statement) -> int:
        """Insert a statement whose transactions are already categorised AND redacted.
        Row-level multiset dedup against overlapping files (D5, F3). Returns rows added."""
        existing = Counter(
            (r[0], r[1], r[2], r[3]) for r in self._rows(
                "SELECT date, amount, direction, description FROM transactions WHERE account_id=? AND date BETWEEN ? AND ?",
                (stmt.account_id, stmt.period_start.isoformat(), stmt.period_end.isoformat()),
            )
        )
        added = 0
        with self._lock:
            for t in stmt.transactions:
                key = (t.date.isoformat(), str(t.amount), str(t.direction), t.description)
                if existing[key] > 0:
                    existing[key] -= 1
                    continue
                self._conn.execute(
                    "INSERT OR IGNORE INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (t.id, t.file_id, t.account_id, str(t.account_kind), t.date.isoformat(), t.description,
                     str(t.amount), str(t.direction), str(t.balance) if t.balance is not None else None,
                     str(t.kind), t.category, t.merchant, t.category_source),
                )
                added += 1
            self._conn.execute(
                "INSERT OR REPLACE INTO statements VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (stmt.file_id, stmt.account_id, str(stmt.account_kind), stmt.institution,
                 stmt.period_start.isoformat(), stmt.period_end.isoformat(),
                 str(stmt.opening_balance) if stmt.opening_balance is not None else None,
                 str(stmt.closing_balance) if stmt.closing_balance is not None else None,
                 stmt.source, stmt.format_id,
                 None if stmt.reconciled is None else int(stmt.reconciled),
                 str(stmt.reconcile_gap) if stmt.reconcile_gap is not None else None, added,
                 stmt.due_date.isoformat() if stmt.due_date else None,
                 None if stmt.min_due is None else str(stmt.min_due),
                 None if stmt.credit_limit is None else str(stmt.credit_limit), stmt.currency or "INR"),
            )
            self._conn.commit()
        self.save_token_map()
        return added

    def statements(self) -> list[dict]:
        cols = ["file_id", "account_id", "account_kind", "institution", "period_start", "period_end",
                "opening", "closing", "source", "format_id", "reconciled", "gap", "txn_count",
                "due_date", "min_due", "credit_limit", "currency"]
        out = []
        for r in self._rows(f"SELECT {', '.join(cols)} FROM statements ORDER BY account_id, period_start"):
            d = dict(zip(cols, r))
            d["reconciled"] = None if d["reconciled"] is None else bool(d["reconciled"])
            d["currency"] = d["currency"] or "INR"
            out.append(d)
        return out

    # ---------- currencies ----------
    def account_currencies(self) -> dict[str, str]:
        """account_id -> ISO currency of its statements (an account holds one currency)."""
        return {r[0]: (r[1] or "INR") for r in self._rows("SELECT account_id, currency FROM statements")}

    def currencies(self) -> list[str]:
        """Currencies in the data, most transactions first (INR first on a tie)."""
        acct = self.account_currencies()
        counts: Counter = Counter()
        for (account_id, n) in self._rows("SELECT account_id, COUNT(*) FROM transactions GROUP BY account_id"):
            counts[acct.get(account_id, "INR")] += n
        for c in set(acct.values()):
            counts.setdefault(c, 0)
        return sorted(counts, key=lambda c: (-counts[c], c != "INR", c))

    def primary_currency(self) -> str:
        cur = self.currencies()
        return cur[0] if cur else "INR"

    def in_currency(self, currency: str | None = None) -> "CurrencyView":
        """A read view limited to accounts in one currency, so no total ever mixes currencies."""
        return CurrencyView(self, (currency or self.primary_currency()).upper())

    def transactions(self) -> list[Transaction]:
        out = []
        for r in self._rows("SELECT * FROM transactions ORDER BY date, id"):
            t = Transaction(
                account_id=r[2], account_kind=AccountKind(r[3]), date=date.fromisoformat(r[4]),
                description=r[5], amount=Decimal(r[6]), direction=Direction(r[7]), file_id=r[1],
                balance=_d(r[8]), kind=TxnKind(r[9]), category=r[10], merchant=r[11], category_source=r[12],
            )
            t.id = r[0]
            out.append(t)
        return out

    # ---------- holdings ----------
    def set_holdings(self, holdings: list[Holding]) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM holdings")
            self._conn.executemany(
                "INSERT INTO holdings VALUES (?,?,?,?,?,?)",
                [(h.scheme, h.asset_class, str(h.units), str(h.value), str(h.invested), str(h.sip_monthly)) for h in holdings],
            )
            self._conn.commit()

    def holdings(self) -> list[Holding]:
        return [
            Holding(scheme=r[0], asset_class=r[1], units=Decimal(r[2]), value=Decimal(r[3]),
                    invested=Decimal(r[4]), sip_monthly=Decimal(r[5]))
            for r in self._rows("SELECT * FROM holdings ORDER BY scheme")
        ]

    # ---------- caches ----------
    def cache_get(self, key: str) -> str | None:
        rows = self._rows("SELECT payload FROM llm_cache WHERE key=?", (key,))
        return rows[0][0] if rows else None

    def cache_put(self, key: str, payload: str) -> None:
        self._exec("INSERT OR REPLACE INTO llm_cache VALUES (?, ?)", (key, payload))

    def merchant_rules(self) -> dict[str, str]:
        return dict(self._rows("SELECT merchant, category FROM merchant_cache"))

    def put_merchant_rule(self, merchant: str, category: str, source: str) -> None:
        self._exec("INSERT OR REPLACE INTO merchant_cache VALUES (?, ?, ?)", (merchant, category, source))

    def set_categories(self, updates: list[tuple[str, str]], source: str) -> None:
        """updates: (category, txn_id) pairs."""
        if not updates:
            return
        with self._lock:
            self._conn.executemany("UPDATE transactions SET category=?, category_source=? WHERE id=?",
                                   [(c, source, tid) for c, tid in updates])
            self._conn.commit()

    def seen_message(self, message_id: str) -> bool:
        return bool(self._rows("SELECT 1 FROM seen_messages WHERE message_id=?", (message_id,)))

    def mark_seen(self, message_id: str) -> None:
        self._exec("INSERT OR IGNORE INTO seen_messages VALUES (?)", (message_id,))

    def data_version(self) -> str:
        n = self._rows("SELECT COUNT(*), COALESCE(MAX(id), '') FROM transactions")[0]
        h = self._rows("SELECT COUNT(*) FROM holdings")[0][0]
        ai = self._rows("SELECT COUNT(*) FROM transactions WHERE category_source='ai_suggested'")[0][0]
        return f"{n[0]}:{n[1]}:{h}:{ai}"

    def clear(self) -> None:
        with self._lock:
            for table in ("statements", "transactions", "token_map", "holdings", "llm_cache", "merchant_cache"):
                self._conn.execute(f"DELETE FROM {table}")
            self._conn.commit()
        self.token_map = TokenMap()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class CurrencyView:
    """Store proxy for analytics: statements() and transactions() only return accounts in `currency`.
    Everything else (caches, token map, holdings) goes to the underlying store."""

    def __init__(self, store: Store, currency: str):
        self._store = store
        self.currency = currency

    def __getattr__(self, name):
        return getattr(self._store, name)

    def _accounts(self) -> set[str]:
        return {a for a, c in self._store.account_currencies().items() if c == self.currency}

    def statements(self) -> list[dict]:
        return [s for s in self._store.statements() if s["currency"] == self.currency]

    def transactions(self) -> list[Transaction]:
        keep = self._accounts()
        return [t for t in self._store.transactions() if t.account_id in keep]

    def other_currencies(self) -> list[str]:
        return [c for c in self._store.currencies() if c != self.currency]

    def in_currency(self, currency: str | None = None) -> "CurrencyView":
        return self._store.in_currency(currency or self.currency)
