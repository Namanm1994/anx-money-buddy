"""Local profile + PDF password helper.

The profile (names, DOB, PAN, card last digits, per-bank password templates)
lives in a local TOML file that is git-ignored. Candidate passwords are derived
here and tried by the PDF reader. They never go to an LLM, an MCP tool argument
or a log line.

Example profile.local.toml:

    [profile]
    names = ["Asha Verma"]
    dob = "1990-04-17"
    pan = "ABCDE1234F"
    card_last4 = ["4417"]
    phones = ["9876543210"]
    emails = ["asha@example.com"]

    [passwords]
    "Demo Bank" = ["{first4_upper}{dob_ddmm}", "{pan}"]
    default = ["{dob_ddmmyyyy}"]

    [gmail]
    senders = ["statements@demobank.example"]
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import date
from itertools import product
from pathlib import Path
from string import Formatter

DEFAULT_TEMPLATES = [
    "{first4_upper}{dob_ddmm}", "{first4_lower}{dob_ddmm}", "{dob_ddmmyyyy}", "{pan}",
    "{pan_lower}", "{first4_upper}{card_last4}", "{first4_lower}{card_last4}",
    "{customer_id}",  # HDFC savings e-statements are locked with the customer ID
]


@dataclass
class Profile:
    names: list[str] = field(default_factory=list)
    dob: date | None = None
    pan: str = ""
    card_last4: list[str] = field(default_factory=list)
    customer_ids: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    password_templates: dict[str, list[str]] = field(default_factory=dict)
    gmail_senders: list[str] = field(default_factory=list)
    category_rules: dict[str, list[str]] = field(default_factory=dict)  # [categories]: your own rules
    rule_warnings: list[str] = field(default_factory=list)              # problems found in those rules

    def __repr__(self) -> str:  # never print personal values
        return f"Profile(names={len(self.names)}, has_dob={self.dob is not None}, has_pan={bool(self.pan)})"


def load_profile(path: Path) -> Profile:
    if not path.exists():
        return Profile()
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    p = raw.get("profile", {})
    dob = p.get("dob")
    if isinstance(dob, str):
        dob = date.fromisoformat(dob)
    names = p.get("names", [])
    if isinstance(names, str):  # names = "Full Name" instead of ["Full Name"]: one name, not its letters
        names = [names]
    return Profile(
        names=[str(n) for n in names], dob=dob, pan=str(p.get("pan", "")),
        card_last4=[str(c) for c in p.get("card_last4", [])],
        customer_ids=[str(c) for c in p.get("customer_ids", [])],
        phones=[str(x) for x in p.get("phones", [])], emails=list(p.get("emails", [])),
        password_templates={k: list(v) for k, v in raw.get("passwords", {}).items()},
        gmail_senders=list(raw.get("gmail", {}).get("senders", [])),
        **_category_rules(raw.get("categories", {})),
    )


def _category_rules(section: object) -> dict:
    """[categories] section -> {"category_rules": {...}, "rule_warnings": [...]}. Category names are matched
    without regard to case; unknown ones are reported, not guessed."""
    from fincore.models import CATEGORIES
    canon = {c.lower(): c for c in CATEGORIES}
    rules: dict[str, list[str]] = {}
    warnings: list[str] = []
    if not isinstance(section, dict):
        return {"category_rules": rules, "rule_warnings": ["[categories] must list category = [words]"]}
    for cat, words in section.items():
        category = canon.get(str(cat).strip().lower())
        if not category or category == "Uncategorised":
            warnings.append(f"Your rule for \"{cat}\" was skipped: not a category name. Use one of: "
                            + ", ".join(c for c in CATEGORIES if c != "Uncategorised"))
            continue
        if isinstance(words, str):
            words = [words]
        rules.setdefault(category, []).extend(str(w) for w in words if str(w).strip())
    return {"category_rules": rules, "rule_warnings": warnings}


def _variables(profile: Profile) -> dict[str, list[str]]:
    first = (profile.names[0].split()[0] if profile.names else "")
    v: dict[str, list[str]] = {
        "first4_upper": [first[:4].upper()] if first else [],
        "first4_lower": [first[:4].lower()] if first else [],
        "name_upper": [first.upper()] if first else [],
        "pan": [profile.pan.upper()] if profile.pan else [],
        "pan_lower": [profile.pan.lower()] if profile.pan else [],
        "card_last4": profile.card_last4,
        "customer_id": profile.customer_ids,
    }
    if profile.dob:
        d = profile.dob
        v["dob_ddmm"] = [d.strftime("%d%m")]
        v["dob_ddmmyy"] = [d.strftime("%d%m%y")]
        v["dob_ddmmyyyy"] = [d.strftime("%d%m%Y")]
        v["dob_yyyy"] = [d.strftime("%Y")]
    return v


def candidate_passwords(profile: Profile, institution: str | None = None) -> list[str]:
    """Ordered, de-duplicated candidates: bank templates, then default, then built-ins."""
    templates: list[str] = []
    if institution and institution in profile.password_templates:
        templates += profile.password_templates[institution]
    templates += profile.password_templates.get("default", [])
    templates += DEFAULT_TEMPLATES
    variables = _variables(profile)
    seen: set[str] = set()
    out: list[str] = []
    for tpl in templates:
        names = [f for _, f, _, _ in Formatter().parse(tpl) if f]
        pools = [variables.get(n, []) for n in names]
        if any(not pool for pool in pools):
            continue
        for combo in product(*pools):
            candidate = tpl.format(**dict(zip(names, combo)))
            if candidate and candidate not in seen:
                seen.add(candidate)
                out.append(candidate)
    return out
