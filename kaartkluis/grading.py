"""Gegradeerde kaarten: certificaatnummers controleren bij het gradingbedrijf.

PSA heeft een openbare API (gratis account, token via psacard.com/publicapi). Voor de andere
bedrijven krijgt de moderator een directe link naar hun opzoekpagina.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request

from . import config

log = logging.getLogger("kaartkluis.grading")

PSA_API = "https://api.psacard.com/publicapi/cert/GetByCertNumber/{cert}"


def normalize_cert(number: str) -> str:
    return re.sub(r"[\s\-./]", "", number or "").upper()


def valid_cert(company: str, number: str) -> bool:
    if company not in config.GRADERS:
        return False
    if company == "PSA":
        return bool(re.fullmatch(r"\d{7,10}", number))
    return bool(re.fullmatch(r"[A-Z0-9]{5,14}", number))


def lookup_url(company: str, number: str) -> str | None:
    grader = config.GRADERS.get(company)
    return grader["lookup"].format(cert=urllib.parse.quote(number)) if grader else None


def psa_lookup(number: str) -> dict | None:
    """None = niet te controleren (geen token of PSA onbereikbaar); {'found': False} = onbekend bij PSA."""
    if not config.PSA_API_TOKEN:
        return None
    req = urllib.request.Request(
        PSA_API.format(cert=urllib.parse.quote(number)),
        headers={"Authorization": f"bearer {config.PSA_API_TOKEN}", "Accept": "application/json",
                 "User-Agent": "KaartKluis/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read())
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return {"found": False}
        log.warning("PSA-lookup %s: HTTP %s", number, err.code)
        return None
    except (urllib.error.URLError, TimeoutError, ValueError) as err:
        log.warning("PSA-lookup %s mislukt: %s", number, err)
        return None
    cert = (body or {}).get("PSACert") or {}
    if not cert:
        return {"found": False}
    return {
        "found": True,
        "subject": cert.get("Subject"),
        "year": cert.get("Year"),
        "brand": cert.get("Brand"),
        "card_number": cert.get("CardNumber"),
        "variety": cert.get("Variety"),
        "grade": cert.get("CardGrade") or cert.get("GradeDescription"),
        "population": cert.get("TotalPopulation"),
    }


def grade_number(text: str | None) -> str:
    """'GEM MT 10' -> '10', '9.5' -> '9.5'."""
    m = re.search(r"\d+(?:[.,]\d)?", text or "")
    return m.group().replace(",", ".") if m else ""
