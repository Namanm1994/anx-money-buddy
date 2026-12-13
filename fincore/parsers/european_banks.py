"""European bank statements: 13 banks as plug-ins plus generic fallbacks.

Banks (CSV exports from online banking; Deutsche Bank / Commerzbank / ING DE also as PDF):
    Deutsche Bank, ING (Germany and Netherlands), Commerzbank, BNP Paribas, Santander (Spain),
    N26, Revolut, Sparkasse, Rabobank, ABN AMRO (TXT export), Société Générale, Barclays (UK),
    Monzo (UK). The last six are marked unverified until checked against a real export.
Generic fallbacks, tried after every bank parser:
    CAMT.053 XML (ISO 20022 statement every SEPA bank can export), MT940 (SWIFT text export),
    and a heuristic CSV reader (finds date / description / amount or debit+credit columns in
    English, German, French, Spanish, Dutch and Italian headers).

Built from the banks' documented export layouts, not from real customer files: column names
drift between years and languages, so every bank spec lists alternative names and matching is
by normalised header text, never by position. Add a bank by adding one `CsvSpec` below.

Amounts use the export's own number style ("1.234,56", "1 234,56" or "1,234.56"), detected per file.
Descriptions are built as "SEPA-<counterparty>-<purpose>" so the redactor can replace a private
person's name with a token before anything is stored or sent to an LLM.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from fincore.models import AccountKind, Direction, Statement, Transaction
from fincore.money import ZERO
from fincore.parsers.base import ParseError, StatementParser, register
from fincore.parsers.synthetic import account_label

# ---------------------------------------------------------------- helpers


def norm(text: str) -> str:
    """Lowercase, strip accents and punctuation: 'Begünstigter / Auftraggeber' -> 'begunstigter auftraggeber'."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


_NUM_CLEAN = re.compile(r"[\s  '€$£]|EUR|USD|GBP|CHF", re.I)


def eu_amount(raw: str, decimal_comma: bool | None = None) -> Decimal:
    """Parse '-1.234,56', '1 234,56', '1,234.56', '+12,50', '12,50-', '(3.00)'. Sign kept."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("empty amount")
    neg = text.startswith("-") or text.endswith("-") or (text.startswith("(") and text.endswith(")"))
    text = _NUM_CLEAN.sub("", text).strip("+-()")
    if not text:
        raise ValueError("empty amount")
    if decimal_comma is None:
        if "," in text and "." in text:
            decimal_comma = text.rfind(",") > text.rfind(".")
        elif "," in text:
            decimal_comma = bool(re.search(r",\d{1,2}$", text))
        else:
            decimal_comma = False
    if decimal_comma:
        text = text.replace(".", "").replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"not an amount: {raw!r}") from exc
    return -value if neg else value


_DATE_FORMATS = ("%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%Y-%m-%d", "%Y%m%d",
                 "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M", "%d %b %Y", "%d %B %Y", "%m/%d/%Y")


def eu_date(raw: str, formats: tuple[str, ...] = _DATE_FORMATS) -> date:
    text = (raw or "").strip()
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    # ISO timestamps with T / timezone
    m = re.match(r"(\d{4}-\d{2}-\d{2})", text)
    if m:
        return date.fromisoformat(m.group(1))
    raise ParseError(f"unrecognised date {raw!r}")


def _iban_digits(text: str) -> str:
    m = re.search(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b", text or "")
    return re.sub(r"\D", "", m.group(0)) if m else ""


def _describe(counterparty: str, purpose: str, booking_type: str = "") -> str:
    parts = [p.strip() for p in (counterparty, purpose) if p and p.strip()]
    if not parts:
        return booking_type.strip() or "Transaction"
    body = "-".join(re.sub(r"\s+", " ", p) for p in parts)
    # "SEPA-" lets the redactor tokenise private-person counterparties (see redact._redact_bank_transfer)
    return f"SEPA-{body}" if counterparty and counterparty.strip() else body


def _sniff_delimiter(lines: list[str]) -> str:
    sample = "\n".join(lines[:30])
    counts = {d: sample.count(d) for d in (";", ",", "\t")}
    return max(counts, key=counts.get) if any(counts.values()) else ","


def _rows(text: str) -> tuple[list[list[str]], str]:
    lines = [ln for ln in text.splitlines()]
    delim = _sniff_delimiter([ln for ln in lines if ln.strip()])
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)
    return [r for r in reader], delim


def _decimal_comma(values: list[str]) -> bool:
    """File-level number style: comma decimals if any value ends in ',dd'."""
    comma = sum(bool(re.search(r",\d{2}\s*-?\s*$", v.strip())) for v in values if v)
    dot = sum(bool(re.search(r"\.\d{2}\s*-?\s*$", v.strip())) for v in values if v)
    return comma > dot


# ---------------------------------------------------------------- bank CSV specs


@dataclass
class CsvSpec:
    format_id: str
    label: str
    institution: str
    signature: list[str]                       # normalised header names that must all be present
    date: list[str]                            # candidate column names, first present wins
    counterparty: list[str] = field(default_factory=list)
    purpose: list[str] = field(default_factory=list)
    booking_type: list[str] = field(default_factory=list)
    amount: list[str] = field(default_factory=list)     # signed amount
    debit: list[str] = field(default_factory=list)      # or separate debit / credit columns
    credit: list[str] = field(default_factory=list)
    sign_col: list[str] = field(default_factory=list)   # e.g. ING NL "Af Bij"
    debit_marks: tuple[str, ...] = ("af", "debit", "d", "s", "soll")
    fee: list[str] = field(default_factory=list)
    currency: list[str] = field(default_factory=list)
    balance: list[str] = field(default_factory=list)
    state: list[str] = field(default_factory=list)      # Revolut: only COMPLETED rows count
    ok_states: tuple[str, ...] = ("completed",)
    default_currency: str = "EUR"
    preamble_hint: str = ""                    # extra text that must appear above the header (optional)
    kind: AccountKind = AccountKind.SAVINGS
    verified: bool = True                      # False: built from documentation only, no real export seen yet


def _col(header: list[str], names: list[str]) -> int | None:
    normed = [norm(h) for h in header]
    for name in names:
        n = norm(name)
        if n in normed:
            return normed.index(n)
    for name in names:  # prefix match: "betrag eur" for "betrag"
        n = norm(name)
        for i, h in enumerate(normed):
            if h.startswith(n + " ") or h == n:
                return i
    return None


def _find_header(rows: list[list[str]], signature: list[str]) -> int | None:
    want = [norm(s) for s in signature]
    for i, row in enumerate(rows[:40]):
        normed = [norm(c) for c in row]
        if all(any(h == w or h.startswith(w + " ") for h in normed) for w in want):
            return i
    return None


_OPENING = re.compile(r"^(anfangssaldo|alter kontostand|alter saldo|saldo alt|opening balance|solde initial|"
                      r"saldo inicial|beginsaldo|startsaldo)", re.I)
_CLOSING = re.compile(r"^(endsaldo|kontostand|neuer kontostand|neuer saldo|saldo neu|saldo|closing balance|"
                      r"solde final|solde au|saldo final|eindsaldo)", re.I)


def _preamble_balances(rows: list[list[str]], comma: bool) -> tuple[Decimal | None, Decimal | None]:
    """Opening / closing balance lines above or below the table ('Kontostand;30.06.2026;;;1.234,56;EUR')."""
    opening = closing = None
    for row in rows:
        cells = [c.strip() for c in row if c and c.strip()]
        if not cells:
            continue
        head = norm(cells[0])
        nums = []
        for c in cells[1:]:
            if re.fullmatch(r"[+-]?[\d.,\s ]+[+-]?", c) and re.search(r"[.,]\d{2}[+-]?$", c):
                try:
                    nums.append(eu_amount(c, comma))
                except ValueError:
                    pass
        if not nums:
            continue
        if _OPENING.match(head):
            opening = nums[-1]
        elif _CLOSING.match(head):
            closing = nums[-1]
    return opening, closing


def parse_csv_spec(spec: CsvSpec, text: str, file_id: str) -> Statement:
    rows, _ = _rows(text)
    h = _find_header(rows, spec.signature)
    if h is None:
        raise ParseError("header not found")
    header, body = rows[h], rows[h + 1:]
    preamble = rows[:h]
    c_date = _col(header, spec.date)
    if c_date is None:
        raise ParseError("no date column")
    c_cp, c_purpose, c_type = _col(header, spec.counterparty), _col(header, spec.purpose), _col(header, spec.booking_type)
    c_amt, c_dr, c_cr = _col(header, spec.amount), _col(header, spec.debit), _col(header, spec.credit)
    c_sign, c_fee, c_cur = _col(header, spec.sign_col), _col(header, spec.fee), _col(header, spec.currency)
    c_bal, c_state = _col(header, spec.balance), _col(header, spec.state)
    if c_amt is None and c_dr is None and c_cr is None:
        raise ParseError("no amount column")

    def cell(row: list[str], i: int | None) -> str:
        return row[i].strip() if i is not None and i < len(row) and row[i] is not None else ""

    money_cols = [c for c in (c_amt, c_dr, c_cr, c_bal, c_fee) if c is not None]
    comma = _decimal_comma([cell(r, c) for r in body[:200] for c in money_cols])
    account_digits = _iban_digits(" ".join(" ".join(r) for r in preamble)) or _iban_digits(text[:3000])
    account_id = account_label(spec.kind, account_digits or "0000")
    currency = spec.default_currency
    currency_from_field = False
    txns: list[Transaction] = []
    tail: list[list[str]] = []
    for row in body:
        if not any((c or "").strip() for c in row):
            continue
        raw_date = cell(row, c_date)
        try:
            d = eu_date(raw_date)
        except ParseError:
            tail.append(row)  # balance / footer lines after the table
            continue
        if c_state is not None and cell(row, c_state).lower() not in spec.ok_states:
            continue
        try:
            if c_amt is not None and cell(row, c_amt):
                value = eu_amount(cell(row, c_amt), comma)
            else:
                dr = cell(row, c_dr)
                cr = cell(row, c_cr)
                value = (-abs(eu_amount(dr, comma)) if dr and eu_amount(dr, comma) != ZERO
                         else abs(eu_amount(cr, comma)) if cr else ZERO)
            if c_sign is not None and cell(row, c_sign).lower() in spec.debit_marks:
                value = -abs(value)
            if c_fee is not None and cell(row, c_fee):
                value -= abs(eu_amount(cell(row, c_fee), comma))
            balance = eu_amount(cell(row, c_bal), comma) if c_bal is not None and cell(row, c_bal) else None
        except ValueError:
            continue
        if value == ZERO:
            continue
        if c_cur is not None and re.fullmatch(r"[A-Za-z]{3}", cell(row, c_cur)):
            currency = cell(row, c_cur).upper()
            currency_from_field = True
        txns.append(Transaction(
            account_id=account_id, account_kind=spec.kind, date=d,
            description=_describe(cell(row, c_cp), cell(row, c_purpose), cell(row, c_type))[:300],
            amount=abs(value), direction=Direction.CREDIT if value > 0 else Direction.DEBIT,
            balance=balance, file_id=file_id))
    if not txns:
        raise ParseError("no transactions found")
    opening, closing = _preamble_balances(preamble + tail, comma)
    if all(t.balance is not None for t in txns):
        ordered = txns if txns[0].date <= txns[-1].date else list(reversed(txns))
        first = ordered[0]
        # row balances beat preamble lines (ING's "Saldo" is the balance at export time)
        opening = first.balance - first.amount if first.direction == Direction.CREDIT else first.balance + first.amount
        closing = ordered[-1].balance
    txns.sort(key=lambda t: t.date)  # many exports are newest first
    dates = [t.date for t in txns]
    stmt = Statement(file_id=file_id, account_id=account_id, account_kind=spec.kind, institution=spec.institution,
                     period_start=min(dates), period_end=max(dates), opening_balance=opening,
                     closing_balance=closing, transactions=txns, currency=currency)
    if currency_from_field:
        stmt.currency_source = "field"
    if opening is None or closing is None:
        stmt.warnings.append("The export has no opening/closing balance, so totals cannot be cross-checked.")
    return stmt


SPECS: list[CsvSpec] = [
    CsvSpec("deutsche_bank_csv", "Deutsche Bank CSV (Umsätze)", "Deutsche Bank",
            signature=["buchungstag", "begunstigter auftraggeber", "verwendungszweck"],
            date=["buchungstag"], counterparty=["begunstigter auftraggeber"], purpose=["verwendungszweck"],
            booking_type=["umsatzart"], amount=["betrag"], debit=["soll"], credit=["haben"], currency=["wahrung"]),
    CsvSpec("ing_de_csv", "ING Germany CSV (Umsatzanzeige)", "ING",
            signature=["buchung", "auftraggeber empfanger", "betrag"],
            date=["buchung", "buchungsdatum"], counterparty=["auftraggeber empfanger"], purpose=["verwendungszweck"],
            booking_type=["buchungstext"], amount=["betrag"], balance=["saldo"], currency=["wahrung"]),
    CsvSpec("ing_nl_csv", "ING Netherlands CSV", "ING",
            signature=["datum", "naam omschrijving", "af bij"],
            date=["datum"], counterparty=["naam omschrijving"], purpose=["mededelingen"], booking_type=["mutatiesoort"],
            amount=["bedrag eur", "bedrag"], sign_col=["af bij"], balance=["saldo na mutatie"]),
    CsvSpec("commerzbank_csv", "Commerzbank CSV", "Commerzbank",
            signature=["buchungstag", "wertstellung", "buchungstext", "betrag"],
            date=["buchungstag"], purpose=["buchungstext"], booking_type=["umsatzart"], amount=["betrag"],
            currency=["wahrung"]),
    CsvSpec("bnp_paribas_csv", "BNP Paribas CSV", "BNP Paribas",
            signature=["date operation", "montant"],
            date=["date operation", "date"], counterparty=["libelle court"],
            purpose=["libelle operation", "libelle"], booking_type=["type operation"],
            amount=["montant operation en euro", "montant operation", "montant"], debit=["debit"], credit=["credit"]),
    CsvSpec("santander_es_csv", "Santander (Spain) CSV", "Santander",
            signature=["fecha operacion", "concepto", "importe"],
            date=["fecha operacion", "fecha"], purpose=["concepto"], amount=["importe eur", "importe"],
            balance=["saldo"], currency=["divisa"]),
    CsvSpec("n26_csv", "N26 CSV", "N26",
            signature=["payee", "amount eur"],
            date=["booking date", "date"], counterparty=["partner name", "payee"],
            purpose=["payment reference"], booking_type=["type", "transaction type"], amount=["amount eur"]),
    CsvSpec("n26_csv_2024", "N26 CSV (2024 layout)", "N26",
            signature=["booking date", "partner name", "amount eur"],
            date=["booking date"], counterparty=["partner name"], purpose=["payment reference"],
            booking_type=["type"], amount=["amount eur"]),
    CsvSpec("revolut_csv", "Revolut CSV", "Revolut",
            signature=["type", "product", "started date", "completed date", "description", "amount", "state"],
            date=["completed date", "started date"], purpose=["description"], booking_type=["type"],
            amount=["amount"], fee=["fee"], currency=["currency"], balance=["balance"], state=["state"]),
    # ---- added 2026-12-13 from published export layouts; not yet checked against real files ----
    CsvSpec("sparkasse_csv", "Sparkasse CSV (CSV-CAMT)", "Sparkasse",
            signature=["auftragskonto", "buchungstag", "beguenstigter zahlungspflichtiger"],
            date=["buchungstag"], counterparty=["beguenstigter zahlungspflichtiger"], purpose=["verwendungszweck"],
            booking_type=["buchungstext"], amount=["betrag"], currency=["waehrung"], verified=False),
    CsvSpec("rabobank_csv", "Rabobank CSV", "Rabobank",
            signature=["volgnr", "datum", "bedrag", "naam tegenpartij"],
            date=["datum"], counterparty=["naam tegenpartij"], purpose=["omschrijving 1", "omschrijving"],
            amount=["bedrag"], balance=["saldo na trn"], currency=["munt"], verified=False),
    CsvSpec("societe_generale_csv", "Société Générale CSV", "Société Générale",
            signature=["date de l operation", "libelle", "montant de l operation"],
            date=["date de l operation"], purpose=["detail de l ecriture", "libelle"],
            amount=["montant de l operation"], currency=["devise"], verified=False),
    CsvSpec("barclays_uk_csv", "Barclays (UK) CSV", "Barclays",
            signature=["number", "date", "account", "amount", "subcategory", "memo"],
            date=["date"], purpose=["memo"], booking_type=["subcategory"], amount=["amount"],
            default_currency="GBP", verified=False),
    CsvSpec("monzo_csv", "Monzo CSV", "Monzo",
            signature=["transaction id", "name", "emoji", "amount"],
            date=["date"], counterparty=["name"], purpose=["notes and tags", "description"],
            booking_type=["type"], amount=["amount"], currency=["currency"], default_currency="GBP", verified=False),
]


class EuropeanCsvParser(StatementParser):
    region = "EU"

    def __init__(self, spec: CsvSpec):
        self.spec = spec
        self.format_id, self.label = spec.format_id, spec.label

    def detect(self, text: str) -> bool:
        head = text[:8000]
        if "\n" not in head and len(head) > 2000:
            return False
        rows, _ = _rows("\n".join(head.splitlines()[:45]))
        return _find_header(rows, self.spec.signature) is not None

    def parse(self, text: str, file_id: str) -> Statement:
        stmt = parse_csv_spec(self.spec, text, file_id)
        if not self.spec.verified:
            stmt.warnings.append(f"{self.spec.institution} support is new and not yet tested on a real export.")
        return stmt


# ---------------------------------------------------------------- German-style PDF statements

_DE_AMOUNT = r"[+-]?\s?\d{1,3}(?:[.\s]\d{3})*,\d{2}\s?[+-]?(?:\s?[SH]\b)?"
_DE_ROW = re.compile(rf"^\s*(\d{{2}}\.\d{{2}}\.(?:\d{{2,4}})?)\s+(?:\d{{2}}\.\d{{2}}\.(?:\d{{2,4}})?\s+)?(.*?)\s+({_DE_AMOUNT})\s*$")
_DE_SALDO = re.compile(rf"(alter saldo|alter kontostand|saldo alt|anfangssaldo|kontostand am [\d.]+|"
                       rf"neuer saldo|neuer kontostand|saldo neu|endsaldo)\D*?({_DE_AMOUNT})", re.I)
_DE_PERIOD = re.compile(r"(\d{2}\.\d{2}\.\d{4})\s*(?:bis|-|–)\s*(\d{2}\.\d{2}\.\d{4})")
_DE_BANKS = {"deutsche bank": "Deutsche Bank", "commerzbank": "Commerzbank", "ing-diba": "ING",
             "ing deutschland": "ING", "ing.de": "ING", "comdirect": "Commerzbank", "postbank": "Deutsche Bank"}
_DE_NOISE = re.compile(r"(seite \d|blatt \d|kontoauszug|iban|bic\b|übertrag|uebertrag|buchung\s+valuta|"
                       r"buchungstag\s+wert|vorgang|betrag in eur)", re.I)


def _de_amount(raw: str) -> Decimal:
    raw = raw.strip()
    neg = raw.endswith("S") or raw.rstrip("SH ").endswith("-")
    value = eu_amount(raw.rstrip("SH ").strip(), decimal_comma=True)
    return -abs(value) if neg else value


class GermanPdfParser(StatementParser):
    """Kontoauszug PDFs (Deutsche Bank, Commerzbank, ING DE): 'dd.mm. dd.mm. Text -1.234,56' rows,
    'Alter Saldo' / 'Neuer Saldo' lines. Year comes from the statement period."""
    format_id, label, region = "de_bank_pdf", "German bank PDF statement (Kontoauszug)", "EU"

    def detect(self, text: str) -> bool:
        low = text[:6000].lower()
        return (any(b in low for b in _DE_BANKS) and ("kontoauszug" in low or "saldo" in low or "kontostand" in low)
                and bool(re.search(r",\d{2}", low)))

    def parse(self, text: str, file_id: str) -> Statement:
        low = text[:6000].lower()
        institution = next((v for k, v in _DE_BANKS.items() if k in low), "German bank")
        period = _DE_PERIOD.search(text)
        start = eu_date(period.group(1)) if period else None
        end = eu_date(period.group(2)) if period else None
        opening = closing = None
        for m in _DE_SALDO.finditer(text):
            label = m.group(1).lower()
            if any(k in label for k in ("alt", "anfang")) or (label.startswith("kontostand") and opening is None):
                opening = _de_amount(m.group(2))
            else:
                closing = _de_amount(m.group(2))
        account_id = account_label(AccountKind.SAVINGS, _iban_digits(text[:4000]) or "0000")
        txns: list[Transaction] = []
        year = (end or start or date.today()).year
        for line in text.splitlines():
            if _DE_SALDO.search(line):
                continue
            m = _DE_ROW.match(line)
            if not m:  # wrapped purpose text (ING: value-date line with the purpose under the booking)
                if txns and line.strip() and not _DE_NOISE.search(line) and len(txns[-1].description) < 250:
                    extra = re.sub(r"^\s*\d{2}\.\d{2}\.(?:\d{2,4})?\s*", "", line).strip()
                    if extra:
                        txns[-1].description = (txns[-1].description + " " + extra)[:300]
                continue
            raw_d = m.group(1)
            d = eu_date(raw_d) if len(raw_d) > 6 else _with_year(raw_d, year, start, end)
            value = _de_amount(m.group(3))
            if value == ZERO:
                continue
            txns.append(Transaction(account_id=account_id, account_kind=AccountKind.SAVINGS, date=d,
                                    description=m.group(2).strip()[:300] or "Buchung", amount=abs(value),
                                    direction=Direction.CREDIT if value > 0 else Direction.DEBIT, file_id=file_id))
        if not txns:
            raise ParseError("no transactions found")
        dates = [t.date for t in txns]
        return Statement(file_id=file_id, account_id=account_id, account_kind=AccountKind.SAVINGS,
                         institution=institution, period_start=start or min(dates), period_end=end or max(dates),
                         opening_balance=opening, closing_balance=closing, transactions=txns, currency="EUR")


def _with_year(ddmm: str, year: int, start: date | None, end: date | None) -> date:
    day, month = int(ddmm[:2]), int(ddmm[3:5])
    d = date(year, month, day)
    if start and end and start.year != end.year and month > end.month:
        d = date(start.year, month, day)  # December rows of a Dec-Jan statement
    return d


# ---------------------------------------------------------------- CAMT.053


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, *path):
    for name in path:
        if el is None:
            return None
        el = next((c for c in el if _local(c.tag) == name), None)
    return el


def _txt(el, *path) -> str:
    node = _child(el, *path)
    return (node.text or "").strip() if node is not None and node.text else ""


class Camt053Parser(StatementParser):
    format_id, label, region = "camt053", "ISO 20022 CAMT.053 bank statement (XML)", "generic"

    def detect(self, text: str) -> bool:
        head = text[:3000]
        return "<" in head and ("camt.053" in head or "BkToCstmrStmt" in head)

    def parse(self, text: str, file_id: str) -> Statement:
        if re.search(r"<!(DOCTYPE|ENTITY)", text[:5000], re.I):
            raise ParseError("XML with DTD/entities is refused")
        try:
            root = ET.fromstring(text.encode("utf-8"))
        except ET.ParseError as exc:
            raise ParseError("invalid XML") from exc
        stmt_el = next((e for e in root.iter() if _local(e.tag) in ("Stmt", "Rpt")), None)
        if stmt_el is None:
            raise ParseError("no statement element")
        iban = _txt(stmt_el, "Acct", "Id", "IBAN") or _txt(stmt_el, "Acct", "Id", "Othr", "Id")
        currency = _txt(stmt_el, "Acct", "Ccy") or (amt.get("Ccy") if (amt := next(
            (e for e in stmt_el.iter() if _local(e.tag) == "Amt"), None)) is not None else None) or "EUR"
        account_id = account_label(AccountKind.SAVINGS, iban or "0000")
        opening = closing = None
        for bal in (c for c in stmt_el if _local(c.tag) == "Bal"):
            code = _txt(bal, "Tp", "CdOrPrtry", "Cd")
            amt_el = _child(bal, "Amt")
            if amt_el is None or not amt_el.text:
                continue
            value = Decimal(amt_el.text.strip())
            if _txt(bal, "CdtDbtInd") == "DBIT":
                value = -value
            if code in ("OPBD", "PRCD") and opening is None:
                opening = value
            elif code in ("CLBD",):
                closing = value
        txns: list[Transaction] = []
        for ntry in (c for c in stmt_el if _local(c.tag) == "Ntry"):
            if _txt(ntry, "Sts") in ("PDNG", "INFO") or _txt(ntry, "Sts", "Cd") in ("PDNG", "INFO"):
                continue
            amt_el = _child(ntry, "Amt")
            if amt_el is None or not amt_el.text:
                continue
            amount = Decimal(amt_el.text.strip())
            if amount == ZERO:
                continue
            credit = _txt(ntry, "CdtDbtInd") == "CRDT"
            raw_d = _txt(ntry, "BookgDt", "Dt") or _txt(ntry, "BookgDt", "DtTm") or _txt(ntry, "ValDt", "Dt")
            d = eu_date(raw_d)
            dtls = _child(ntry, "NtryDtls", "TxDtls")
            party_role = "Dbtr" if credit else "Cdtr"
            counterparty = _txt(dtls, "RltdPties", party_role, "Nm") or _txt(dtls, "RltdPties", party_role, "Pty", "Nm")
            purpose = " ".join(filter(None, [_txt(dtls, "RmtInf", "Ustrd"), _txt(ntry, "AddtlNtryInf")]))
            txns.append(Transaction(account_id=account_id, account_kind=AccountKind.SAVINGS, date=d,
                                    description=_describe(counterparty, purpose)[:300], amount=amount,
                                    direction=Direction.CREDIT if credit else Direction.DEBIT, file_id=file_id))
        if not txns:
            raise ParseError("no transactions found")
        dates = [t.date for t in txns]
        start = _txt(stmt_el, "FrToDt", "FrDtTm")[:10]
        end = _txt(stmt_el, "FrToDt", "ToDtTm")[:10]
        return Statement(file_id=file_id, account_id=account_id, account_kind=AccountKind.SAVINGS,
                         institution=_txt(stmt_el, "Acct", "Svcr", "FinInstnId", "Nm") or "Bank (CAMT.053)",
                         period_start=date.fromisoformat(start) if start else min(dates),
                         period_end=date.fromisoformat(end) if end else max(dates),
                         opening_balance=opening, closing_balance=closing, transactions=txns, currency=currency,
                         currency_source="field")


# ---------------------------------------------------------------- MT940

_MT_BAL = re.compile(r"^([CD])(\d{6})([A-Z]{3})([\d,]+)")
_MT_61 = re.compile(r"^(\d{6})(\d{4})?(R?[CD])[A-Z]?([\d,]+)")


class Mt940Parser(StatementParser):
    format_id, label, region = "mt940", "SWIFT MT940 statement", "generic"

    def detect(self, text: str) -> bool:
        head = text[:4000]
        return ":20:" in head and ":25:" in head and ":61:" in text and (":60F:" in head or ":60M:" in head)

    def parse(self, text: str, file_id: str) -> Statement:
        fields: list[tuple[str, str]] = []
        for line in text.splitlines():
            m = re.match(r"^:(\d{2}[A-Z]?):(.*)$", line)
            if m:
                fields.append((m.group(1), m.group(2).strip()))
            elif fields and not line.startswith("-}") and line.strip() != "-":
                tag, value = fields[-1]
                fields[-1] = (tag, value + " " + line.strip())
        account = next((v for t, v in fields if t == "25"), "")
        account_id = account_label(AccountKind.SAVINGS, account or "0000")
        opening = closing = None
        currency = "EUR"
        txns: list[Transaction] = []
        for tag, value in fields:
            if tag in ("60F", "60M", "62F", "62M"):
                m = _MT_BAL.match(value)
                if not m:
                    continue
                v = eu_amount(m.group(4), decimal_comma=True)
                v = -v if m.group(1) == "D" else v
                currency = m.group(3)
                if tag.startswith("60") and opening is None:
                    opening = v
                elif tag.startswith("62"):
                    closing = v
            elif tag == "61":
                m = _MT_61.match(value)
                if not m:
                    continue
                d = datetime.strptime(m.group(1), "%y%m%d").date()
                amount = eu_amount(m.group(4), decimal_comma=True)
                mark = m.group(3)
                credit = mark in ("C", "RD")
                if amount == ZERO:
                    continue
                txns.append(Transaction(account_id=account_id, account_kind=AccountKind.SAVINGS, date=d,
                                        description="Transaction", amount=amount,
                                        direction=Direction.CREDIT if credit else Direction.DEBIT, file_id=file_id))
            elif tag == "86" and txns:
                txns[-1].description = _mt86(value)[:300]
        if not txns:
            raise ParseError("no transactions found")
        dates = [t.date for t in txns]
        return Statement(file_id=file_id, account_id=account_id, account_kind=AccountKind.SAVINGS,
                         institution="Bank (MT940)", period_start=min(dates), period_end=max(dates),
                         opening_balance=opening, closing_balance=closing, transactions=txns, currency=currency,
                         currency_source="field" if opening is not None or closing is not None else "default")


def _mt86(value: str) -> str:
    """German structured :86: ('166?00GUTSCHRIFT?20Purpose?32Name') or free text."""
    if "?" not in value:
        return value
    parts = dict((m.group(1), m.group(2)) for m in re.finditer(r"\?(\d{2})([^?]*)", value))
    purpose = "".join(parts.get(f"{i}", "") for i in range(20, 30)) or parts.get("00", "")
    name = (parts.get("32", "") + parts.get("33", "")).strip()
    return _describe(name, purpose.strip())


# ---------------------------------------------------------------- generic CSV fallback

_G_DATE = ["date", "booking date", "transaction date", "posting date", "datum", "buchungstag", "buchungsdatum",
           "date operation", "fecha", "fecha operacion", "data", "data operazione", "boekingsdatum"]
_G_DESC = ["description", "details", "narrative", "memo", "payee", "name", "beschreibung", "verwendungszweck",
           "buchungstext", "libelle", "libelle operation", "concepto", "descripcion", "omschrijving",
           "naam omschrijving", "descrizione", "causale"]
_G_AMOUNT = ["amount", "transaction amount", "value", "betrag", "montant", "importe", "bedrag", "importo"]
_G_DEBIT = ["debit", "debit amount", "paid out", "withdrawal", "soll", "ausgang", "debe", "cargo", "uscite", "af"]
_G_CREDIT = ["credit", "credit amount", "paid in", "deposit", "haben", "eingang", "haber", "abono", "entrate", "bij"]
_G_BAL = ["balance", "running balance", "saldo", "solde", "kontostand"]
_G_CUR = ["currency", "wahrung", "devise", "divisa", "valuta"]


class GenericTableCsvParser(StatementParser):
    """Last resort for any bank's CSV export: finds the columns by name in several languages."""
    format_id, label, region = "generic_table_csv", "Any bank CSV export (columns found by name)", "generic"

    def _header(self, text: str) -> tuple[list[list[str]], int] | None:
        rows, _ = _rows("\n".join(text.splitlines()[:5000]))
        for i, row in enumerate(rows[:40]):
            if len(row) < 3:
                continue
            if _col(row, _G_DATE) is not None and (_col(row, _G_AMOUNT) is not None or
                                                   (_col(row, _G_DEBIT) is not None and _col(row, _G_CREDIT) is not None)):
                return rows, i
        return None

    def detect(self, text: str) -> bool:
        if text.lstrip().startswith(("<", "%PDF")):
            return False
        return self._header("\n".join(text.splitlines()[:45])) is not None

    def parse(self, text: str, file_id: str) -> Statement:
        found = self._header(text)
        if not found:
            raise ParseError("no table header")
        rows, i = found
        header = rows[i]
        names = {"date": _G_DATE, "desc": _G_DESC, "amount": _G_AMOUNT, "debit": _G_DEBIT, "credit": _G_CREDIT}
        cols = {k: _col(header, v) for k, v in names.items()}
        spec = CsvSpec("generic_table_csv", self.label, "Bank (CSV)", signature=[header[cols["date"]]],
                       date=[header[cols["date"]]],
                       purpose=[header[cols["desc"]]] if cols["desc"] is not None else [],
                       amount=[header[cols["amount"]]] if cols["amount"] is not None else [],
                       debit=[header[cols["debit"]]] if cols["debit"] is not None else [],
                       credit=[header[cols["credit"]]] if cols["credit"] is not None else [],
                       balance=_G_BAL, currency=_G_CUR)
        return parse_csv_spec(spec, text, file_id)


# ---------------------------------------------------------------- registration

class AbnAmroTxtParser(StatementParser):
    """ABN AMRO "TXT" export: tab-separated, no header. Fields: account, currency, booking date (YYYYMMDD),
    start balance, end balance, value date, amount, description ("/TRTP/.../NAME/<party>/REMI/<text>/...")."""
    format_id, label, verified = "abn_amro_txt", "ABN AMRO TXT export", False
    _ROW = re.compile(r"^\d{6,10}\t[A-Z]{3}\t\d{8}\t")

    def detect(self, text: str) -> bool:
        rows = [ln for ln in text.splitlines() if ln.strip()][:5]
        return bool(rows) and all(self._ROW.match(ln) and ln.count("\t") >= 7 for ln in rows)

    @staticmethod
    def _field(desc: str, tag: str) -> str:
        m = re.search(rf"/{tag}/(.*?)(?=/[A-Z]{{3,5}}/|$)", desc)
        return m.group(1).strip() if m else ""

    def parse(self, text: str, file_id: str) -> Statement:
        txns, spans = [], []
        account = ""
        currency = "EUR"
        for ln in text.splitlines():
            f = ln.split("\t")
            if len(f) < 8 or not self._ROW.match(ln):
                continue
            account, currency = f[0], f[1]
            d = datetime.strptime(f[2], "%Y%m%d").date()
            start, end, value = eu_amount(f[3], True), eu_amount(f[4], True), eu_amount(f[6], True)
            if value == ZERO:
                continue
            desc = re.sub(r"\s+", " ", "\t".join(f[7:])).strip()
            name, remi = self._field(desc, "NAME"), self._field(desc, "REMI")
            text_desc = _describe(name, remi) if (name or remi) else desc
            txns.append(Transaction(account_id=account_label(AccountKind.SAVINGS, account[-4:]),
                                    account_kind=AccountKind.SAVINGS, date=d, description=text_desc[:300],
                                    amount=abs(value), direction=Direction.CREDIT if value > 0 else Direction.DEBIT,
                                    balance=end, file_id=file_id))
            spans.append((d, start, end))
        if not txns:
            raise ParseError("no transactions found")
        txns.sort(key=lambda t: t.date)
        spans.sort(key=lambda x: x[0])
        stmt = Statement(file_id=file_id, account_id=txns[0].account_id, account_kind=AccountKind.SAVINGS,
                         institution="ABN AMRO", period_start=txns[0].date, period_end=txns[-1].date,
                         opening_balance=spans[0][1], closing_balance=spans[-1][2], transactions=txns,
                         currency=currency)
        stmt.currency_source = "field"
        stmt.warnings.append("ABN AMRO support is new and not yet tested on a real export.")
        return stmt


BANK_PARSERS = [EuropeanCsvParser(s) for s in SPECS] + [GermanPdfParser(), AbnAmroTxtParser()]
FALLBACK_PARSERS = [Camt053Parser(), Mt940Parser(), GenericTableCsvParser()]


def register_european() -> None:
    for p in BANK_PARSERS:
        register(p)


def register_fallbacks() -> None:
    for p in FALLBACK_PARSERS:
        register(p)


def supported_banks() -> list[dict]:
    """For docs / the UI: which European banks and generic formats are recognised."""
    seen: dict[str, list[str]] = {}
    for s in SPECS:
        seen.setdefault(s.institution, []).append("CSV")
    unverified = {s.institution for s in SPECS if not s.verified}
    for bank in ("Deutsche Bank", "Commerzbank", "ING"):
        seen[bank].append("PDF")
    seen["ABN AMRO"] = ["TXT"]
    unverified.add("ABN AMRO")
    out = [{"bank": b, "formats": sorted(set(f)), "verified": b not in unverified} for b, f in seen.items()]
    out.append({"bank": "Any SEPA bank", "formats": ["CAMT.053 XML", "MT940", "CSV (columns found by name)"]})
    return out
