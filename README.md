# KaartKluis

Een platform waar verzamelaars hun **volledige Pokémon-kaartenverzameling** online zetten, de waarde volgen
en kaarten **aantoonbaar echt** verhandelen. De kern is het verificatiesysteem: elk exemplaar krijgt een
niveau, van "niet geverifieerd" tot "fysiek gecontroleerd", en dure kaarten gaan eerst langs een
controlecentrum voordat de verkoper zijn geld krijgt.

> KaartKluis is een onafhankelijk project en is niet verbonden aan of goedgekeurd door Nintendo, Creatures,
> GAME FREAK of The Pokémon Company. Pokémon en de kaartnamen zijn handelsmerken van hun eigenaren.
> Kaartgegevens en afbeeldingen komen van [TCGdex](https://tcgdex.dev).

## Wat zit erin

- **Volledige catalogus**: alle Engelstalige sets sinds 1999 (±21.400 kaarten, 206 sets), met
  Cardmarket-trendprijzen (EUR) en TCGplayer-prijzen (USD) per variant. Zoeken met autocomplete,
  filteren op type, zeldzaamheid, set en prijs.
- **Verzameling**: kaarten toevoegen, scannen met de camera (AI-herkenning), importeren en exporteren
  als CSV, setvoortgang, verlanglijst met prijsalarm, waardegrafiek.
- **Verificatie in 5 niveaus**, zie [docs/VERIFICATIE.md](docs/VERIFICATIE.md):
  0 niet geverifieerd · 1 in bezit bevestigd · 2 echtheidsscan · 3 gradingcertificaat · 4 fysiek gecontroleerd.
- **Fraudesignalen**: exacte en bijna-identieke foto's (sha256 + dHash), foto's die op de officiële scan
  lijken, hergebruikte certificaatnummers, camera-only opname met een eenmalige code.
- **Markt**: advertenties met verkoopregels per prijsklasse, winkelwagen per verkoper, reservering tijdens
  het betalen, escrow (geld staat vast tot de koper de kaart heeft), controlecentrum, geschillen,
  terugbetalingen, beoordelingen, uitbetalingen. De herkomst van een exemplaar gaat mee naar de nieuwe eigenaar.
- **Betalen** via Mollie (iDEAL, kaart, Bancontact …). Lokaal zonder sleutel: een nagebootste betaalpagina.
- **Beheer**: verificatiewachtrij met checklist, meldingen, controlecentrum, geschillen, uitbetalingen,
  bestellingen, gebruikers (rollen, blokkeren, ID-verificatie) en een logboek.
- **Beveiliging**: CSRF op elk formulier, strikte CSP zonder inline scripts, rate limiting, sessiebeveiliging,
  EXIF-gegevens worden uit foto's gehaald, privémedia alleen voor eigenaar en moderators.

## Snel starten (lokaal)

Nodig: Python 3.12 of nieuwer. Alles in één keer klaarzetten (Python-omgeving, pakketten, kaartdata en demodata):

```bash
python3 scripts/installeer.py
.venv/bin/python server.py                   # open http://localhost:4330
```

Neem je het project over? Lees eerst [OVERDRACHT.md](OVERDRACHT.md): daar staat ook hoe je het in je eigen
GitHub-account zet.

Liever stap voor stap:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/import_cards.py     # volledige catalogus, ±5 à 10 minuten
.venv/bin/python scripts/seed_demo.py        # optioneel: demogebruikers, verificaties en bestellingen
.venv/bin/python server.py                   # open http://localhost:4330
```

Wil je snel beginnen: `scripts/import_cards.py --sets-only` haalt in ongeveer een minuut alle sets en
kaartnamen op; details en prijzen komen dan later bij het openen van een kaart.

**Demo-accounts** (na `seed_demo.py`): `beheer` (beheerder), `moderator`, `sanne` (verkoper met ID-verificatie)
en `tim` (koper). Het wachtwoord staat als `DEMO_PASSWORD` in [scripts/seed_demo.py](scripts/seed_demo.py).
Opnieuw beginnen: `scripts/seed_demo.py --reset`.

Zonder demodata wordt het eerste account dat je aanmaakt automatisch beheerder.

## Instellingen

Lokaal werkt alles zonder instellingen. Kopieer `.env.example` naar `.env` om iets aan te zetten:

| Instelling | Wat |
|---|---|
| `MOLLIE_API_KEY` | `test_…` voor Mollie-testbetalingen, `live_…` voor echt. Leeg = nagebootste betaalpagina (alleen lokaal). |
| `AI_SCAN` | `auto` (aan zodra er inloggegevens zijn), `on` of `off`. |
| `ANTHROPIC_API_KEY` | Voor de AI-scan. Liever: log één keer in met `ant auth login`, dan is geen sleutel nodig. |
| `PSA_API_TOKEN` | Certificaten van PSA automatisch opzoeken. |
| `ONLINE_REFRESH` | Kaartgegevens ouder dan 24 uur bij openen opnieuw ophalen. |
| `PUBLIC_BASE_URL` | Adres van de site. Bepaalt ook of lokale testopties aan mogen. |

De AI-scan gebruikt Claude (`claude-opus-5-5`) voor twee dingen: een kaart herkennen op een foto, en
foto's vergelijken met de officiële afbeelding als hulp voor de moderator. De moderator beslist altijd.
Bij een weigering van het model valt de aanvraag automatisch terug op een ander model (server-side fallbacks).

## Tests

```bash
.venv/bin/python tests/test_app.py
```

129 controles: pagina's, beveiliging, accounts, verzameling, CSV, verkoopregels, verificatie en fraudesignalen,
afrekenen met Mollie (nagebootst), webhook, controlecentrum, eigendomsoverdracht, uitbetaling, geschillen en
beheer. De tests draaien op een tijdelijke database en raken `data/` niet aan.

## Opbouw

```
server.py                 start de site
kaartkluis/
  app.py                  Flask-app, beveiligingsheaders, foutpagina's
  config.py               instellingen en bedrijfsregels (commissie, drempels, niveaus)
  db.py                   SQLite-schema (app.db) met de catalogus als bijlage (catalog.db)
  catalog.py, tcgdex.py   kaartcatalogus, zoeken (FTS5), prijzen
  verification.py         verificatieflow, signalen, niveaus
  imaging.py              foto's verwerken, EXIF weg, hashes
  ai.py                   Claude: kaart herkennen en echtheid beoordelen
  grading.py              certificaten (PSA e.a.)
  market.py, payments.py  markt, bestellingen, escrow, Mollie
  security.py             CSRF, rollen, rate limiting
  views/                  pagina's: publiek, account, verzameling, winkel, beheer
  templates/, static/     HTML, CSS en JavaScript (geen externe bibliotheken)
scripts/                  catalogus importeren, demodata
tests/                    testsuite
docs/                     verificatie, strategie, livegang
```

Meer achtergrond: [ONTWIKKELLOG.md](ONTWIKKELLOG.md), [docs/STRATEGIE.md](docs/STRATEGIE.md),
[docs/LIVEGANG.md](docs/LIVEGANG.md).
