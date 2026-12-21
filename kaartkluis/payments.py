"""Betalingen via Mollie (iDEAL, Bancontact, creditcard, …), net als bij BlueBlueGlass.

Lokaal zonder Mollie-sleutel gebruikt de site een nagebootste betaalpagina (/dev/betalen/...),
zodat je de hele flow kunt testen. Die is alleen beschikbaar op een lokaal adres.

Let op voor livegang: als marktplaats ontvang je geld voor anderen. Gebruik daarom Mollie Connect
(split payments): Mollie verifieert de verkopers en betaalt hun deel direct uit; jij houdt alleen je
commissie. Zie docs/LIVEGANG.md.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request

from . import config

log = logging.getLogger("kaartkluis.payments")

MOLLIE_API = "https://api.mollie.com/v2"


class PaymentError(RuntimeError):
    """Mollie gaf een fout of is onbereikbaar; details staan in het serverlog."""


def amount_value(cents: int) -> str:
    """Mollie wil een string met precies twee decimalen, bijv. '217.00'."""
    return f"{cents // 100}.{cents % 100:02d}"


def mollie(method: str, path: str, payload: dict | None = None) -> dict:
    if not config.MOLLIE_API_KEY:
        raise PaymentError("MOLLIE_API_KEY ontbreekt (zie .env.example)")
    req = urllib.request.Request(
        f"{MOLLIE_API}{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        method=method,
        headers={
            "Authorization": f"Bearer {config.MOLLIE_API_KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "KaartKluis/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", "replace")
        try:
            detail = json.loads(body).get("detail", body)
        except ValueError:
            detail = body
        log.error("Mollie %s %s gaf HTTP %s: %s", method, path, err.code, detail)
        raise PaymentError(detail) from err
    except (urllib.error.URLError, TimeoutError) as err:
        log.error("Mollie %s %s onbereikbaar: %s", method, path, err)
        raise PaymentError("Mollie is niet bereikbaar") from err


def webhook_url() -> str | None:
    """Mollie kan localhost niet bereiken; lokaal vraagt de bestelpagina de status zelf op."""
    return None if config.IS_LOCAL else f"{config.PUBLIC_BASE_URL}/api/mollie/webhook"


def create(order: dict) -> dict:
    provider = config.PAYMENT_PROVIDER
    if provider == "mollie":
        payload = {
            "amount": {"currency": config.CURRENCY, "value": amount_value(order["total_cents"])},
            "description": f"KaartKluis bestelling {order['number']}",
            "redirectUrl": f"{config.PUBLIC_BASE_URL}/bestelling/{order['id']}",
            "locale": "nl_NL",
            "metadata": {"order_id": order["id"], "order_number": order["number"]},
        }
        hook = webhook_url()
        if hook:
            payload["webhookUrl"] = hook
        payment = mollie("POST", "/payments", payload)
        return {"payment_id": payment["id"], "status": payment.get("status", "open"),
                "checkout_url": payment["_links"]["checkout"]["href"]}
    if provider == "fake":
        return {"payment_id": f"fake_{order['id'][:16]}", "status": "open",
                "checkout_url": f"/dev/betalen/{order['id']}"}
    raise PaymentError("Er is geen betaalprovider ingesteld")


def fetch_status(order) -> str:
    if order["provider"] == "mollie" and order["payment_id"]:
        return mollie("GET", f"/payments/{order['payment_id']}").get("status", order["status"])
    return order["status"]  # nagebootst: de status staat al in de database


def refund(order, cents: int, description: str) -> str:
    if cents <= 0:
        return "geen-bedrag"
    if order["provider"] == "mollie":
        refund = mollie("POST", f"/payments/{order['payment_id']}/refunds", {
            "amount": {"currency": config.CURRENCY, "value": amount_value(cents)},
            "description": description[:140],
        })
        return refund.get("id", "?")
    if order["provider"] == "fake":
        return f"fake_refund_{order['id'][:8]}"
    raise PaymentError("Onbekende betaalprovider")
