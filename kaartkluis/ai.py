"""AI-scan met Claude: kaart herkennen van een foto en een echtheidsadvies voor de moderator.

Het advies is nooit het eindoordeel: een moderator beslist altijd. Zonder inloggegevens voor de
Claude API werkt de site gewoon; dan herken je kaarten via zoeken en beoordeelt de moderator alles zelf.

Inloggen voor de API (eenmalig, op deze computer):  ant auth login   (of zet ANTHROPIC_API_KEY in .env)
"""

from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path

import anthropic

from . import config

log = logging.getLogger("kaartkluis.ai")


class AIError(RuntimeError):
    """De AI-scan lukte niet; de melding is veilig om te tonen."""


def available() -> bool:
    if config.AI_MODE in ("off", "uit", "0"):
        return False
    if config.AI_MODE in ("on", "aan", "1"):
        return True
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return (Path.home() / ".config" / "anthropic").is_dir()  # profiel van `ant auth login`


_client: anthropic.Anthropic | None = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(timeout=120, max_retries=2)
    return _client


def _image_block(jpeg: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(jpeg).decode()}}


def _ask(system: str, content: list, schema: dict, effort: str) -> dict:
    """Eén verzoek met een vast JSON-schema als antwoordvorm."""
    try:
        response = client().beta.messages.create(
            model=config.AI_MODEL,
            max_tokens=16000,
            # Weigert het model om veiligheidsredenen, dan probeert de API het zelf op een ander model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            system=system,
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.AuthenticationError as err:
        log.error("Claude API: geen geldige inloggegevens: %s", err)
        raise AIError("AI-scan is niet goed ingesteld (inloggegevens ontbreken).") from err
    except anthropic.RateLimitError as err:
        raise AIError("De AI-scan is even overbelast. Probeer het over een minuut opnieuw.") from err
    except anthropic.APIStatusError as err:
        log.error("Claude API-fout %s: %s", err.status_code, err.message)
        raise AIError("De AI-scan gaf een fout. Probeer het later opnieuw.") from err
    except anthropic.APIConnectionError as err:
        raise AIError("De AI-scan is niet bereikbaar.") from err
    except anthropic.AnthropicError as err:  # bijv. geen inloggegevens gevonden
        log.error("Claude API niet bruikbaar: %s", err)
        raise AIError("AI-scan is niet ingesteld.") from err

    if response.stop_reason == "refusal":
        raise AIError("De AI wilde deze foto niet beoordelen.")
    if response.stop_reason == "max_tokens":
        raise AIError("Het AI-antwoord was onvolledig.")
    text = next((b.text for b in response.content if b.type == "text"), None)
    if not text:
        raise AIError("Leeg AI-antwoord.")
    try:
        return json.loads(text)
    except ValueError as err:
        raise AIError("Onleesbaar AI-antwoord.") from err


# ---------------------------------------------------------------- kaart herkennen

IDENTIFY_SYSTEM = """Je leest Pokémon-ruilkaarten (Pokémon Trading Card Game) af van foto's die verzamelaars maken.
Geef alleen terug wat je echt op de kaart ziet. Raad niet: laat een veld leeg als het niet leesbaar is.
Het kaartnummer staat onderaan de kaart, bijvoorbeeld "4/102", "199/165" of "TG01/TG30".
Neem de kaartnaam over zoals hij gedrukt staat (meestal Engels), inclusief toevoegingen als "ex", "V", "VMAX" of "GX"."""

IDENTIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "is_trading_card": {"type": "boolean", "description": "Staat er een Pokémon-ruilkaart op de foto?"},
        "name": {"type": "string"},
        "card_number": {"type": "string", "description": "Deel vóór de schuine streep, bijv. '4' of 'TG01'"},
        "set_total": {"type": "string", "description": "Deel na de schuine streep, bijv. '102'"},
        "set_name": {"type": "string", "description": "Alleen invullen als je de set zeker herkent"},
        "language": {"type": "string", "description": "Taal van de kaart, ISO-code zoals EN, JA, DE"},
        "variant_hint": {"type": "string", "enum": ["normal", "holo", "reverse", "firstEdition", "unknown"]},
        "is_graded_slab": {"type": "boolean"},
        "grading_company": {"type": "string"},
        "cert_number": {"type": "string"},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "notes": {"type": "string", "description": "Korte opmerking in het Nederlands, mag leeg"},
    },
    "required": ["is_trading_card", "name", "card_number", "set_total", "set_name", "language", "variant_hint",
                 "is_graded_slab", "grading_company", "cert_number", "confidence", "notes"],
    "additionalProperties": False,
}


def identify(jpeg: bytes) -> dict:
    content = [_image_block(jpeg), {"type": "text", "text": "Welke kaart is dit? Lees naam, nummer en set af."}]
    return _ask(IDENTIFY_SYSTEM, content, IDENTIFY_SCHEMA, effort="low")


# ---------------------------------------------------------------- echtheidsadvies

AUTH_SYSTEM = """Je bent een ervaren controleur van Pokémon-ruilkaarten en helpt de moderators van een
verzamelplatform. Je beoordeelt foto's van een kaart die iemand zegt te bezitten, en vergelijkt die met de
officiële scan van dezelfde kaart. Je advies is voor een menselijke moderator, die altijd zelf beslist.

Wees eerlijk over onzekerheid. Van een foto kun je niet alles zien: dikte, de lichttest, het karton en de
structuur van het oppervlak zijn vaak niet te beoordelen. Een onscherpe of donkere foto is geen bewijs van
namaak; zeg dan dat de foto onvoldoende is. Kleurverschillen door belichting en witbalans zijn normaal.

Bekende kenmerken van namaak: verkeerd of te dun lettertype, afwijkende tekstuitlijning of spelfouten, te
glanzende of juist doffe afwerking, een achterkant die te licht, te paars of te verzadigd blauw is, een
ontbrekend of verkeerd set- of zeldzaamheidssymbool, verkeerde energiesymbolen, holo over de hele kaart
waar die alleen in het plaatje hoort (of andersom), geen reliëf/structuur bij full-art- en textured-kaarten,
afwijkende randbreedte, en een copyrightregel of kaartnummer dat niet bij de set past.

Schrijf alle toelichting in helder Nederlands."""

AUTH_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["looks_genuine", "suspicious", "likely_fake", "unclear"]},
        "score": {"type": "integer", "description": "0-100: hoe waarschijnlijk is de kaart echt"},
        "matches_reference": {"type": "boolean", "description": "Is het dezelfde kaart als de officiële scan?"},
        "code_visible": {"type": "boolean", "description": "Is de opgegeven controlecode leesbaar in beeld?"},
        "checks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "check": {"type": "string"},
                    "result": {"type": "string", "enum": ["pass", "warn", "fail", "unknown"]},
                    "note": {"type": "string"},
                },
                "required": ["check", "result", "note"],
                "additionalProperties": False,
            },
        },
        "photo_issues": {"type": "array", "items": {"type": "string"}},
        "label_cert_number": {"type": "string", "description": "Alleen bij een gradingcase: certnummer op het label"},
        "label_grade": {"type": "string", "description": "Alleen bij een gradingcase: cijfer op het label"},
        "summary": {"type": "string", "description": "Twee of drie zinnen voor de moderator"},
    },
    "required": ["verdict", "score", "matches_reference", "code_visible", "checks", "photo_issues",
                 "label_cert_number", "label_grade", "summary"],
    "additionalProperties": False,
}

CHECKS = [
    "Zelfde kaart als de referentie (naam, nummer, illustratie)",
    "Lettertype, tekstuitlijning en spelling",
    "Kleuren en verzadiging (rekening houdend met de belichting)",
    "Achterkant: blauwtint, wervel en randen",
    "Holo-patroon of structuur past bij de opgegeven variant",
    "Set-symbool, zeldzaamheidssymbool en kaartnummer",
    "Randbreedte, centrering en snijkant",
    "Controlecode leesbaar naast de kaart",
]


def authenticity(front_jpeg: bytes, back_jpeg: bytes | None, reference_url: str | None, card: dict,
                 code: str, graded: dict | None = None) -> dict:
    content: list = []
    if reference_url:
        content += [{"type": "text", "text": "Officiële scan van deze kaart (referentie):"},
                    {"type": "image", "source": {"type": "url", "url": reference_url}}]
    content += [{"type": "text", "text": "Foto van de voorkant, gemaakt door de verzamelaar:"}, _image_block(front_jpeg)]
    if back_jpeg:
        content += [{"type": "text", "text": "Foto van de achterkant:"}, _image_block(back_jpeg)]
    lines = [
        f"Opgegeven kaart: {card.get('name')} uit de set {card.get('set_name')}, nummer {card.get('local_id')}"
        f"/{card.get('set_official') or '?'}, zeldzaamheid {card.get('rarity') or 'onbekend'}.",
        f"Opgegeven variant: {card.get('variant')}; staat: {card.get('condition')}; taal: {card.get('language')}.",
        f"De verzamelaar moest de controlecode '{code}' op papier naast de kaart leggen.",
    ]
    if graded:
        lines.append(
            f"Dit is een gegradeerde kaart in een case van {graded.get('company')}, opgegeven certnummer "
            f"{graded.get('cert')} en cijfer {graded.get('grade')}. Lees het label af en controleer ook de case."
        )
    lines.append("Loop deze punten na: " + "; ".join(CHECKS) + ".")
    content.append({"type": "text", "text": "\n".join(lines)})
    result = _ask(AUTH_SYSTEM, content, AUTH_SCHEMA, effort="high")
    result["score"] = max(0, min(100, int(result.get("score") or 0)))
    return result
