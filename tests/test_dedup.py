from fincore.models import make_file_id
from fincore.pipeline import ingest_text
from fincore.profile import Profile

HEAD = """SYNTHETIC STATEMENT v1
INSTITUTION: Demo Bank
ACCOUNT TYPE: SAVINGS
ACCOUNT: XXXXXXXX4821
PERIOD: {p}
OPENING BALANCE: {o}
CLOSING BALANCE: {c}
"""


def _stmt(period, opening, closing, rows):
    return HEAD.format(p=period, o=opening, c=closing) + "\n".join(rows) + "\n"


CHAI = "TXN | 2026-06-10 | UPI/612300000001/CHAI POINT/chaipoint@ybl/Payment | 20.00 |"


def test_two_identical_same_day_payments_are_kept():
    from fincore.store import Store
    s = Store()
    text = _stmt("2026-06-01 TO 2026-06-30", "100.00", "60.00", [CHAI, CHAI])
    r = ingest_text(s, text, make_file_id(text.encode()), Profile())
    assert r.transactions == 2


def test_same_file_twice_is_duplicate():
    from fincore.store import Store
    s = Store()
    text = _stmt("2026-06-01 TO 2026-06-30", "100.00", "80.00", [CHAI])
    assert ingest_text(s, text, make_file_id(text.encode()), Profile()).status == "added"
    assert ingest_text(s, text, make_file_id(text.encode()), Profile()).status == "duplicate"


def test_overlapping_files_multiset_dedup():
    from fincore.store import Store
    s = Store()
    a = _stmt("2026-06-01 TO 2026-06-15", "100.00", "60.00", [CHAI, CHAI])
    b = _stmt("2026-06-10 TO 2026-06-30", "60.00", "20.00", [CHAI, CHAI, CHAI.replace("06-10", "06-20")])
    ingest_text(s, a, make_file_id(a.encode()), Profile())
    r = ingest_text(s, b, make_file_id(b.encode()), Profile())
    assert r.transactions == 1  # the two overlapping chai rows are already stored
    assert len(s.transactions()) == 3
