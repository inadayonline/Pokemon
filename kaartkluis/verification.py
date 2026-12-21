"""Verificatie van één fysiek exemplaar, van uitdagingscode tot het oordeel van de moderator.

Niveaus (zie config.LEVELS):
  1  In bezit bevestigd      - live video/foto's met de uitdagingscode, geen hergebruikte foto's
  2  Echtheidsscan geslaagd  - idem, en de moderator (met AI-advies) ziet geen kenmerken van namaak
  3  Certificaat bevestigd   - gegradeerde kaart; certificaat gecontroleerd en gekoppeld aan één account
  4  Fysiek gecontroleerd    - kaart is door ons controlecentrum gegaan (bij een verkoop, zie market.py)
"""

from __future__ import annotations

import io
import json
import logging
import threading
import urllib.request

from PIL import Image

from . import ai, catalog, config, db, grading, imaging, tcgdex
from .util import audit, item_event, new_code, notify, now

log = logging.getLogger("kaartkluis.verification")

OPEN_STATUSES = ("analyzing", "pending")
STATUS_LABELS = {"analyzing": "wordt geanalyseerd", "pending": "wacht op moderator", "approved": "goedgekeurd",
                 "rejected": "afgekeurd", "expired": "verlopen", "draft": "nog niet ingediend"}


class VerifyError(ValueError):
    """Melding is veilig om aan de gebruiker te tonen."""


def get(conn, vid: int):
    return conn.execute("SELECT * FROM verifications WHERE id = ?", (vid,)).fetchone()


def open_for_item(conn, item_id: int):
    return conn.execute(
        "SELECT * FROM verifications WHERE item_id = ? AND status IN ('analyzing', 'pending') ORDER BY id DESC LIMIT 1",
        (item_id,),
    ).fetchone()


def expired(v) -> bool:
    return v["created_at"] + config.CHALLENGE_MINUTES * 60 < now()


def seconds_left(v) -> int:
    return max(0, v["created_at"] + config.CHALLENGE_MINUTES * 60 - now())


def split_off_one(conn, item) -> int:
    """Een verificatie geldt voor één exemplaar. Bij aantal > 1 zetten we er één apart."""
    if item["quantity"] <= 1:
        return item["id"]
    t = now()
    conn.execute("UPDATE items SET quantity = quantity - 1, updated_at = ? WHERE id = ?", (t, item["id"]))
    cur = conn.execute(
        """INSERT INTO items (user_id, card_id, variant, condition, language, quantity, purchase_cents, notes,
                              level, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 1, ?, ?, 0, ?, ?)""",
        (item["user_id"], item["card_id"], item["variant"], item["condition"], item["language"],
         item["purchase_cents"], item["notes"], t, t),
    )
    item_event(conn, cur.lastrowid, item["user_id"], "Apart gezet uit een stapel", f"van item #{item['id']}")
    return cur.lastrowid


def start(conn, item, user_id: int, kind: str):
    if kind not in ("photo", "graded"):
        raise VerifyError("Onbekend soort verificatie.")
    if item["user_id"] != user_id:
        raise VerifyError("Dit is niet jouw kaart.")
    if item["quantity"] != 1:
        raise VerifyError("Verifieer één exemplaar tegelijk.")
    if open_for_item(conn, item["id"]):
        raise VerifyError("Er loopt al een verificatie voor deze kaart. Je krijgt bericht zodra die beoordeeld is.")
    draft = conn.execute(
        "SELECT * FROM verifications WHERE item_id = ? AND kind = ? AND status = 'draft' ORDER BY id DESC LIMIT 1",
        (item["id"], kind),
    ).fetchone()
    if draft and not expired(draft):
        return draft
    if draft:
        conn.execute("UPDATE verifications SET status = 'expired' WHERE id = ?", (draft["id"],))
    cur = conn.execute(
        "INSERT INTO verifications (item_id, user_id, kind, status, code, created_at) VALUES (?, ?, ?, 'draft', ?, ?)",
        (item["id"], user_id, kind, new_code(4), now()),
    )
    return get(conn, cur.lastrowid)


def _save_media(conn, v, kind: str, raw: bytes, source: str) -> int:
    processed = imaging.process_video(raw) if kind == "video" else imaging.process_image(raw)
    rel = imaging.store(v["id"], kind, processed)
    cur = conn.execute(
        """INSERT INTO media (verification_id, user_id, kind, path, mime, sha256, dhash, width, height, size, source,
                              created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (v["id"], v["user_id"], kind, rel, processed["mime"], processed["sha256"], processed["dhash"],
         processed["width"], processed["height"], processed["size"], source, now()),
    )
    return cur.lastrowid


def submit(conn, v, files: dict, graded: dict | None = None) -> None:
    """files: {'front'|'back'|'video': (bytes, 'camera'|'file')}. Start daarna de analyse."""
    if v["status"] != "draft":
        raise VerifyError("Deze verificatie is al ingediend.")
    if expired(v):
        conn.execute("UPDATE verifications SET status = 'expired' WHERE id = ?", (v["id"],))
        conn.commit()
        raise VerifyError("De code is verlopen. Begin opnieuw; je krijgt dan een nieuwe code.")
    for kind in ("front", "back"):
        if kind not in files:
            raise VerifyError("Maak een foto van de voorkant én de achterkant.")
    if v["kind"] == "photo" and "video" not in files and not config.DEV_ALLOW_FILE_UPLOAD:
        raise VerifyError("Neem ook de korte video op (kantelen en omdraaien).")
    for _, source in files.values():
        if source != "camera" and not config.DEV_ALLOW_FILE_UPLOAD:
            raise VerifyError("Gebruik de camera in de app; bestanden uploaden kan niet.")

    fields = {}
    if v["kind"] == "graded":
        graded = graded or {}
        company = (graded.get("company") or "").upper()
        cert = grading.normalize_cert(graded.get("cert") or "")
        grade = (graded.get("grade") or "").strip()[:20]
        if company not in config.GRADERS:
            raise VerifyError("Kies het gradingbedrijf.")
        if not grading.valid_cert(company, cert):
            raise VerifyError("Dit certificaatnummer klopt niet. Neem het over van het label (alleen cijfers/letters).")
        if not grade:
            raise VerifyError("Vul het cijfer van het label in.")
        mine = conn.execute(
            """SELECT r.item_id FROM cert_registry r WHERE r.company = ? AND r.number = ? AND r.user_id = ?
               AND r.item_id != ?""", (company, cert, v["user_id"], v["item_id"])).fetchone()
        if mine:
            raise VerifyError(f"Dit certificaat staat al in je verzameling (item #{mine['item_id']}).")
        fields = {"cert_company": company, "cert_number": cert, "cert_grade": grade}

    try:
        for kind, (raw, source) in files.items():
            _save_media(conn, v, kind, raw, source)
    except imaging.MediaError as err:
        conn.rollback()
        raise VerifyError(str(err)) from err

    conn.execute(
        """UPDATE verifications SET status = 'analyzing', submitted_at = ?, cert_company = ?, cert_number = ?,
               cert_grade = ? WHERE id = ?""",
        (now(), fields.get("cert_company"), fields.get("cert_number"), fields.get("cert_grade"), v["id"]),
    )
    item_event(conn, v["item_id"], v["user_id"], "Verificatie ingediend",
               "gegradeerd" if v["kind"] == "graded" else "foto's en video")
    conn.commit()
    if config.SYNC_ANALYSIS:
        analyze(v["id"])
    else:
        threading.Thread(target=analyze, args=(v["id"],), daemon=True).start()


def _reference_hash(image_base: str) -> str | None:
    try:
        req = urllib.request.Request(f"{image_base}/low.webp", headers={"User-Agent": tcgdex.USER_AGENT})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = resp.read(3_000_000)
        with Image.open(io.BytesIO(data)) as img:
            return imaging.dhash(img.convert("RGB"))
    except Exception as err:  # noqa: BLE001 - referentie is een extra signaal, nooit een blokkade
        log.info("Referentiescan niet opgehaald: %s", err)
        return None


def analyze(vid: int) -> None:
    """Verzamelt signalen voor de moderator. Draait op de achtergrond na het indienen."""
    conn = db.connect()
    flags: list[dict] = []
    seen = set()

    def flag(level: str, code: str, text: str, **extra) -> None:
        key = (code, extra.get("other"))
        if key not in seen:
            seen.add(key)
            flags.append({"level": level, "code": code, "text": text, **extra})

    ai_result = None
    try:
        v = get(conn, vid)
        item = conn.execute("SELECT * FROM items WHERE id = ?", (v["item_id"],)).fetchone()
        card = catalog.get_card(conn, item["card_id"])
        media = {m["kind"]: m for m in conn.execute("SELECT * FROM media WHERE verification_id = ?", (vid,))}

        if any(m["source"] != "camera" for m in media.values()):
            flag("warn", "gallery", "Bestanden gekozen in plaats van de camera (alleen mogelijk in ontwikkelmodus).")
        if "video" not in media and v["kind"] == "photo":
            flag("warn", "no_video", "Geen video: holo-effect en code zijn niet in beweging te controleren.")

        # Hergebruikte foto's: exact dezelfde bytes of bijna hetzelfde beeld bij een andere verificatie.
        for kind in ("front", "back"):
            m = media.get(kind)
            if not m:
                continue
            for other in conn.execute(
                """SELECT m.verification_id, m.user_id, m.sha256, m.dhash, u.username FROM media m
                   JOIN users u ON u.id = m.user_id WHERE m.verification_id != ? AND m.kind != 'video'""",
                (vid,),
            ):
                same_user = other["user_id"] == v["user_id"]
                who = "jezelf (ander item)" if same_user else f"@{other['username']}"
                if other["sha256"] == m["sha256"]:
                    flag("warn" if same_user else "danger", "duplicate_exact",
                         f"Exact dezelfde foto als verificatie #{other['verification_id']} van {who}.",
                         other=other["verification_id"])
                    continue
                distance = imaging.hamming(m["dhash"], other["dhash"])
                if distance <= imaging.NEAR_DUPLICATE:
                    flag("warn" if same_user else "danger", "duplicate_near",
                         f"Bijna dezelfde foto als verificatie #{other['verification_id']} van {who} "
                         f"(verschil {distance}/64).", other=other["verification_id"])

        reference_url = tcgdex.image_url(card["image"], "high") if card and card["image"] else None
        if card and card["image"] and catalog.ONLINE_REFRESH and media.get("front"):
            ref_hash = _reference_hash(card["image"])
            if ref_hash and imaging.hamming(ref_hash, media["front"]["dhash"]) <= imaging.LOOKS_LIKE_SCAN:
                flag("warn", "stock_photo", "De voorkantfoto lijkt sterk op de officiële scan. Is het wel een eigen foto?")

        if v["kind"] == "graded":
            company, number = v["cert_company"], v["cert_number"]
            reg = conn.execute(
                """SELECT r.*, u.username FROM cert_registry r JOIN users u ON u.id = r.user_id
                   WHERE r.company = ? AND r.number = ?""", (company, number)).fetchone()
            if reg and reg["item_id"] != v["item_id"]:
                flag("danger", "cert_taken",
                     f"Dit certificaat staat al op naam van @{reg['username']} (item #{reg['item_id']}).")
            twin = conn.execute(
                """SELECT id FROM verifications WHERE kind = 'graded' AND cert_company = ? AND cert_number = ?
                   AND id != ? AND status IN ('analyzing', 'pending')""", (company, number, vid)).fetchone()
            if twin:
                flag("danger", "cert_twice", f"Hetzelfde certificaat wordt ook gecontroleerd in verificatie #{twin['id']}.",
                     other=twin["id"])
            lookup = grading.psa_lookup(number) if company == "PSA" else None
            if lookup is None:
                flag("info", "cert_manual", f"Controleer het certificaat zelf op de site van {company} (link hieronder).")
            elif not lookup.get("found"):
                flag("danger", "cert_unknown", "PSA kent dit certificaatnummer niet.")
            else:
                if grading.grade_number(lookup.get("grade")) != grading.grade_number(v["cert_grade"]):
                    flag("danger", "grade_mismatch", f"PSA meldt cijfer '{lookup.get('grade')}', opgegeven was '{v['cert_grade']}'.")
                first_word = (card["name"] if card else "").split(" ")[0].lower()
                if first_word and first_word not in (lookup.get("subject") or "").lower():
                    flag("warn", "subject_mismatch", f"Omschrijving bij PSA: '{lookup.get('subject')}'.")
            if lookup is not None:
                conn.execute("UPDATE verifications SET cert_lookup = ? WHERE id = ?", (json.dumps(lookup), vid))

        if ai.available() and media.get("front"):
            try:
                info = dict(card) if card else {}
                info.update(variant=config.VARIANTS.get(item["variant"], item["variant"]),
                            condition=config.CONDITIONS.get(item["condition"], item["condition"]),
                            language=item["language"])
                info.pop("data", None)
                graded = ({"company": v["cert_company"], "cert": v["cert_number"], "grade": v["cert_grade"]}
                          if v["kind"] == "graded" else None)
                ai_result = ai.authenticity(
                    imaging.for_ai(media["front"]["path"]),
                    imaging.for_ai(media["back"]["path"]) if media.get("back") else None,
                    reference_url, info, v["code"], graded,
                )
                score = ai_result["score"]
                verdict = ai_result["verdict"]
                if verdict == "likely_fake":
                    flag("danger", "ai_fake", f"AI-advies: waarschijnlijk namaak (echtheidsscore {score}/100).")
                elif verdict == "suspicious":
                    flag("warn", "ai_suspicious", f"AI-advies: verdacht (echtheidsscore {score}/100).")
                elif verdict == "unclear":
                    flag("info", "ai_unclear", "AI-advies: niet goed te beoordelen op deze foto's.")
                if not ai_result.get("matches_reference"):
                    flag("danger", "ai_mismatch", "AI: de foto lijkt een andere kaart dan opgegeven.")
                if not ai_result.get("code_visible"):
                    flag("warn", "code_not_visible", "AI kon de controlecode niet lezen op de foto's. Kijk in de video.")
                label = grading.normalize_cert(ai_result.get("label_cert_number") or "")
                if graded and label and label != v["cert_number"]:
                    flag("danger", "label_mismatch", f"Op het label leest de AI certnummer {label}.")
            except ai.AIError as err:
                flag("info", "ai_error", f"AI-scan niet gelukt: {err}")
        else:
            flag("info", "ai_off", "AI-scan staat uit: beoordeel de foto's zelf aan de hand van de checklist.")
    except Exception:  # noqa: BLE001 - de verificatie mag nooit blijven hangen in 'analyzing'
        log.exception("Analyse van verificatie %s mislukt", vid)
        flag("warn", "analysis_error", "Automatische analyse mislukt; beoordeel handmatig.")
    finally:
        conn.execute(
            "UPDATE verifications SET status = 'pending', flags = ?, ai_result = ?, ai_verdict = ?, ai_score = ? "
            "WHERE id = ? AND status = 'analyzing'",
            (json.dumps(flags, ensure_ascii=False), json.dumps(ai_result, ensure_ascii=False) if ai_result else None,
             ai_result["verdict"] if ai_result else None, ai_result["score"] if ai_result else None, vid),
        )
        conn.commit()
        conn.close()


def approve(conn, v, reviewer, level: int, checklist: dict, note: str, transfer_cert: bool = False) -> None:
    if v["status"] != "pending":
        raise VerifyError("Deze verificatie wacht niet (meer) op beoordeling.")
    item = conn.execute("SELECT * FROM items WHERE id = ?", (v["item_id"],)).fetchone()
    t = now()
    if v["kind"] == "graded":
        level = 3
        reg = conn.execute("SELECT * FROM cert_registry WHERE company = ? AND number = ?",
                           (v["cert_company"], v["cert_number"])).fetchone()
        if reg and reg["item_id"] != item["id"]:
            if not transfer_cert:
                raise VerifyError("Dit certificaat staat op een ander account. Vink 'certificaat overdragen' aan als "
                                  "je zeker weet dat deze gebruiker nu de eigenaar is.")
            conn.execute(
                """UPDATE items SET level = 0, grade_company = NULL, grade = NULL, cert_number = NULL, updated_at = ?
                   WHERE id = ?""", (t, reg["item_id"]))
            item_event(conn, reg["item_id"], reviewer["id"], "Certificaat overgedragen aan een ander account")
            notify(conn, reg["user_id"], f"Certificaat {v['cert_company']} {v['cert_number']} staat nu op naam van een "
                   "andere verzamelaar. Neem contact op als dit niet klopt.", f"/item/{reg['item_id']}")
            conn.execute("DELETE FROM cert_registry WHERE company = ? AND number = ?", (v["cert_company"], v["cert_number"]))
        conn.execute(
            "INSERT OR REPLACE INTO cert_registry (company, number, item_id, user_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (v["cert_company"], v["cert_number"], item["id"], item["user_id"], t),
        )
        conn.execute("UPDATE items SET grade_company = ?, grade = ?, cert_number = ? WHERE id = ?",
                     (v["cert_company"], v["cert_grade"], v["cert_number"], item["id"]))
    elif level not in (1, 2):
        raise VerifyError("Kies niveau 1 of 2.")
    front = conn.execute("SELECT id FROM media WHERE verification_id = ? AND kind = 'front'", (v["id"],)).fetchone()
    conn.execute(
        "UPDATE items SET level = MAX(level, ?), photo_media_id = COALESCE(?, photo_media_id), updated_at = ? WHERE id = ?",
        (level, front["id"] if front else None, t, item["id"]),
    )
    conn.execute(
        """UPDATE verifications SET status = 'approved', granted_level = ?, reviewer_id = ?, reviewed_at = ?,
               review_note = ?, checklist = ? WHERE id = ?""",
        (level, reviewer["id"], t, note, json.dumps(checklist), v["id"]),
    )
    name = config.LEVELS[level]["name"]
    item_event(conn, item["id"], reviewer["id"], f"Geverifieerd: niveau {level} · {name}", note)
    notify(conn, item["user_id"], f"Je kaart is goedgekeurd: {name}.", f"/item/{item['id']}")
    audit(conn, reviewer["id"], "verificatie.goedgekeurd", f"verificatie:{v['id']}", {"level": level, "item": item["id"]})


def reject(conn, v, reviewer, note: str, suspected_fake: bool = False) -> None:
    if v["status"] != "pending":
        raise VerifyError("Deze verificatie wacht niet (meer) op beoordeling.")
    if not note.strip():
        raise VerifyError("Geef de verzamelaar een reden, zodat die weet wat er beter kan.")
    conn.execute(
        "UPDATE verifications SET status = 'rejected', reviewer_id = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
        (reviewer["id"], now(), note, v["id"]),
    )
    item_event(conn, v["item_id"], reviewer["id"], "Verificatie afgewezen", note)
    notify(conn, v["user_id"], f"Je verificatie is afgewezen: {note}", f"/item/{v['item_id']}")
    audit(conn, reviewer["id"], "verificatie.afgewezen", f"verificatie:{v['id']}",
          {"note": note, "suspected_fake": suspected_fake})
    if suspected_fake:
        audit(conn, reviewer["id"], "gebruiker.verdacht", f"user:{v['user_id']}", "Vermoedelijk namaak aangeboden ter verificatie")
