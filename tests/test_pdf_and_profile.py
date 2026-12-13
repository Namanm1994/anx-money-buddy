from datetime import date

from fincore.ingest_gate import ingest_pdf
from fincore.profile import Profile, candidate_passwords, load_profile
from fincore.sample_data import generate
from fincore.sandbox import InProcessSandbox
from helpers import make_pdf

PROFILE = Profile(names=["Asha Verma"], dob=date(1990, 4, 17), pan="ABCPV1234K", card_last4=["9012"],
                  password_templates={"Demo Bank": ["{first4_upper}{dob_ddmm}"]})


def test_candidate_passwords_order_and_dedupe():
    c = candidate_passwords(PROFILE, "Demo Bank")
    assert c[0] == "ASHA1704" and len(c) == len(set(c))
    assert "ABCPV1234K" in c and "asha9012" in c
    assert repr(PROFILE).count("ABCPV") == 0  # never printed


def test_encrypted_pdf_roundtrip(store, settings):
    name, text = generate()[1]
    res = ingest_pdf(store, name.replace(".txt", ".pdf"), make_pdf(text, password="ASHA1704"), PROFILE,
                     InProcessSandbox(), settings, institution_hint="Demo Bank")
    assert res.status == "added" and res.reconciled, res.error
    assert res.transactions > 10


def test_wrong_password_is_reported_without_details(store, settings):
    _, text = generate()[0]
    res = ingest_pdf(store, "x.pdf", make_pdf(text, password="nope-not-derivable"), PROFILE, InProcessSandbox(), settings)
    assert res.status == "error" and "password patterns" in res.error


def test_hosted_encrypted_pdf_asks_for_unlocked_copy(store, settings):
    _, text = generate()[0]
    hosted = settings.model_copy(update={"deploy_mode": "hosted"})
    res = ingest_pdf(store, "x.pdf", make_pdf(text, password="secret"), Profile(), InProcessSandbox(), hosted)
    assert res.status == "error" and "unlocked copy" in res.error and "profile" not in res.error


def test_load_profile(tmp_path):
    p = tmp_path / "profile.local.toml"
    p.write_text('[profile]\nnames=["A B"]\ndob="1990-01-02"\n[passwords]\ndefault=["{dob_ddmmyyyy}"]\n[gmail]\nsenders=["s@x.example"]\n')
    prof = load_profile(p)
    assert prof.dob == date(1990, 1, 2) and prof.gmail_senders == ["s@x.example"]
    assert "02011990" in candidate_passwords(prof)
    assert load_profile(tmp_path / "missing.toml").names == []
