"""ICICI and HDFC statement parsers (savings accounts and credit cards), from PDF text.

Built from the banks' standard netbanking / e-statement layouts. Real PDFs differ
between products and years, so the parsers lean on things every layout shares
instead of on column positions (pdfplumber text loses columns anyway):

* A transaction starts on a line that begins with a date (optionally after a serial
  number). Lines without a date are continuation lines (wrapped narration).
* Amounts always have exactly two decimals ("1,23,456.50"); reward points, counts,
  cheque and reference numbers do not, so they are ignored.
* Savings rows end with "<amount> <balance>". The direction comes from how the
  running balance moved, which works whatever the column order. Rows where the
  balance does not move by the amount are flagged in warnings.
* Card rows end with "<amount>" plus "Cr"/"CR" (or a leading "+") for credits.
* Card due date, minimum due, total due and credit limit are read from labelled
  summary fields, either "Label: value" on one line or a label row followed by a
  value row (HDFC style).

Anything the parser cannot read is left as None and reconciliation (pipeline)
flags the file rather than guessing.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal

from fincore.models import AccountKind, Direction, Statement, Transaction
from fincore.money import ZERO, to_decimal
from fincore.parsers.base import ParseError, StatementParser, register
from fincore.parsers.synthetic import account_label

_MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*"
_DATE = rf"(?:\d{{1,2}}[/-]\d{{1,2}}[/-]\d{{2,4}}|\d{{1,2}}[- ]{_MON}[- ,]+\d{{2,4}}|{_MON}\s+\d{{1,2}},?\s+\d{{4}})"
DATE_RE = re.compile(_DATE, re.I)
# ICICI cards print a side panel of offers ("10%", "Dining-15%") that pdf text puts in front of some rows
_ROW_START = re.compile(rf"^\s*(?:\S*\d%\s+){{0,3}}(?:\d{{1,4}}\s+)?({_DATE})\b", re.I)
# ...or any side-panel text: a date followed by an 11-digit transaction serial is a row wherever it starts
_ROW_SERIAL = re.compile(rf"(?:^|\s)(\d{{2}}/\d{{2}}/\d{{4}})\s+\d{{10,12}}\s")
# exactly two decimals; optional Cr/Dr suffix; optional leading + (HDFC card credits)
AMOUNT_RE = re.compile(r"(?<![\w.,/])(\+\s*)?(?:[C₹`]\s*)?(\d{1,3}(?:,\d{2,3})*\.\d{2}|\d+\.\d{2})(\s?(?:Cr|CR|cr|Dr|DR|dr)\b)?(?![\d,])")
_LONG_DIGITS = re.compile(r"(?<!\S)[A-Za-z]{0,2}\d{9,}(?!\S)")  # standalone ref / cheque numbers
_DATE_FORMATS = ("%d/%m/%y", "%d/%m/%Y", "%d-%m-%Y", "%d-%m-%y", "%d-%b-%Y", "%d-%b-%y",
                 "%d %b %Y", "%d %b %y", "%d %B %Y", "%d-%B-%Y", "%d %b, %Y",
                 "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y")

# lines that are page furniture, not wrapped narration
_NOISE = re.compile(
    r"^\s*(page\s*\d|page no|date\s+(narration|transaction|&|value|mode|sern)|s\s*no\.?\s|"
    r"value\s+date|statement of (account|transactions)|hdfc bank|icici bank|"
    r"\*?\s*closing balance includes|contents of this statement|this is a computer|"
    r"registered office|generated (on|by)|domestic transactions|international transactions|"
    r"transaction details|for any (queries|query)|customer care|www\.)",
    re.I,
)
# where the transaction table ends (summary/footer)
_END = re.compile(r"^\s*(statement summary|\*{0,6}\s*end of statement|summary of (your )?account|"
                  r"reward points summary|important (messages|information)|total\b)", re.I)


def parse_date(raw: str) -> date:
    text = re.sub(r"\s+", " ", raw.strip().replace(",", ", ")).replace(" ,", ",")
    text = re.sub(r"(?i)\bsept\b", "Sep", text)
    for fmt in _DATE_FORMATS:
        for candidate in (text, text.replace(", ", " ")):
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue
    raise ParseError(f"unrecognised date {raw!r}")


def _amounts(line: str) -> list[tuple[Decimal, bool]]:
    """Amounts in a line as (value, is_credit_marker). Dr balances come back negative."""
    out = []
    for m in AMOUNT_RE.finditer(line):
        value = to_decimal(m.group(2))
        suffix = (m.group(3) or "").strip().lower()
        if suffix == "dr":
            value = -value
        out.append((value, suffix == "cr" or bool(m.group(1))))
    return out


def _clean(fragment: str) -> str:
    text = DATE_RE.sub(" ", fragment)
    text = AMOUNT_RE.sub(" ", text)
    text = _LONG_DIGITS.sub(" ", text)
    text = re.sub(r"^\s*\d{1,4}\s+", " ", text)  # serial number
    return re.sub(r"\s+", " ", text).strip(" |")


def _description(lines: list[str], joiner: str = " ") -> str:
    """First line's narration plus wrapped continuation lines.

    HDFC wraps narration at a fixed width, cutting words and UPI strings mid-way,
    so its fragments are joined with no space (joiner="")."""
    parts = [_clean(ln) for ln in lines]
    return joiner.join(p for p in parts if p).strip(" -|")


def _blocks(text: str) -> list[tuple[date, list[str]]]:
    """Group lines into (date, joined text) blocks, one per transaction row.

    Rows are only read after the first transaction-table header, so date-led
    summary value rows above the table (card due date row) are not mistaken for
    transactions. Without a recognisable header the whole text is scanned."""
    lines = text.splitlines()
    first_header = next((i for i, ln in enumerate(lines) if _TABLE_HEADER.search(ln.lower())), None)
    if first_header is not None:
        lines = lines[first_header + 1:]
    blocks: list[tuple[date, list[str]]] = []
    started = False
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip():
            continue
        if started and _END.match(line):
            # a later page can carry on the table under its own header (ICICI cards): resume there
            nxt = next((j for j in range(i, len(lines)) if _TABLE_HEADER.search(lines[j].lower())), None)
            if nxt is None:
                break
            i, started = nxt + 1, False
            continue
        m = _ROW_START.match(line) or _ROW_SERIAL.search(line)
        if m:
            try:
                d = parse_date(m.group(1))
            except ParseError:
                d = None
            if d is not None:
                blocks.append((d, [line[m.start(1):]]))
                started = True
                continue
        if started and blocks and not _NOISE.match(line) and not _looks_like_label_row(line):
            blocks[-1][1].append(line)
    return [(d, lines) for d, lines in blocks]


def _looks_like_label_row(line: str) -> bool:
    low = line.lower()
    return any(k in low for k in ("opening balance", "closing balance", "payment due date", "total dues",
                                   "minimum amount due", "credit limit", "dr count", "statement date"))


# ---------- labelled summary fields ----------

def _value_tokens(line: str) -> list[str]:
    """Dates and amounts in reading order."""
    pat = re.compile(rf"({_DATE})|(\d{{1,3}}(?:,\d{{2,3}})*\.\d{{2}}|\d+\.\d{{2}})", re.I)
    return [m.group(0) for m in pat.finditer(line)]


def field_value(text: str, labels: list[str], want: str) -> str | None:
    """Find the value for any of `labels`. want = 'date' or 'amount'.

    Tries "Label : value" on the same line first, then a label row followed by a
    value row, mapping by the label's position among the labelled columns."""
    lines = text.splitlines()
    is_date = want == "date"
    for i, line in enumerate(lines):
        low = line.lower()
        if _TABLE_HEADER.search(low) or low.lstrip().startswith("*"):
            continue
        for label in labels:
            pos = low.find(label.lower())
            if pos < 0:
                continue
            after = line[pos + len(label):]
            toks = _value_tokens(after)
            # same line, value right after the label (not separated by another label)
            if toks:
                first = toks[0]
                between = after[: after.find(first)]
                if not re.search(r"[A-Za-z]{4,}", between.replace("Rs", "").replace("INR", "")):
                    if bool(DATE_RE.fullmatch(first)) == is_date:
                        return first
            # label row + value row
            for nxt in lines[i + 1:i + 3]:
                vals = _value_tokens(nxt)
                if not vals:
                    continue
                cols = [c for c in _label_columns(line) if c[1] not in _COUNT_LABELS]
                idx = next((k for k, (_, lab) in enumerate(cols) if lab == label.lower()), None)
                if idx is not None and idx < len(vals) and bool(DATE_RE.fullmatch(vals[idx])) == is_date:
                    return vals[idx]
                typed = [v for v in vals if bool(DATE_RE.fullmatch(v)) == is_date]
                if len(cols) <= 1 and typed:
                    return typed[0]
                break
    return None


_KNOWN_LABELS = ["payment due date", "total dues", "total amount due", "minimum amount due", "credit limit",
                 "available credit limit", "available cash limit", "statement date", "opening balance",
                 "previous balance", "closing balance", "closing bal", "debits", "credits", "dr count", "cr count",
                 "previous statement dues", "payments/credits received", "purchases/debit", "finance charges"]


_COUNT_LABELS = {"dr count", "cr count"}
_TABLE_HEADER = re.compile(r"narration|withdrawal|transaction remarks|particulars|transaction description|transaction details")


def _label_columns(line: str) -> list[tuple[int, str]]:
    low = line.lower()
    found: list[tuple[int, str]] = []
    for lab in sorted(_KNOWN_LABELS, key=len, reverse=True):
        start = 0
        while (pos := low.find(lab, start)) >= 0:
            if not any(p <= pos < p + len(other) for p, other in found):
                found.append((pos, lab))
            start = pos + 1
    found.sort()
    return found


def _first(text: str, pattern: str) -> str | None:
    m = re.search(pattern, text, re.I)
    return m.group(1) if m else None


def _account_digits(text: str, card: bool) -> str:
    if card:
        raw = _first(text, r"card\s*(?:no|number)\.?\s*:?\s*([\dXx* ]{12,23})") or \
            _first(text, r"\b(\d{4}\s?[Xx*]{2,4}\s?[Xx*]{4}\s?\d{4})\b") or \
            _first(text, r"\b(\d{4}[Xx*]{6,8}\d{4})\b")
    else:
        raw = _first(text, r"(?:a/?c|account)\s*(?:no|number)?\.?\s*:?\s*([\dXx*]{6,20})")
    return raw or "0000"


def _period(text: str, rows: list[date]) -> tuple[date, date]:
    m = re.search(rf"(?:from|period)\s*:?\s*({_DATE})\s*(?:to|-)\s*({_DATE})", text, re.I)
    if m:
        try:
            return parse_date(m.group(1)), parse_date(m.group(2))
        except ParseError:
            pass
    if not rows:
        raise ParseError("no transactions found")
    return min(rows), max(rows)


# ---------- savings ----------

_CREDIT_HINTS = re.compile(r"\b(salary|sal\b|neft cr|imps cr|by transfer|interest|int\.pd|int pd|refund|reversal|cashback|deposit|credit)\b", re.I)


def parse_savings(text: str, file_id: str, institution: str, joiner: str = " ") -> Statement:
    account_id = account_label(AccountKind.SAVINGS, _account_digits(text, card=False))
    opening = _summary_amount(text, ["opening balance"])
    closing = _summary_amount(text, ["closing balance", "closing bal"])
    stmt_warnings: list[str] = []
    txns: list[Transaction] = []
    prev = opening
    for d, lines in _blocks(text):
        block = " ".join(lines)
        # the dated line's own amount and balance win: wrapped lines can carry "Tax:12.50" or interest notes
        own = [v for v, _ in _amounts(lines[0])]
        amts = own if len(own) >= 2 else [v for v, _ in _amounts(block)]
        desc = _description(lines, joiner)
        if len(amts) == 1 and re.search(r"\b(b/f|opening balance|balance brought forward)\b", block, re.I):
            prev = opening = amts[0] if opening is None else opening
            continue
        if len(amts) < 2:
            stmt_warnings.append(f"Skipped a row on {d.isoformat()} with no amount/balance.")
            continue
        balance = amts[-1]
        # withdrawal/deposit columns; some layouts print 0.00 in the empty one
        candidates = [abs(a) for a in amts[:-1] if a != ZERO]
        if not candidates:
            continue
        amount = candidates[-1]
        if prev is not None:
            moved = abs(balance - prev)
            match = next((c for c in reversed(candidates) if c == moved), None)
            if match is not None:
                amount = match
        if prev is not None and abs(balance - prev) == amount:
            direction = Direction.CREDIT if balance > prev else Direction.DEBIT
        else:
            direction = Direction.CREDIT if _CREDIT_HINTS.search(desc) else Direction.DEBIT
            if prev is not None:
                stmt_warnings.append(f"Balance did not move by the amount on {d.isoformat()}; direction guessed.")
        if prev is None and opening is None:
            opening = balance - amount if direction == Direction.CREDIT else balance + amount
        txns.append(Transaction(account_id=account_id, account_kind=AccountKind.SAVINGS, date=d, description=desc,
                                amount=amount, direction=direction, balance=balance, file_id=file_id))
        prev = balance
    if not txns:
        raise ParseError("no transactions found")
    if closing is None:
        closing = txns[-1].balance
    start, end = _period(text, [t.date for t in txns])
    stmt = Statement(file_id=file_id, account_id=account_id, account_kind=AccountKind.SAVINGS, institution=institution,
                     period_start=start, period_end=end, opening_balance=opening, closing_balance=closing,
                     transactions=txns)
    stmt.warnings.extend(stmt_warnings[:5])
    _check_summary_totals(stmt, text)
    return stmt


def _check_summary_totals(stmt: Statement, text: str) -> None:
    """Compare row totals with the printed statement summary (HDFC: Debits / Credits; ICICI: TOTAL row)."""
    dr = sum((t.amount for t in stmt.transactions if t.direction == Direction.DEBIT), ZERO)
    cr = sum((t.amount for t in stmt.transactions if t.direction == Direction.CREDIT), ZERO)
    printed_dr = _summary_amount(text, ["debits"])
    printed_cr = _summary_amount(text, ["credits"])
    if printed_dr is None and printed_cr is None:
        m = re.search(r"^\s*total\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})\s*$", text, re.I | re.M)
        if m:  # ICICI: TOTAL <deposits> <withdrawals>
            printed_cr, printed_dr = to_decimal(m.group(1)), to_decimal(m.group(2))
    for label, got, printed in (("debits", dr, printed_dr), ("credits", cr, printed_cr)):
        if printed is not None and got != printed:
            stmt.warnings.append(f"Row {label} add up to {got} but the statement summary says {printed}; "
                                 "a row may be missing or misread.")


def _summary_amount(text: str, labels: list[str]) -> Decimal | None:
    raw = field_value(text, labels, "amount")
    return to_decimal(raw) if raw else None


# ---------- cards ----------

_CARD_SKIP = re.compile(r"\b(previous balance|opening balance|total dues|minimum amount)\b", re.I)


# Summary printed as a row of labels with the values on the next line, in the same order (Axis):
#   Total Payment Due | Minimum Payment Due | Statement Period | Payment Due Date | Statement Generation Date
#   71,083.66 Dr      | 3,892.00 Dr         | 12/06/2026 - 10/07/2026 | 30/07/2026 | 10/07/2026
_CR_WORD = re.compile(r"\bcr\b", re.I)
_SUMMARY_LABELS = [("total payment due", "total", 1, "amount"), ("total amount due", "total", 1, "amount"),
                   ("minimum payment due", "min", 1, "amount"), ("minimum amount due", "min", 1, "amount"),
                   ("statement period", "period", 2, "date"), ("payment due date", "due", 1, "date"),
                   ("statement generation date", "generated", 1, "date"), ("statement date", "generated", 1, "date")]


def _card_summary_rows(stmt: Statement, text: str) -> None:
    lines = text.splitlines()[:80]
    for i, line in enumerate(lines[:-1]):
        low = line.lower()
        found, taken = [], []
        for label, key, n, kind in _SUMMARY_LABELS:
            pos = low.find(label)
            if pos >= 0 and not any(a <= pos < b for a, b in taken):
                found.append((pos, key, n, kind))
                taken.append((pos, pos + len(label)))
        if len(found) < 3 or not any(k == "total" for _, k, _, _ in found):
            continue
        values = lines[i + 1]
        amounts = [abs(v) for v, _ in _amounts(values)]
        dates = []
        for m in DATE_RE.finditer(values):
            try:
                dates.append(parse_date(m.group(0)))
            except ParseError:
                pass
        got: dict = {}
        for _, key, n, kind in sorted(found):
            pool = amounts if kind == "amount" else dates
            if len(pool) < n:
                return
            got[key] = pool[:n] if n > 1 else pool[0]
            del pool[:n]
        if "total" in got:
            stmt.closing_balance = got["total"]
        if "min" in got:
            stmt.min_due = got["min"]
        if "due" in got:
            stmt.due_date = got["due"]
        if "period" in got:
            stmt.period_start, stmt.period_end = got["period"]
        return
    # ICICI: "Previous Balance  Purchases / Charges  Cash Advances  Payments / Credits", the four values on the
    # next line. A "CR" balance is money the bank owes you: it counts as negative dues.
    all_lines = text.splitlines()
    for i, line in enumerate(all_lines[:-1]):
        low = line.lower()
        if "previous balance" in low and "payments" in low and "cash advance" in low:
            vals = next((_amounts(ln) for ln in all_lines[i + 1:i + 3] if len(_amounts(ln)) == 4), None)
            if vals:
                head = next(ln for ln in all_lines[i + 1:i + 3] if len(_amounts(ln)) == 4)
                first = AMOUNT_RE.search(head)
                credit_balance = bool(first and _CR_WORD.match(head[first.end():].lstrip()))
                stmt.opening_balance = -abs(vals[0][0]) if credit_balance else abs(vals[0][0])
                total = stmt.closing_balance
                for ln in all_lines[:80]:  # "₹2,000.00 CR = + + -" under "Total Amount due"
                    if ln.rstrip().endswith("-") and "=" in ln and len(_amounts(ln)) == 1:
                        v, _ = _amounts(ln)[0]
                        total = -abs(v) if _CR_WORD.search(ln) else abs(v)
                if total is not None:
                    stmt.closing_balance = total
            return
    # HDFC (2026): "PREVIOUS STATEMENT DUES - PAYMENTS + PURCHASES + CHARGES = TOTAL AMOUNT DUE", values below
    for i, line in enumerate(lines):
        low = line.lower()
        if "previous statement dues" in low and "total amount due" in low:
            near = lines[i + 1:i + 5]
            eq = next((ln for ln in near if ln.rstrip().endswith("=") and len(_amounts(ln)) >= 3), None)
            single = next((ln for ln in near if len(_amounts(ln)) == 1), None)
            if eq:
                stmt.opening_balance = abs(_amounts(eq)[0][0])
            if single:
                stmt.closing_balance = abs(_amounts(single)[0][0])
            for j, ln in enumerate(lines):  # "TOTAL CREDIT LIMIT ..." then "₹3,17,000 ₹2,69,276 ₹1,26,800" (no paise)
                if "total credit limit" in ln.lower():
                    for nxt in lines[j + 1:j + 5]:
                        whole = re.findall(r"(?:^|\s)[C₹`]?(\d{1,3}(?:,\d{2,3})+|\d{4,})(?=\s|$)", nxt)
                        if len(whole) >= 2 and not _amounts(nxt):
                            stmt.credit_limit = to_decimal(whole[0].replace(",", ""))
                            break
                    break
            for j, ln in enumerate(lines):  # "... MINIMUM DUE DUE DATE" / "₹2,390.00 21 Dec, 2026"
                lj = ln.lower()
                if "minimum due" in lj and lj.rstrip().endswith("due date") and j + 1 < len(lines):
                    vals = _amounts(lines[j + 1])
                    dm = DATE_RE.search(lines[j + 1])
                    if vals:
                        stmt.min_due = abs(vals[0][0])
                    if dm:
                        try:
                            stmt.due_date = parse_date(dm.group(0))
                        except ParseError:
                            pass
                    break
            if stmt.closing_balance is not None and any("Total amount due not found" in w for w in stmt.warnings):
                stmt.warnings = [w for w in stmt.warnings if "Total amount due not found" not in w]
            return


def _card_row_lines(lines: list[str]) -> list[str]:
    """The dated line plus at most two short wrapped lines. A page's last row is followed by footer prose
    (cheque instructions, fee tables) that must not become part of a merchant name."""
    out = lines[:1]
    for ln in lines[1:3]:
        if len(ln) > 60 or re.search(r"[.:;]\s+[A-Z]|\bstatement\b|\bpage\b", ln, re.I):
            break
        out.append(ln)
    return out


def parse_card(text: str, file_id: str, institution: str) -> Statement:
    account_id = account_label(AccountKind.CARD, _account_digits(text, card=True))
    txns: list[Transaction] = []
    for d, lines in _blocks(text):
        block = " ".join(lines)
        if _CARD_SKIP.search(block):
            continue
        # the dated line's own amount wins: the last row of a page can swallow footer lines full of numbers
        amts = _amounts(lines[0]) or _amounts(block)
        if not amts:
            continue
        value, credit = amts[-1]
        amount = abs(value)
        if amount == ZERO:
            continue
        txns.append(Transaction(account_id=account_id, account_kind=AccountKind.CARD, date=d,
                                description=_description(_card_row_lines(lines)), amount=amount,
                                direction=Direction.CREDIT if credit else Direction.DEBIT, file_id=file_id))
    if not txns:
        raise ParseError("no transactions found")
    stmt_date = field_value(text, ["statement date"], "date")
    rows = [t.date for t in txns]
    start, end = _period(text, rows)
    if stmt_date and not re.search(r"(?:from|period)\s*:?\s*\d", text, re.I):
        end = parse_date(stmt_date)
    stmt = Statement(
        file_id=file_id, account_id=account_id, account_kind=AccountKind.CARD, institution=institution,
        period_start=start, period_end=end,
        opening_balance=_summary_amount(text, ["previous statement dues", "previous balance", "opening balance"]),
        closing_balance=_summary_amount(text, ["total dues", "total amount due"]),
        transactions=txns,
    )
    due = field_value(text, ["payment due date", "due date"], "date")
    stmt.due_date = parse_date(due) if due else None
    stmt.min_due = _summary_amount(text, ["minimum amount due"])
    stmt.credit_limit = _summary_amount(text, ["credit limit (including cash)", "total credit limit", "credit limit"])
    _card_summary_rows(stmt, text)
    if stmt.closing_balance is None:
        stmt.warnings.append("Total amount due not found on the card statement.")
    return stmt


# ---------- detection + registration ----------

def _is_card(low: str) -> bool:
    # HDFC (2026 layout) prints "MINIMUM DUE" / "DUE DATE"; Axis "Minimum Payment Due" / "Payment Due Date"
    return ("credit card" in low and "due date" in low
            and any(k in low for k in ("minimum amount due", "minimum payment due", "minimum due")))


class _Bank(StatementParser):
    bank = ""
    institution = ""

    def _mentions_bank(self, low: str) -> bool:
        # the letterhead decides: an Axis statement full of "UPI/.../HDFC" notes is not an HDFC statement
        return letterhead_bank(low) == self.bank


class HdfcCardParser(_Bank):
    format_id, label, bank, institution = "hdfc_card", "HDFC Bank credit card statement", "hdfc", "HDFC Bank"

    def detect(self, text: str) -> bool:
        low = text[:6000].lower()
        return self._mentions_bank(low) and _is_card(low)

    def parse(self, text: str, file_id: str) -> Statement:
        return parse_card(text, file_id, self.institution)


class IciciCardParser(HdfcCardParser):
    format_id, label, bank, institution = "icici_card", "ICICI Bank credit card statement", "icici", "ICICI Bank"


class HdfcSavingsParser(_Bank):
    format_id, label, bank, institution = "hdfc_savings", "HDFC Bank account statement", "hdfc", "HDFC Bank"
    markers = ("withdrawal amt", "narration", "closing balance")
    joiner = ""  # fixed-width wrapped narration

    def detect(self, text: str) -> bool:
        low = text[:6000].lower()
        return self._mentions_bank(low) and not _is_card(low) and sum(m in low for m in self.markers) >= 2

    def parse(self, text: str, file_id: str) -> Statement:
        return parse_savings(text, file_id, self.institution, self.joiner)


# ICICI remarks: "<payee name> UPI/<payee, cut>/<vpa>/<note>/<bank> <BANK>/<ref>/<txn id> <id tail>"
_ICICI_UPI = re.compile(r"^(?P<lead>[^/]*?)\s*UPI/(?P<payee>[^/]*)/(?P<vpa>[^/\s]*)/?(?P<rest>.*)$")
_ICICI_REF = re.compile(r"\s*\S*/(?P<ref>\d{9,})/\S*(?:\s+[A-Za-z0-9]{1,12})*\s*$")


def icici_upi(desc: str) -> str:
    """Rewrite an ICICI UPI remark into UPI/<ref>/<payee>/<vpa>/<note>, the form categorisation and masking read.
    The full payee name (the line above the mode line) wins over the cut one; the bank txn id is dropped."""
    m = _ICICI_UPI.match(desc)
    if not m:
        return desc
    rest, ref = m.group("rest"), ""
    r = _ICICI_REF.search(rest)
    if r:
        ref, rest = r.group("ref"), rest[:r.start()]
    payee = (m.group("lead") or m.group("payee")).strip()
    note = rest.strip(" /")
    return "/".join(["UPI", ref, payee, m.group("vpa")] + ([note] if note else []))


_ICICI_TABLE = re.compile(r"(?i)statement of transactions in .*?account\s*(?:number)?\s*:?\s*([X\d]{6,})")
_SUBTOTAL = re.compile(r"(?i)^\s*total\s*:")


def icici_account_sections(text: str) -> dict[str, str]:
    """Account number -> that account's text: the preamble (header lines) plus every table section
    headed "Statement of Transactions in ... Account <n>", with per-page "Total:" subtotal rows removed."""
    lines = text.splitlines()
    starts = [(i, m.group(1)) for i, ln in enumerate(lines) if (m := _ICICI_TABLE.search(ln))]
    if not starts:
        return {}
    preamble = [ln for ln in lines[:starts[0][0]] if not _SUBTOTAL.match(ln)]
    out: dict[str, list[str]] = {}
    for n, (i, acct) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        body = lines[i:end]
        cut = next((k for k, ln in enumerate(body) if _SUBTOTAL.match(ln)), None)
        out.setdefault(acct, list(preamble) if acct not in out else [])
        out[acct].extend(body[:cut] if cut is not None else body)
    return {a: "\n".join(ls) for a, ls in out.items()}


class IciciSavingsParser(HdfcSavingsParser):
    format_id, label, bank, institution = "icici_savings", "ICICI Bank account statement", "icici", "ICICI Bank"
    joiner = " "
    markers = ("transaction remarks", "withdrawal amount", "deposit amount", "particulars", "withdrawals", "deposits",
               "balance")

    def parse(self, text: str, file_id: str) -> Statement:
        sections = icici_account_sections(text)
        if not sections:
            stmt = super().parse(text, file_id)
        else:
            # One file can hold several accounts, each table cut by per-page "Total:" rows. Parse the busiest
            # account (pages joined, subtotal rows dropped) and say which others were left out.
            parsed = []
            for acct, body in sections.items():
                try:
                    st = super().parse(body, file_id)
                except ParseError:
                    continue
                label = account_label(AccountKind.SAVINGS, acct[-4:])
                st.account_id = label
                for t in st.transactions:
                    t.account_id = label
                parsed.append(st)
            if not parsed:
                raise ParseError("no transactions found")
            parsed.sort(key=lambda s: len(s.transactions), reverse=True)
            stmt = parsed[0]
            for other in parsed[1:]:
                stmt.warnings.append(f"This file also has account ending {other.account_id[-4:]} "
                                     f"({len(other.transactions)} rows); only the account with the most rows was imported.")
        for t in stmt.transactions:
            t.description = icici_upi(t.description)
        return stmt


# ---------- more Indian banks: one table reader, told apart by the letterhead ----------
# Built from the banks' published statement layouts, not yet from real statements (VERIFIED = False).
# Every one reads the same date-led rows with a running balance, so a wrong guess shows up as a
# reconciliation gap, never as silently wrong totals.
# (format id, label, institution, names as printed in the letterhead, card product name)
OTHER_BANKS = [
    ("sbi", "State Bank of India", "SBI", ("state bank of india", "sbi"), "sbi card"),
    ("axis", "Axis Bank", "Axis Bank", ("axis bank",), "axis bank"),
    ("kotak", "Kotak Mahindra Bank", "Kotak Mahindra Bank", ("kotak mahindra bank", "kotak"), "kotak"),
    ("idfc", "IDFC FIRST Bank", "IDFC FIRST Bank", ("idfc first bank", "idfc bank"), "idfc first"),
    ("yes", "YES BANK", "YES BANK", ("yes bank",), "yes bank"),
    ("bob", "Bank of Baroda", "Bank of Baroda", ("bank of baroda", "bob financial"), "bobcard"),
    ("pnb", "Punjab National Bank", "Punjab National Bank", ("punjab national bank",), "pnb"),
]
_ALL_BANK_NAMES = [(n, key) for key, _, _, names, _ in OTHER_BANKS for n in names] + \
    [("hdfc bank", "hdfc"), ("hdfcbank", "hdfc"), ("hdfc", "hdfc"), ("icici bank", "icici"), ("icicibank", "icici"),
     ("icici", "icici")]
_TABLE_WORDS = (("balance",), ("withdrawal", "debit", "dr"), ("deposit", "credit", "cr"))


def letterhead_bank(text: str) -> str | None:
    """The bank named first in the header, above the transaction table (rows name other banks in UPI notes)."""
    lines = text[:6000].splitlines()
    cut = next((i for i, ln in enumerate(lines) if _TABLE_HEADER.search(ln.lower())), min(len(lines), 25))
    top = "\n".join(lines[:cut]).lower()
    hits = [(m.start(), key) for name, key in _ALL_BANK_NAMES
            for m in [re.search(rf"\b{re.escape(name)}\b", top)] if m]
    if hits:
        return min(hits)[1]
    # ICICI cards print the bank only as a logo up top; the text names it as "ICICI Bank Credit Card" lower down
    low = text[:6000].lower()
    hits = [(m.start(), key) for name, key in _ALL_BANK_NAMES
            for m in [re.search(rf"\b{re.escape(name)}(?: bank)? credit card\b", low)] if m]
    return min(hits)[1] if hits else None


def _has_table(low: str) -> bool:
    return all(any(re.search(rf"\b{w}(?:s|\b)", low) for w in group) for group in _TABLE_WORDS)


class OtherBankSavingsParser(StatementParser):
    verified = False

    def __init__(self, key: str, label: str, institution: str):
        self.key, self.institution = key, institution
        self.format_id, self.label = f"{key}_savings", f"{label} account statement"

    def detect(self, text: str) -> bool:
        low = text[:6000].lower()
        return letterhead_bank(text) == self.key and not _is_card(low) and _has_table(low)

    def parse(self, text: str, file_id: str) -> Statement:
        stmt = parse_savings(text, file_id, self.institution, " ")
        stmt.warnings.append(f"{self.institution} support is new and not yet tested on a real statement; "
                             "check the totals badge.")
        return stmt


class OtherBankCardParser(StatementParser):
    verified = False

    def __init__(self, key: str, label: str, institution: str, product: str):
        self.key, self.institution, self.product = key, institution, product
        self.format_id, self.label = f"{key}_card", f"{label} credit card statement"

    def detect(self, text: str) -> bool:
        low = text[:6000].lower()
        return _is_card(low) and (letterhead_bank(text) == self.key or self.product in low[:2500])

    def parse(self, text: str, file_id: str) -> Statement:
        stmt = parse_card(text, file_id, self.institution)
        stmt.warnings.append(f"{self.institution} card support is new and not yet tested on a real statement.")
        return stmt


class IndianBankSavingsParser(StatementParser):
    """Any other Indian bank: date-led rows with a running balance, under an Indian header (IFSC / INR / ₹)."""
    format_id, label, verified = "indian_bank_savings", "Indian bank account statement (generic)", False

    def detect(self, text: str) -> bool:
        low = text[:6000].lower()
        # a quiet month can have a single row: then the opening/closing balance summary must be there
        rows = len(_blocks(text))
        return (bool(re.search(r"\bifsc\b|\binr\b|₹|\bneft\b|\bupi\b", low)) and not _is_card(low)
                and _has_table(low) and (rows >= 2 or (rows == 1 and "opening balance" in low
                                                       and "closing balance" in low)))

    def parse(self, text: str, file_id: str) -> Statement:
        stmt = parse_savings(text, file_id, "Bank (India)", " ")
        stmt.warnings.append("Bank not recognised: read with the generic Indian statement reader.")
        return stmt


def register_generic() -> None:
    """After every named bank (Indian and European), before the CSV/CAMT/MT940 fallbacks."""
    register(IndianBankSavingsParser())


for _p in (HdfcCardParser(), IciciCardParser(), HdfcSavingsParser(), IciciSavingsParser()):
    register(_p)
for _key, _label, _inst, _names, _product in OTHER_BANKS:
    register(OtherBankCardParser(_key, _label, _inst, _product))
    register(OtherBankSavingsParser(_key, _label, _inst))
