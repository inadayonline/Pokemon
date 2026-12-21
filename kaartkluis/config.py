"""Instellingen en bedrijfsregels van KaartKluis.

Alles wat per omgeving verschilt komt uit omgevingsvariabelen of .env (zie .env.example).
De bedrijfsregels (commissie, verzendkosten, verificatie-eisen) staan onderaan dit bestand,
zodat je ze op één plek kunt aanpassen.
"""

from __future__ import annotations

import os
import secrets
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> None:
    """Minimale .env-lezer: KEY=waarde per regel; bestaande omgevingsvariabelen winnen."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env(ROOT / ".env")


def env_flag(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "ja", "on"}


# ---------------------------------------------------------------- paden

DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data"))
APP_DB = Path(os.environ.get("APP_DB", DATA_DIR / "app.db"))
CATALOG_DB = Path(os.environ.get("CATALOG_DB", DATA_DIR / "catalog.db"))
UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", DATA_DIR / "uploads"))

# ---------------------------------------------------------------- server

PORT = int(os.environ.get("PORT", "4330"))
# Achter een proxy (nginx) die X-Forwarded-For/-Proto zet. Alleen aanzetten als dat echt zo is.
TRUST_PROXY = os.environ.get("TRUST_PROXY", "0").strip() == "1"
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", f"http://localhost:{PORT}").rstrip("/")
_HOST = urllib.parse.urlparse(PUBLIC_BASE_URL).hostname or ""
IS_LOCAL = _HOST in {"localhost", "127.0.0.1", "::1"} or _HOST.endswith(".localhost") or _HOST.endswith(".test")


def _secret_key() -> str:
    key = os.environ.get("SECRET_KEY", "").strip()
    if key:
        return key
    path = DATA_DIR / "secret_key"
    if path.exists():
        return path.read_text().strip()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(48)
    path.write_text(key)
    os.chmod(path, 0o600)
    return key


SECRET_KEY = _secret_key()

# ---------------------------------------------------------------- betalen (Mollie)

MOLLIE_API_KEY = os.environ.get("MOLLIE_API_KEY", "").strip()
# Zonder Mollie-sleutel kun je lokaal toch de hele flow testen met een nagebootste betaalpagina.
# Die werkt alleen op een lokaal adres en nooit naast een echte sleutel.
FAKE_PAYMENTS = IS_LOCAL and not MOLLIE_API_KEY and env_flag("DEV_FAKE_PAYMENTS", True)
PAYMENT_PROVIDER = "mollie" if MOLLIE_API_KEY else ("fake" if FAKE_PAYMENTS else "none")

# ---------------------------------------------------------------- AI-scan (Claude)

# "auto": aan als er inloggegevens voor de Claude API zijn (ANTHROPIC_API_KEY of `ant auth login`).
AI_MODE = os.environ.get("AI_SCAN", "auto").strip().lower()
AI_MODEL = os.environ.get("AI_MODEL", "claude-opus-5-5").strip()

# ---------------------------------------------------------------- gradingbedrijven

PSA_API_TOKEN = os.environ.get("PSA_API_TOKEN", "").strip()

# ---------------------------------------------------------------- ontwikkelopties

# Bestanden kiezen in plaats van de camera. Alleen voor lokaal testen: live staat dit altijd uit,
# want 'alleen de camera in de app' is juist wat gestolen foto's tegenhoudt.
DEV_ALLOW_FILE_UPLOAD = IS_LOCAL and env_flag("DEV_ALLOW_FILE_UPLOAD", True)
# Analyse (hashes, AI) direct in het verzoek draaien in plaats van op de achtergrond (handig in tests).
SYNC_ANALYSIS = env_flag("SYNC_ANALYSIS", False)

# ---------------------------------------------------------------- bedrijfsregels

CURRENCY = "EUR"
COMMISSION_PCT = 5.0                 # van de verkoper, ingehouden bij uitbetaling
SHIPPING_STANDARD_CENTS = 495        # brievenbuspakje met track & trace
SHIPPING_INSURED_CENTS = 995         # verzekerd pakket
SHIPPING_INSURED_FROM_CENTS = 10000  # vanaf €100 per zending verplicht verzekerd
HUB_FEE_CENTS = 1495                 # echtheidscontrole in ons controlecentrum
HUB_OPTIONAL_FROM_CENTS = 5000       # vanaf €50 kan de koper zelf kiezen voor controle
HUB_REQUIRED_FROM_CENTS = 25000      # vanaf €250 verplicht, tenzij de kaart gegradeerd is (niveau 3)
KYC_REQUIRED_FROM_CENTS = 10000      # vanaf €100 per advertentie moet de verkoper ID-geverifieerd zijn
RESERVATION_MINUTES = 30             # zo lang blijft een kaart gereserveerd tijdens het betalen
AUTO_COMPLETE_DAYS = 14              # na verzending: automatisch afgerond als de koper niets meldt
CHALLENGE_MINUTES = 20               # zo lang is een verificatiecode geldig
MAX_LISTING_CENTS = 5_000_000        # €50.000

# Minimaal verificatieniveau om te mogen verkopen, per prijsklasse (tot en met bedrag in centen).
LISTING_RULES = [
    (1999, 0),       # tot €20: mag zonder verificatie (badge laat 'niet geverifieerd' zien)
    (24999, 2),      # €20 – €250: scan-check (niveau 2) verplicht
    (None, 2),       # vanaf €250: niveau 2 en de verkoop loopt via het controlecentrum, of niveau 3
]

SHIP_COUNTRIES = {"NL": "Nederland", "BE": "België"}

HUB_ADDRESS = os.environ.get(
    "HUB_ADDRESS", "KaartKluis Controlecentrum · Postbus 0000 · 1234 AB Voorbeeldstad"
)

LEVELS = {
    0: {"name": "Niet geverifieerd", "short": "Ongeverifieerd", "icon": "○"},
    1: {"name": "In bezit bevestigd", "short": "In bezit", "icon": "◐"},
    2: {"name": "Echtheidsscan geslaagd", "short": "Scan OK", "icon": "◑"},
    3: {"name": "Gradingcertificaat bevestigd", "short": "Cert OK", "icon": "◕"},
    4: {"name": "Fysiek gecontroleerd", "short": "Gecontroleerd", "icon": "●"},
}

CONDITIONS = {
    "MT": "Mint", "NM": "Near Mint", "EX": "Excellent", "GD": "Good",
    "LP": "Light Played", "PL": "Played", "PO": "Poor",
}
LANGUAGES = {
    "EN": "Engels", "JA": "Japans", "DE": "Duits", "FR": "Frans", "IT": "Italiaans",
    "ES": "Spaans", "PT": "Portugees", "KO": "Koreaans", "ZH": "Chinees",
}
VARIANTS = {
    "normal": "Normaal", "holo": "Holo", "reverse": "Reverse holo", "firstEdition": "1st Edition",
}
GRADERS = {
    "PSA": {"name": "PSA", "lookup": "https://www.psacard.com/cert/{cert}"},
    "CGC": {"name": "CGC Cards", "lookup": "https://www.cgccards.com/certlookup/{cert}/"},
    "BGS": {"name": "Beckett (BGS)", "lookup": "https://www.beckett.com/grading/card-lookup"},
    "TAG": {"name": "TAG Grading", "lookup": "https://taggrading.com/"},
    "SGC": {"name": "SGC", "lookup": "https://gosgc.com/"},
}
