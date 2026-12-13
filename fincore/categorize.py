"""Categorisation on RAW descriptions (before redaction, F8) + transfer detection (D2, D4).

Order inside `classify`:
 1. internal movements (card bill payments, self transfers, card-side repayments)
 2. income credits (salary, interest, cashback = income per F20)
 3. refunds / reversals (paired later in `pair_refunds_and_reversals`)
 4. investments (SIP / mutual fund)
 5. merchant map (explicit keys; fees and GST checked first)
 6. business payees (shop words like STORE / CAFE / CLINIC, merchant QR VPAs): keep the business name,
    category from the shop word when it is clear, else Uncategorised (the LLM fallback then sees the name)
 7. person-to-person UPI -> "Transfer to person" (only when nothing above says it is a business)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta

from fincore.models import CATEGORIES, AccountKind, Direction, Transaction, TxnKind


@dataclass(frozen=True)
class MerchantRule:
    key: str          # upper-case substring
    merchant: str
    category: str


# Checked top to bottom; more specific keys must come first ("AMAZON WEB" before "AMAZON").
MERCHANT_RULES: list[MerchantRule] = [
    MerchantRule("IGST", "Bank charges", "Fees & Charges"),
    MerchantRule("GST ON", "Bank charges", "Fees & Charges"),
    MerchantRule("LATE PAYMENT FEE", "Late payment fee", "Fees & Charges"),
    MerchantRule("FINANCE CHARGE", "Card interest", "Fees & Charges"),
    MerchantRule("ANNUAL FEE", "Card annual fee", "Fees & Charges"),
    MerchantRule("SMS CHARGES", "Bank charges", "Fees & Charges"),
    MerchantRule("FUEL SURCHARGE", "Fuel surcharge", "Fees & Charges"),
    MerchantRule("ATM WDL", "ATM withdrawal", "Cash"),
    MerchantRule("CASH WITHDRAWAL", "ATM withdrawal", "Cash"),
    # --- added 2026-12-12: common Indian merchants (specific keys only; no bare brand-family words)
    MerchantRule("DOMINOS", "Domino's", "Food & Dining"),
    MerchantRule("DOMINO'S", "Domino's", "Food & Dining"),
    MerchantRule("PIZZA HUT", "Pizza Hut", "Food & Dining"),
    MerchantRule("MCDONALD", "McDonald's", "Food & Dining"),
    MerchantRule("KFC", "KFC", "Food & Dining"),
    MerchantRule("BURGER KING", "Burger King", "Food & Dining"),
    MerchantRule("STARBUCKS", "Starbucks", "Food & Dining"),
    MerchantRule("CHAAYOS", "Chaayos", "Food & Dining"),
    MerchantRule("HALDIRAM", "Haldiram's", "Food & Dining"),
    MerchantRule("BARBEQUE NATION", "Barbeque Nation", "Food & Dining"),
    MerchantRule("EATSURE", "EatSure", "Food & Dining"),
    MerchantRule("JIOMART", "JioMart", "Groceries"),
    MerchantRule("RELIANCE SMART", "Reliance Smart", "Groceries"),
    MerchantRule("RELIANCE FRESH", "Reliance Fresh", "Groceries"),
    MerchantRule("MORE RETAIL", "More", "Groceries"),
    MerchantRule("SPENCERS", "Spencer's", "Groceries"),
    MerchantRule("NATURES BASKET", "Nature's Basket", "Groceries"),
    MerchantRule("STAR BAZAAR", "Star Bazaar", "Groceries"),
    MerchantRule("COUNTRY DELIGHT", "Country Delight", "Groceries"),
    MerchantRule("MILKBASKET", "Milkbasket", "Groceries"),
    MerchantRule("LICIOUS", "Licious", "Groceries"),
    MerchantRule("RELIANCE DIGITAL", "Reliance Digital", "Shopping"),
    MerchantRule("NYKAA", "Nykaa", "Shopping"),
    MerchantRule("MEESHO", "Meesho", "Shopping"),
    MerchantRule("TATA CLIQ", "Tata CLiQ", "Shopping"),
    MerchantRule("CROMA", "Croma", "Shopping"),
    MerchantRule("DECATHLON", "Decathlon", "Shopping"),
    MerchantRule("IKEA", "IKEA", "Shopping"),
    MerchantRule("LENSKART", "Lenskart", "Shopping"),
    MerchantRule("PEPPERFRY", "Pepperfry", "Shopping"),
    MerchantRule("FIRSTCRY", "FirstCry", "Shopping"),
    MerchantRule("SHOPPERS STOP", "Shoppers Stop", "Shopping"),
    MerchantRule("WESTSIDE", "Westside", "Shopping"),
    MerchantRule("UNIQLO", "Uniqlo", "Shopping"),
    MerchantRule("TANISHQ", "Tanishq", "Shopping"),
    MerchantRule("TATA 1MG", "Tata 1mg", "Health"),
    MerchantRule("1MG", "Tata 1mg", "Health"),
    MerchantRule("NETMEDS", "Netmeds", "Health"),
    MerchantRule("MEDPLUS", "MedPlus", "Health"),
    MerchantRule("PRACTO", "Practo", "Health"),
    MerchantRule("THYROCARE", "Thyrocare", "Health"),
    MerchantRule("DR LAL PATH", "Dr Lal PathLabs", "Health"),
    MerchantRule("METROPOLIS", "Metropolis", "Health"),
    MerchantRule("NAMMA YATRI", "Namma Yatri", "Transport"),
    MerchantRule("BLUSMART", "BluSmart", "Transport"),
    MerchantRule("FASTAG", "FASTag", "Transport"),
    MerchantRule("DMRC", "Delhi Metro", "Transport"),
    MerchantRule("BMRCL", "Namma Metro", "Transport"),
    MerchantRule("METRO RAIL", "Metro", "Transport"),
    MerchantRule("REDBUS", "redBus", "Travel"),
    MerchantRule("GOIBIBO", "Goibibo", "Travel"),
    MerchantRule("CLEARTRIP", "Cleartrip", "Travel"),
    MerchantRule("EASEMYTRIP", "EaseMyTrip", "Travel"),
    MerchantRule("YATRA", "Yatra", "Travel"),
    MerchantRule("AIR INDIA", "Air India", "Travel"),
    MerchantRule("AKASA", "Akasa Air", "Travel"),
    MerchantRule("SPICEJET", "SpiceJet", "Travel"),
    MerchantRule("OYO", "OYO", "Travel"),
    MerchantRule("AIRBNB", "Airbnb", "Travel"),
    MerchantRule("AGODA", "Agoda", "Travel"),
    MerchantRule("BOOKING.COM", "Booking.com", "Travel"),
    MerchantRule("BHARAT PETROLEUM", "BPCL", "Fuel"),
    MerchantRule("HINDUSTAN PETROLEUM", "HPCL", "Fuel"),
    MerchantRule("IOCL", "Indian Oil", "Fuel"),
    MerchantRule("NAYARA", "Nayara", "Fuel"),
    MerchantRule("SHELL", "Shell", "Fuel"),
    MerchantRule("VODAFONE", "Vi", "Utilities"),
    MerchantRule("BSNL", "BSNL", "Utilities"),
    MerchantRule("ACT FIBERNET", "ACT Fibernet", "Utilities"),
    MerchantRule("TATA PLAY", "Tata Play", "Utilities"),
    MerchantRule("DISH TV", "Dish TV", "Utilities"),
    MerchantRule("TATA POWER", "Tata Power", "Utilities"),
    MerchantRule("ADANI ELECTRICITY", "Adani Electricity", "Utilities"),
    MerchantRule("MSEDCL", "Electricity", "Utilities"),
    MerchantRule("TNEB", "Electricity", "Utilities"),
    MerchantRule("BSES", "Electricity", "Utilities"),
    MerchantRule("MAHANAGAR GAS", "Mahanagar Gas", "Utilities"),
    MerchantRule("INDANE", "Indane Gas", "Utilities"),
    MerchantRule("HP GAS", "HP Gas", "Utilities"),
    MerchantRule("BHARAT GAS", "Bharat Gas", "Utilities"),
    MerchantRule("SONYLIV", "SonyLIV", "Subscriptions"),
    MerchantRule("ZEE5", "ZEE5", "Subscriptions"),
    MerchantRule("AUDIBLE", "Audible", "Subscriptions"),
    MerchantRule("MICROSOFT", "Microsoft", "Subscriptions"),
    MerchantRule("ADOBE", "Adobe", "Subscriptions"),
    MerchantRule("OPENAI", "OpenAI", "Subscriptions"),
    MerchantRule("LINKEDIN", "LinkedIn", "Subscriptions"),
    MerchantRule("HDFC ERGO", "HDFC ERGO", "Insurance"),
    MerchantRule("HDFC LIFE", "HDFC Life", "Insurance"),
    MerchantRule("ICICI LOMBARD", "ICICI Lombard", "Insurance"),
    MerchantRule("ICICI PRU", "ICICI Prudential Life", "Insurance"),
    MerchantRule("STAR HEALTH", "Star Health", "Insurance"),
    MerchantRule("NIVA BUPA", "Niva Bupa", "Insurance"),
    MerchantRule("POLICYBAZAAR", "Policybazaar", "Insurance"),
    MerchantRule("ACKO", "Acko", "Insurance"),
    MerchantRule("MAX LIFE", "Max Life", "Insurance"),
    MerchantRule("TATA AIA", "Tata AIA", "Insurance"),
    MerchantRule("SBI LIFE", "SBI Life", "Insurance"),
    MerchantRule("BAJAJ ALLIANZ", "Bajaj Allianz", "Insurance"),
    MerchantRule("BAJAJ FINSERV", "Bajaj Finserv", "EMI & Loans"),
    MerchantRule("BAJAJ FINANCE", "Bajaj Finance", "EMI & Loans"),
    MerchantRule("INOX", "INOX", "Entertainment"),
    MerchantRule("CINEPOLIS", "Cinepolis", "Entertainment"),
    MerchantRule("BYJU", "BYJU'S", "Education"),
    MerchantRule("UNACADEMY", "Unacademy", "Education"),
    MerchantRule("UPGRAD", "upGrad", "Education"),
    MerchantRule("SIMPLILEARN", "Simplilearn", "Education"),
    MerchantRule("VEDANTU", "Vedantu", "Education"),
    MerchantRule("AMAZON WEB SERVICES", "AWS", "Subscriptions"),
    MerchantRule("AMAZON PRIME", "Amazon Prime", "Subscriptions"),
    MerchantRule("PRIMEVIDEO", "Amazon Prime", "Subscriptions"),
    MerchantRule("NETFLIX", "Netflix", "Subscriptions"),
    MerchantRule("SPOTIFY", "Spotify", "Subscriptions"),
    MerchantRule("YOUTUBE", "YouTube Premium", "Subscriptions"),
    MerchantRule("HOTSTAR", "Disney+ Hotstar", "Subscriptions"),
    MerchantRule("JIOCINEMA", "JioCinema", "Subscriptions"),
    MerchantRule("APPLE.COM", "Apple services", "Subscriptions"),
    MerchantRule("GOOGLE PLAY", "Google Play", "Subscriptions"),
    MerchantRule("CULTFIT", "Cult.fit", "Health"),
    MerchantRule("SWIGGY INSTAMART", "Swiggy Instamart", "Groceries"),
    MerchantRule("SWIGGY", "Swiggy", "Food & Dining"),
    MerchantRule("ZOMATO", "Zomato", "Food & Dining"),
    MerchantRule("BLINKIT", "Blinkit", "Groceries"),
    MerchantRule("ZEPTO", "Zepto", "Groceries"),
    MerchantRule("BIGBASKET", "BigBasket", "Groceries"),
    MerchantRule("DMART", "DMart", "Groceries"),
    MerchantRule("AMAZON", "Amazon", "Shopping"),
    MerchantRule("FLIPKART", "Flipkart", "Shopping"),
    MerchantRule("MYNTRA", "Myntra", "Shopping"),
    MerchantRule("AJIO", "Ajio", "Shopping"),
    MerchantRule("UBER", "Uber", "Transport"),
    MerchantRule("OLA", "Ola", "Transport"),
    MerchantRule("RAPIDO", "Rapido", "Transport"),
    MerchantRule("IRCTC", "IRCTC", "Travel"),
    MerchantRule("MAKEMYTRIP", "MakeMyTrip", "Travel"),
    MerchantRule("INDIGO", "IndiGo", "Travel"),
    MerchantRule("HPCL", "HPCL", "Fuel"),
    MerchantRule("BPCL", "BPCL", "Fuel"),
    MerchantRule("INDIAN OIL", "Indian Oil", "Fuel"),
    MerchantRule("AIRTEL", "Airtel", "Utilities"),
    MerchantRule("JIO", "Jio", "Utilities"),
    MerchantRule("BESCOM", "Electricity", "Utilities"),
    MerchantRule("ELECTRICITY", "Electricity", "Utilities"),
    MerchantRule("BROADBAND", "Broadband", "Utilities"),
    MerchantRule("APOLLO", "Apollo", "Health"),
    MerchantRule("PHARMEASY", "PharmEasy", "Health"),
    MerchantRule("LIC ", "LIC", "Insurance"),
    MerchantRule("INSURANCE", "Insurance", "Insurance"),
    MerchantRule("EMI", "Loan EMI", "EMI & Loans"),
    MerchantRule("LOAN", "Loan EMI", "EMI & Loans"),
    MerchantRule("BOOKMYSHOW", "BookMyShow", "Entertainment"),
    MerchantRule("PVR", "PVR", "Entertainment"),
    MerchantRule("UDEMY", "Udemy", "Education"),
    MerchantRule("COURSERA", "Coursera", "Education"),
    MerchantRule("RENT", "Rent", "Rent"),
]

# VPAs that belong to merchants (keeps payee names for these; others are people, F7)
MERCHANT_VPA_HINTS = ("@ybl", "@paytm", "@okaxis", "@icici", "@hdfcbank", "@axl", "@ibl", "@upi")
KNOWN_MERCHANT_VPAS = {
    "spotify@ybl", "netflix@icici", "swiggy@icici", "zomato@hdfcbank", "bigbasket@icici",
    "blinkit@axl", "zepto@ybl", "uber@axisbank", "airtel@paytm", "jio@okaxis",
    "bescom@ybl", "hotstar@icici", "youtube@okicici", "apollo@ybl", "cultfit@ybl",
}

LIABILITY_TAGS = ("CARD BILL PAYMENT", "CC PAYMENT", "CREDIT CARD PAYMENT", "CC BILL", "CARD PAYMENT")
SELF_TRANSFER_TAGS = ("SELF TRANSFER", "OWN ACCOUNT", "SELF A/C", "TO SELF")
CARD_REPAYMENT_TAGS = ("PAYMENT RECEIVED", "THANK YOU", "PAYMENT - THANK", "BBPS PAYMENT RECEIVED")
INCOME_TAGS = ("SALARY", "SAL CREDIT", "INTEREST CREDIT", "INT.PD", "INT PD", "DIVIDEND", "CASHBACK", "REWARD")
REFUND_TAGS = ("REFUND",)
REVERSAL_TAGS = ("REVERSAL", "REV-", "REVERSED")
INVEST_TAGS = ("MUTUAL FUND", "SIP ", " SIP", "NACH-MF")

# Brokers, investment apps, clearing corporations, mutual-fund registrars and government schemes
# (added 2026-12-13). Money paid to them is saved, not spent; money back from them is your own money
# returning, not income (dividends are still income: INCOME_TAGS is checked first). Their names are
# public company names, so redaction never turns them into [PERSON_n]. (key, label); longest key wins.
INVEST_PLATFORMS: list[tuple[str, str]] = [
    ("UPSTOX", "Upstox"), ("RKSV", "Upstox"), ("ZERODHA", "Zerodha"), ("COIN BY", "Zerodha Coin"),
    ("GROWW", "Groww"), ("NEXTBILLION", "Groww"), ("ANGEL ONE", "Angel One"), ("ANGELONE", "Angel One"),
    ("ANGEL BROKING", "Angel One"), ("5PAISA", "5paisa"), ("PAYTM MONEY", "Paytm Money"),
    ("ICICI SECURITIES", "ICICI Direct"), ("ICICIDIRECT", "ICICI Direct"), ("ICICI DIRECT", "ICICI Direct"),
    ("HDFC SECURITIES", "HDFC Securities"), ("HDFCSEC", "HDFC Securities"), ("KOTAK SECURITIES", "Kotak Securities"),
    ("MOTILAL OSWAL", "Motilal Oswal"), ("SHAREKHAN", "Sharekhan"), ("INDMONEY", "INDmoney"),
    ("SMALLCASE", "smallcase"), ("ET MONEY", "ET Money"), ("ETMONEY", "ET Money"), ("KUVERA", "Kuvera"),
    ("SCRIPBOX", "Scripbox"), ("FYERS", "Fyers"), ("ALICE BLUE", "Alice Blue"), ("SAMCO", "Samco"),
    ("NUVAMA", "Nuvama"), ("RAISE SECURITIES", "Dhan"), ("MONEYLICIOUS", "Dhan"),
    ("INDIAN CLEARING CORP", "Indian Clearing Corporation"), ("ICCL", "Indian Clearing Corporation"),
    ("NSE CLEARING", "NSE Clearing"), ("NSCCL", "NSE Clearing"), ("BSE STAR MF", "BSE StAR MF"),
    ("BSESTARMF", "BSE StAR MF"), ("CAMS", "CAMS (mutual funds)"), ("KFINTECH", "KFintech (mutual funds)"),
    ("KFIN TECH", "KFintech (mutual funds)"), ("MF UTILITIES", "MF Utilities"), ("NPS TRUST", "NPS"),
    ("NSDL NPS", "NPS"), ("NATIONAL PENSION", "NPS"), ("PROTEAN", "NPS"), ("PPF", "PPF"),
    ("SUKANYA", "Sukanya Samriddhi"), ("SOVEREIGN GOLD", "Sovereign Gold Bond"),
]
_INVEST_PLATFORM_RES = sorted(
    ((re.compile(r"(?<![A-Z0-9])" + re.escape(k) + r"(?![A-Z])"), label) for k, label in INVEST_PLATFORMS),
    key=lambda pr: len(pr[0].pattern), reverse=True)


def investment_platform(text: str) -> str | None:
    """Label of the investment platform named in the text, if any."""
    upper = (text or "").upper()
    for pattern, label in _INVEST_PLATFORM_RES:
        if pattern.search(upper):
            return label
    return None


# ---------------------------------------------------------------- the user's own rules (added 2026-12-13)
# From the [categories] section of profile.local.toml: {"Investments": ["UPSTOX", ...], ...}.
# Checked against the raw description after the built-in rules and they win. Debits take any category;
# credits only Income / Investments / Transfers (a credit can't be groceries).
_USER_KIND_DEBIT = {"Investments": TxnKind.INVESTMENT, "Transfers": TxnKind.SELF_TRANSFER}
_USER_KIND_CREDIT = {"Income": TxnKind.INCOME, "Investments": TxnKind.SELF_TRANSFER,
                     "Transfers": TxnKind.SELF_TRANSFER}


def compile_user_rules(rules: dict[str, list[str]] | None) -> list[tuple[re.Pattern[str], str]]:
    """(pattern, category) pairs, longest keyword first. Unknown categories are skipped (the profile
    loader reports them)."""
    canon = {c.lower(): c for c in CATEGORIES}
    out = []
    for cat, words in (rules or {}).items():
        category = canon.get(str(cat).strip().lower())
        if not category or category == "Uncategorised":
            continue
        for w in words or []:
            w = " ".join(str(w).upper().split())
            if len(w) >= 2:
                out.append((re.compile(r"(?<![A-Z0-9])" + re.escape(w) + r"(?![A-Z0-9])"), category))
    return sorted(out, key=lambda pr: len(pr[0].pattern), reverse=True)


def apply_user_rules(txn: Transaction, compiled: list[tuple[re.Pattern[str], str]]) -> bool:
    desc = txn.description.upper()
    for pattern, category in compiled:
        if not pattern.search(desc):
            continue
        if txn.direction == Direction.DEBIT:
            kind = _USER_KIND_DEBIT.get(category, TxnKind.SPEND)
        elif category in _USER_KIND_CREDIT:
            kind = _USER_KIND_CREDIT[category]
        else:
            return False
        txn.kind, txn.category, txn.category_source = kind, category, "user"
        return True
    return False

_UPI = re.compile(r"^UPI[/-](?P<ref>[^/]*)/(?P<payee>[^/]*)/(?P<vpa>[^/]*)(?:/(?P<note>.*))?$", re.I)
_CARD_LAST4 = re.compile(r"(?:X{2,}|\*{2,})(\d{4})")
_PERSONISH = re.compile(r"^[A-Za-z]+(?: [A-Za-z]+){1,3}$")


def parse_upi(description: str) -> dict[str, str] | None:
    m = _UPI.match(description.strip())
    return {k: (v or "").strip() for k, v in m.groupdict().items()} if m else None


def is_merchant_vpa(vpa: str) -> bool:
    return vpa.lower() in KNOWN_MERCHANT_VPAS


_RULE_PATTERNS = [
    (re.compile(r"(?<![A-Z0-9])" + re.escape(r.key.strip()) + r"(?![A-Z])"), r) for r in MERCHANT_RULES
]


def match_merchant(text: str) -> MerchantRule | None:
    upper = text.upper()
    for pattern, rule in _RULE_PATTERNS:
        if pattern.search(upper):
            return rule
    return None


# ---------------------------------------------------------------- business vs person (added 2026-12-12)
# Shop words in a payee name. First match wins, so specific phrases come before generic ones.
# Category None = "a business, but the word does not say what kind": left Uncategorised for the LLM fallback.
_BUSINESS_WORDS: list[tuple[str, str | None]] = [
    (r"GENERAL\s+STORES?|KIRANA|PROVISIONS?|SUPER\s?MARKET|HYPER\s?MARKET|GROCER(Y|IES|S)|DAIRY|MILK\s+(CENTRE|CENTER|BOOTH)|"
     r"VEGETABLES?|FRUITS?|BHANDAR|SUPER\s+BAZAAR|MART", "Groceries"),
    (r"CAFE|CAFFE|COFFEE|RESTAURANTS?|RESTRO|DHABA|TIFFINS?|BAKERY|BAKERS|SWEETS?|MITHAI|KITCHEN|FOODS?|BIRYANI|PIZZA|"
     r"BURGERS?|CANTEEN|JUICE|CHAI|TEA\s+(STALL|POINT|HOUSE)|MESS|CATERERS?|ICE\s?CREAM|BAR|PUB|LOUNGE|HOTEL|EATERY|"
     r"DINER|CHINESE|DOSA|IDLI|CHAAT", "Food & Dining"),
    (r"CLINIC|HOSPITALS?|PHARMACY|PHARMA|MEDICALS?|MEDICOS|MEDICINES?|CHEMISTS?|DRUG\s?STORE|DIAGNOSTICS?|PATHOLOGY|"
     r"PATH\s?LABS?|DENTAL|DENTIST|HEALTH\s?CARE|NURSING\s+HOME|OPTICALS?|OPTICIANS?|GYM|FITNESS|PHYSIO\w*", "Health"),
    (r"FUELS?|PETROL(EUM)?|FILLING\s+STATION|SERVICE\s+STATION|CNG", "Fuel"),
    (r"TRAVELS|TOURS?|HOLIDAYS|RESORTS?|HOMESTAY|LODGE|GUEST\s+HOUSE", "Travel"),
    (r"TAXI|CABS?|PARKING|TOLL", "Transport"),
    (r"SCHOOL|COLLEGE|ACADEMY|INSTITUTE|CLASSES|TUITIONS?|COACHING|UNIVERSITY", "Education"),
    (r"CINEMAS?|MULTIPLEX|GAMING", "Entertainment"),
    (r"FASHIONS?|GARMENTS?|CLOTH(ING|ES)?|TEXTILES?|FOOTWEAR|SHOES|ELECTRONICS|MOBILES?|BOUTIQUE|JEWELL?ERS?|"
     r"JEWELL?ERY|HARDWARE|FURNITURE|STATIONERY|BOOK\s?(STORE|SHOP|DEPOT)|SPORTS|TOYS|GIFTS?|HANDLOOM", "Shopping"),
    (r"GAS\s+AGENCY|TELECOM|INTERNET|CABLE", "Utilities"),
    (r"STORES?|SHOPS?|TRADERS|TRADING|ENTERPRISES?|AGENC(Y|IES)|CENTRE|CENTER|SERVICES|SOLUTIONS|INDUSTRIES|"
     r"CORPORATION|CORP|COMPANY|PVT|PRIVATE|LTD|LIMITED|LLP|INC|MOTORS|AUTO(MOBILES)?|WORKS|EMPORIUM|DEPOT|BAZAAR|"
     r"MALL|OUTLET|RETAIL|SALON|PARLOU?R|SPA|STUDIO|LAUNDRY|DRY\s?CLEAN\w*|TAILORS?|TECHNOLOGIES|SYSTEMS|"
     r"INTERNATIONAL|ASSOCIATES|&\s*CO|AND\s+SONS|& SONS", None),
]
_BUSINESS_RES = [(re.compile(rf"(?<![A-Z])(?:{p})(?![A-Z])"), cat) for p, cat in _BUSINESS_WORDS]
_DOCTOR = re.compile(r"^(DR\.?|DOCTOR)\s+[A-Z]")
# Merchant VPAs from QR / payment-gateway handles (Paytm QR, PhonePe merchant, BharatPe, Razorpay, GPay for
# Business, POS terminals). A personal VPA (name or phone number) matches none of these.
_MERCHANT_VPA_RES = [re.compile(p, re.I) for p in (
    r"^paytmqr", r"^paytm[-.]\d", r"^bharatpe", r"@fbpe$", r"^q\d{5,}@ybl$", r"\.rzp@", r"^rzp", r"@rzp",
    r"^gpay-\d", r"@okbiz", r"^mab\.", r"^(pos|mswipe|pinelabs|ezetap|razorpay|cashfree|payu|billdesk|ccavenue|juspay)",
    r"^merchant", r"@pthdfc$", r"@yesbankltd$",
)]


def business_hint(name: str, vpa: str = "") -> tuple[bool, str | None]:
    """(is_business, category or None). A shop word in the name, a doctor's title, or a merchant QR VPA
    means a business. Unsure -> (False, None): the caller treats it as a person (privacy wins ties)."""
    upper = " ".join((name or "").upper().split())
    for pattern, cat in _BUSINESS_RES:
        if pattern.search(upper):
            return True, cat
    if _DOCTOR.match(upper):
        return True, "Health"
    if vpa and any(p.search(vpa.strip()) for p in _MERCHANT_VPA_RES):
        return True, None
    return False, None


def is_merchant_vpa_pattern(vpa: str) -> bool:
    return bool(vpa) and (is_merchant_vpa(vpa) or any(p.search(vpa.strip()) for p in _MERCHANT_VPA_RES))


def _payee_label(name: str) -> str:
    return " ".join(w.capitalize() for w in name.split()) or name


_BANK_TRANSFER = re.compile(r"^\s*(NEFT|IMPS|RTGS)\b", re.I)
_RAIL_PREFIX = re.compile(r"^(POS|ECOM|NEFT|IMPS|RTGS|ACH|NACH|INB|MMT|BIL|ONL|VPS|TXN)\b[\s/:-]*", re.I)
_REF_CHUNK = re.compile(r"\b[A-Z]*\d[\w]*\b|X{3,}\d*|\*{2,}\d*", re.I)


def _counterparty_text(desc: str) -> str:
    """Non-UPI description -> the name part: rail prefix, refs, card masks and digits dropped."""
    text = _RAIL_PREFIX.sub("", desc.strip())
    text = _REF_CHUNK.sub(" ", text)
    return " ".join(re.split(r"[-/:]+", text)).strip()


def card_last4_in(text: str) -> str | None:
    m = _CARD_LAST4.search(text.upper())
    return m.group(1) if m else None


def _has(text: str, tags: tuple[str, ...]) -> bool:
    return any(tag in text for tag in tags)


def classify(txn: Transaction) -> Transaction:
    desc = txn.description.upper()
    is_bank = txn.account_kind == AccountKind.SAVINGS
    debit = txn.direction == Direction.DEBIT

    def set_(kind: TxnKind, category: str, merchant: str | None = None) -> Transaction:
        txn.kind, txn.category, txn.merchant = kind, category, merchant
        return txn

    if is_bank and debit and _has(desc, LIABILITY_TAGS):
        return set_(TxnKind.LIABILITY_PAYMENT, "Transfers", "Card bill")
    if _has(desc, SELF_TRANSFER_TAGS):
        return set_(TxnKind.SELF_TRANSFER, "Transfers", "Own account")
    if txn.account_kind == AccountKind.CARD and not debit and _has(desc, CARD_REPAYMENT_TAGS):
        return set_(TxnKind.CARD_REPAYMENT, "Transfers", "Card bill")
    if not debit and _has(desc, REVERSAL_TAGS):
        return set_(TxnKind.REVERSAL, "Transfers")
    if not debit and _has(desc, REFUND_TAGS):
        rule = match_merchant(desc)
        return set_(TxnKind.REFUND, rule.category if rule else "Uncategorised", rule.merchant if rule else None)
    if not debit and _has(desc, INCOME_TAGS):
        return set_(TxnKind.INCOME, "Income", "Cashback" if "CASHBACK" in desc else None)
    platform = investment_platform(desc)
    if not debit and platform:  # sale proceeds / redemption: own money coming back, not income
        return set_(TxnKind.SELF_TRANSFER, "Investments", platform)
    if debit and (platform or _has(desc, INVEST_TAGS)):
        return set_(TxnKind.INVESTMENT, "Investments", platform or "Mutual funds")

    upi = parse_upi(txn.description)
    rule = match_merchant(desc)
    if not debit:
        return set_(TxnKind.OTHER_CREDIT, "Income", None)
    if upi and not is_merchant_vpa(upi["vpa"]) and not rule:
        note = (upi.get("note") or "").upper()
        if "RENT" in note:
            return set_(TxnKind.SPEND, "Rent", "Rent")
        biz, cat = business_hint(upi["payee"], upi["vpa"])
        if biz:
            label = _payee_label(upi["payee"]) if upi["payee"] else None
            if cat:
                return set_(TxnKind.SPEND, cat, label)
            txn.category_source = "default"
            return set_(TxnKind.SPEND, "Uncategorised", label)  # the LLM fallback sees the business name
        if _PERSONISH.match(upi["payee"]):
            return set_(TxnKind.SPEND, "Transfer to person", None)
    if rule:
        return set_(TxnKind.SPEND, rule.category, rule.merchant)
    if not upi:
        name = _counterparty_text(txn.description)
        biz, cat = business_hint(name)
        if biz and cat:
            return set_(TxnKind.SPEND, cat, _payee_label(name))
        if not biz and _BANK_TRANSFER.match(txn.description) and _PERSONISH.match(name):
            return set_(TxnKind.SPEND, "Transfer to person", None)
    txn.category_source = "default"
    return set_(TxnKind.SPEND, "Uncategorised", None)


def pair_refunds_and_reversals(txns: list[Transaction], window_days: int = 60) -> None:
    """D2: reversals pair with their original debit and both drop; refunds net only
    against a matched merchant debit in the same account, else become plain credits."""
    debits = [t for t in txns if t.direction == Direction.DEBIT and t.kind == TxnKind.SPEND]
    used: set[str] = set()
    for t in sorted(txns, key=lambda x: x.date):
        if t.kind not in (TxnKind.REVERSAL, TxnKind.REFUND):
            continue
        window = timedelta(days=window_days)
        candidates = [
            d for d in debits
            if d.id not in used and d.account_id == t.account_id and d.date <= t.date
            and t.date - d.date <= window
        ]
        if t.kind == TxnKind.REVERSAL:
            match = next((d for d in reversed(candidates) if d.amount == t.amount), None)
            if match:
                used.add(match.id)
                match.kind = TxnKind.REVERSAL
                match.category = "Transfers"
            else:
                t.kind, t.category = TxnKind.OTHER_CREDIT, "Income"
            continue
        match = next((d for d in reversed(candidates) if t.merchant and d.merchant == t.merchant and d.amount >= t.amount), None)
        if match:
            t.category = match.category
        else:
            t.kind, t.category = TxnKind.OTHER_CREDIT, "Income"


def categorize_all(txns: list[Transaction], user_rules: dict[str, list[str]] | None = None) -> list[Transaction]:
    compiled = compile_user_rules(user_rules)
    for t in txns:
        classify(t)
        if compiled:
            apply_user_rules(t, compiled)
    pair_refunds_and_reversals(txns)
    return txns


def missing_card_warnings(txns: list[Transaction], card_accounts: set[str]) -> list[str]:
    """F5: card bill payments to a card whose statements aren't loaded -> warn, don't guess."""
    have = {a.split("_")[-1] for a in card_accounts}
    missing: dict[str, int] = {}
    for t in txns:
        if t.kind == TxnKind.LIABILITY_PAYMENT:
            last4 = card_last4_in(t.description)
            key = last4 or "unknown"
            if last4 is None or last4 not in have:
                missing[key] = missing.get(key, 0) + 1
    return [
        f"Payments to card {'CARD_' + k if k != 'unknown' else '(unidentified)'} found but no statements for it: "
        "that card's spending is not in the totals." for k in sorted(missing)
    ]


PERSONISH = _PERSONISH
