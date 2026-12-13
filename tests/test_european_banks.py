"""European bank exports and generic formats. Fixtures are synthetic, shaped like each bank's
documented export (made-up names, IBANs and amounts). Replace with redacted real exports when available."""
from datetime import date
from decimal import Decimal

import pytest

from fincore.models import Direction
from fincore.parsers import detect, parse_text
from fincore.parsers.european_banks import eu_amount, supported_banks
from fincore.pipeline import reconcile
from fincore.redact import Redactor

DB_CSV = """Umsätze Girokonto;Zeitraum: 01.06.2026 - 30.06.2026
Kontonummer;DE89 3704 0044 0532 0130 00
Buchungstag;Wert;Umsatzart;Begünstigter / Auftraggeber;Verwendungszweck;IBAN;BIC;Kundenreferenz;Mandatsreferenz ;Gläubiger ID;Fremde Gebühren;Betrag;Abweichender Empfänger;Anzahl der Aufträge;Anzahl der Schecks;Soll;Haben;Währung
01.06.2026;01.06.2026;Gutschrift;ACME GmbH;Gehalt Juni;DE02100100100006820101;PBNKDEFF;;;;;;;;;;3.200,00;EUR
03.06.2026;03.06.2026;Lastschrift;REWE Markt GmbH;Einkauf 1234;DE02100100100006820102;PBNKDEFF;;;;;;;;;-84,37;;EUR
05.06.2026;05.06.2026;Überweisung;Max Mustermann;Miete Juni;DE02100100100006820103;PBNKDEFF;;;;;;;;;-950,00;;EUR
Kontostand;30.06.2026;;;3.165,63;EUR
"""

ING_DE_CSV = """Umsatzanzeige;Datei erstellt am: 01.07.2026 10:00
IBAN;DE12 5001 0517 1234 5678 90
Kontoname;Girokonto
Bank;ING
Zeitraum;01.06.2026 - 30.06.2026
Saldo;2.000,00;EUR

Buchung;Wertstellungsdatum;Auftraggeber/Empfänger;Buchungstext;Verwendungszweck;Saldo;Währung;Betrag;Währung
05.06.2026;05.06.2026;Netflix International B.V.;Lastschrift;Abo Juni;1.987,01;EUR;-12,99;EUR
02.06.2026;02.06.2026;Arbeitgeber AG;Gehalt/Rente;Lohn Juni;2.000,00;EUR;2.500,00;EUR
"""

ING_NL_CSV = '''"Datum","Naam / Omschrijving","Rekening","Tegenrekening","Code","Af Bij","Bedrag (EUR)","Mutatiesoort","Mededelingen","Saldo na mutatie","Tag"
"20260602","Albert Heijn 1234","NL20INGB0001234567","","BA","Af","23,45","Betaalautomaat","Pasvolgnr:001","976,55",""
"20260601","Werkgever BV","NL20INGB0001234567","NL91ABNA0417164300","OV","Bij","1000,00","Overschrijving","Salaris","1000,00",""
'''

COMMERZ_CSV = """Buchungstag;Wertstellung;Umsatzart;Buchungstext;Betrag;Währung;Auftraggeberkonto;Bankleitzahl Auftraggeberkonto;IBAN Auftraggeberkonto;Kategorie
02.06.2026;02.06.2026;Lastschrift;Stadtwerke Strom Abschlag;-65,00;EUR;;;DE44500105175407324931;Wohnen
01.06.2026;01.06.2026;Gutschrift;Gehalt;2.800,00;EUR;;;;Einkommen
"""

BNP_CSV = """Date opération;Libellé court;Type opération;Libellé opération;Montant opération en euro
02/06/2026;CARTE;Paiement carte;CARREFOUR MARKET PARIS;-42,10
01/06/2026;VIR;Virement reçu;SALAIRE JUIN ACME SAS;2 450,00
"""

SANTANDER_CSV = """Fecha Operación;Fecha Valor;Concepto;Importe;Saldo
02/06/2026;02/06/2026;Pago Mercadona;-35,20;1.464,80
01/06/2026;01/06/2026;Nómina junio;1.500,00;1.500,00
"""

N26_CSV = '''"Date","Payee","Account number","Transaction type","Payment reference","Amount (EUR)","Amount (Foreign Currency)","Type Foreign Currency","Exchange Rate"
"2026-06-01","Spotify","","MasterCard Payment","","-10.99","","",""
"2026-06-02","Anna Schmidt","DE89370400440532013000","Income","Dinner split","25.00","","",""
'''

REVOLUT_CSV = """Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance
TOPUP,Current,2026-06-01 09:00:00,2026-06-01 09:00:05,Top-up by *1234,500.00,0.00,EUR,COMPLETED,500.00
CARD_PAYMENT,Current,2026-06-02 12:00:00,2026-06-03 08:00:00,Uber,-18.40,0.00,EUR,COMPLETED,481.60
CARD_PAYMENT,Current,2026-06-04 12:00:00,,Amazon,-30.00,0.00,EUR,PENDING,
EXCHANGE,Current,2026-06-05 10:00:00,2026-06-05 10:00:01,Exchanged to USD,-100.00,0.50,EUR,COMPLETED,381.10
"""

CAMT = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>
<Id>1</Id><FrToDt><FrDtTm>2026-06-01T00:00:00</FrDtTm><ToDtTm>2026-06-30T23:59:59</ToDtTm></FrToDt>
<Acct><Id><IBAN>FR7630006000011234567890189</IBAN></Id><Ccy>EUR</Ccy><Svcr><FinInstnId><Nm>BNP Paribas</Nm></FinInstnId></Svcr></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1150.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
<Ntry><Amt Ccy="EUR">200.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2026-06-02</Dt></BookgDt>
<NtryDtls><TxDtls><RltdPties><Dbtr><Nm>Jean Dupont</Nm></Dbtr></RltdPties><RmtInf><Ustrd>Remboursement</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
<Ntry><Amt Ccy="EUR">50.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2026-06-03</Dt></BookgDt>
<NtryDtls><TxDtls><RltdPties><Cdtr><Nm>EDF SA</Nm></Cdtr></RltdPties><RmtInf><Ustrd>Facture electricite</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
</Stmt></BkToCstmrStmt></Document>
"""

MT940 = """:20:STARTUMS
:25:37040044/0532013000
:28C:00001/001
:60F:C260531EUR1000,00
:61:2606010601D84,37NDDTNONREF
:86:105?00LASTSCHRIFT?20Einkauf 1234?32REWE Markt GmbH
:61:2606020602C200,00NTRFNONREF
:86:166?00GUTSCHRIFT?20Erstattung?32Erika Musterfrau
:62F:C260630EUR1115,63
-
"""

DE_PDF_TEXT = """Deutsche Bank
Kontoauszug vom 01.06.2026 bis 30.06.2026
IBAN DE89 3704 0044 0532 0130 00
Buchung Valuta Vorgang Soll Haben
Kontostand am 31.05.2026 1.000,00 +
01.06. 01.06. SEPA-Gutschrift von ACME GmbH 3.200,00
Gehalt Juni
03.06. 03.06. SEPA-Lastschrift REWE Markt GmbH -84,37
Kontostand am 30.06.2026 4.115,63 +
"""

GENERIC_CSV = """Transaction Date,Details,Paid out,Paid in,Balance
01/06/2026,Card payment TESCO,12.40,,987.60
02/06/2026,Salary,,1500.00,2487.60
"""


@pytest.mark.parametrize("text,fid", [
    (DB_CSV, "deutsche_bank_csv"), (ING_DE_CSV, "ing_de_csv"), (ING_NL_CSV, "ing_nl_csv"),
    (COMMERZ_CSV, "commerzbank_csv"), (BNP_CSV, "bnp_paribas_csv"), (SANTANDER_CSV, "santander_es_csv"),
    (N26_CSV, "n26_csv"), (REVOLUT_CSV, "revolut_csv"), (CAMT, "camt053"), (MT940, "mt940"),
    (DE_PDF_TEXT, "de_bank_pdf"), (GENERIC_CSV, "generic_table_csv"),
])
def test_detection(text, fid):
    assert detect(text).format_id == fid


def test_eu_amount_styles():
    assert eu_amount("-1.234,56") == Decimal("-1234.56")
    assert eu_amount("1 234,56") == Decimal("1234.56")
    assert eu_amount("1,234.56") == Decimal("1234.56")
    assert eu_amount("12,50-") == Decimal("-12.50")
    assert eu_amount("1.000", decimal_comma=True) == Decimal("1000")


def test_deutsche_bank_csv_soll_haben_and_closing():
    st = parse_text(DB_CSV, "f1")
    assert st.institution == "Deutsche Bank" and st.currency == "EUR" and st.account_id == "SAV_3000"
    assert [(t.amount, t.direction) for t in st.transactions] == [
        (Decimal("3200.00"), Direction.CREDIT), (Decimal("84.37"), Direction.DEBIT), (Decimal("950.00"), Direction.DEBIT)]
    assert st.closing_balance == Decimal("3165.63")
    assert st.transactions[2].description.startswith("SEPA-Max Mustermann-Miete")


def test_ing_de_newest_first_with_balances_reconciles():
    st = parse_text(ING_DE_CSV, "f2")
    assert [t.date for t in st.transactions] == [date(2026, 6, 2), date(2026, 6, 5)]
    assert st.opening_balance == Decimal("-500.00") and st.closing_balance == Decimal("1987.01")
    reconcile(st)
    assert st.reconciled is True, (st.opening_balance, st.closing_balance, st.warnings)


def test_ing_nl_af_bij_sign():
    st = parse_text(ING_NL_CSV, "f3")
    ah = next(t for t in st.transactions if "Albert Heijn" in t.description)
    assert ah.direction == Direction.DEBIT and ah.amount == Decimal("23.45")
    reconcile(st)
    assert st.reconciled is True


@pytest.mark.parametrize("text,inst,amounts", [
    (COMMERZ_CSV, "Commerzbank", {Decimal("65.00"), Decimal("2800.00")}),
    (BNP_CSV, "BNP Paribas", {Decimal("42.10"), Decimal("2450.00")}),
    (SANTANDER_CSV, "Santander", {Decimal("35.20"), Decimal("1500.00")}),
    (N26_CSV, "N26", {Decimal("10.99"), Decimal("25.00")}),
])
def test_bank_amounts(text, inst, amounts):
    st = parse_text(text, "f")
    assert st.institution == inst
    assert {t.amount for t in st.transactions} == amounts
    assert sum(t.direction == Direction.DEBIT for t in st.transactions) == 1


def test_revolut_skips_pending_and_adds_fee():
    st = parse_text(REVOLUT_CSV, "f4")
    assert len(st.transactions) == 3
    exch = st.transactions[-1]
    assert exch.amount == Decimal("100.50") and exch.direction == Direction.DEBIT
    reconcile(st)
    assert st.reconciled is True, (st.opening_balance, st.closing_balance)


def test_camt053_balances_and_counterparty():
    st = parse_text(CAMT, "f5")
    assert st.institution == "BNP Paribas" and st.opening_balance == Decimal("1000.00")
    assert st.transactions[0].description.startswith("SEPA-Jean Dupont")
    reconcile(st)
    assert st.reconciled is True


def test_camt_refuses_entities():
    bad = CAMT.replace('<?xml version="1.0" encoding="UTF-8"?>',
                       '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>')
    with pytest.raises(Exception):
        parse_text(bad, "f")


def test_mt940_structured_86():
    st = parse_text(MT940, "f6")
    assert st.opening_balance == Decimal("1000.00") and st.closing_balance == Decimal("1115.63")
    assert "REWE" in st.transactions[0].description
    reconcile(st)
    assert st.reconciled is True


def test_german_pdf_text():
    st = parse_text(DE_PDF_TEXT, "f7")
    assert st.institution == "Deutsche Bank" and st.period_start == date(2026, 6, 1)
    assert st.transactions[0].date == date(2026, 6, 1) and "Gehalt Juni" in st.transactions[0].description
    assert st.opening_balance == Decimal("1000.00") and st.closing_balance == Decimal("4115.63")
    reconcile(st)
    assert st.reconciled is True


def test_generic_csv_fallback():
    st = parse_text(GENERIC_CSV, "f8")
    assert [t.direction for t in st.transactions] == [Direction.DEBIT, Direction.CREDIT]
    reconcile(st)
    assert st.reconciled is True


def test_private_counterparty_and_iban_are_redacted():
    st = parse_text(DB_CSV, "f9")
    r = Redactor()
    rent = r.redact(st.transactions[2].description)
    assert "Mustermann" not in rent and "[PERSON" in rent
    assert "REWE" in r.redact(st.transactions[1].description)  # shops keep their name
    assert "DE89" not in r.redact("Transfer to DE89 3704 0044 0532 0130 00")


def test_supported_banks_lists_seven():
    banks = {b["bank"] for b in supported_banks()}
    assert {"Deutsche Bank", "ING", "Commerzbank", "BNP Paribas", "Santander", "N26", "Revolut"} <= banks
