# Overdracht: zelf verder met KaartKluis

Voor wie dit project overneemt. Je haalt de code binnen, zet alles lokaal klaar met één commando,
en zet het daarna in je eigen GitHub-account. Vanaf dat moment is het jouw project.

## 1. Binnenhalen

Nodig: [Git](https://git-scm.com) en [Python 3.12 of nieuwer](https://www.python.org/downloads/).

```bash
git clone https://github.com/inadayonline/Pokemon.git kaartkluis
cd kaartkluis
```

Geen Git? Op de GitHub-pagina: **Code → Download ZIP**, uitpakken en die map openen in de terminal.
Je mist dan alleen de geschiedenis; in stap 4 maak je er dan eerst een Git-repo van met `git init`.

## 2. Alles klaarzetten (één commando)

```bash
python3 scripts/installeer.py
```

Op Windows: `py scripts\installeer.py`

Dit script:

1. maakt een eigen Python-omgeving in `.venv`;
2. installeert de pakketten uit `requirements.txt`;
3. haalt de **volledige kaartcatalogus** op bij [TCGdex](https://tcgdex.dev): ±21.400 kaarten uit 206 sets,
   met prijzen (Cardmarket in euro, TCGplayer in dollar). Duurt 5 à 10 minuten en komt in `data/catalog.db`;
4. maakt **demodata** aan: vier gebruikers, verificaties, advertenties en bestellingen, zodat je alle schermen
   meteen ziet.

Haast? `python3 scripts/installeer.py --snel` haalt in ongeveer een minuut alleen de sets en kaartnamen op.
De details en prijzen van een kaart komen dan vanzelf binnen zodra je hem opent.
Afbreken en opnieuw starten mag altijd: de import gaat verder waar hij was.

## 3. Starten

```bash
.venv/bin/python server.py
```

Op Windows: `.venv\Scripts\python server.py`. Open daarna http://localhost:4330.

- **Demo-accounts:** `beheer` (beheerder), `moderator`, `sanne` (verkoper) en `tim` (koper).
  Het wachtwoord staat als `DEMO_PASSWORD` in `scripts/seed_demo.py`.
- **Betalen** is lokaal nagebootst: je krijgt een testbetaalpagina waar je zelf kiest of de betaling lukt.
- **Tests:** `.venv/bin/python tests/test_app.py` (129 controles, raken je eigen data niet aan).

## 4. Naar je eigen GitHub

Je kopie wijst nog naar de oorspronkelijke repo. Zet hem zo om naar een repo van jezelf:

**Met de GitHub-app voor de terminal (`gh`):**

```bash
git remote remove origin
gh repo create kaartkluis --private --source=. --remote=origin --push
```

**Via de website:** maak op github.com een nieuwe, lege repo (zonder README of licentie), en dan:

```bash
git remote set-url origin https://github.com/JOUW-NAAM/kaartkluis.git
git push -u origin main
```

Vul bij `JOUW-NAAM` je eigen GitHub-gebruikersnaam in. Kies `--private` (of "Private" op de website) als je
de strategie en de code niet openbaar wilt hebben.

Daarna is je repo volledig los van het origineel. Wil je later toch nog wijzigingen uit het origineel ophalen:

```bash
git remote add origineel https://github.com/inadayonline/Pokemon.git
git pull origineel main
```

## 5. Wat niet in de repo zit, en waarom

| Wat | Waar het vandaan komt |
|---|---|
| `data/catalog.db` (kaarten, 85 MB) | Stap 2 haalt hem op. Te groot voor GitHub en verandert elke dag (prijzen). |
| `data/app.db` (gebruikers, bestellingen) | Wordt bij de eerste start gemaakt; de demodata komt uit stap 2. |
| `data/uploads/` (foto's en video's) | Ontstaat vanzelf bij gebruik. |
| `data/secret_key` | Wordt bij de eerste start gemaakt. |
| `.env` (instellingen en sleutels) | Kopieer `.env.example` naar `.env` als je iets wilt aanzetten. |

Er gaan **geen sleutels of accounts** mee: je regelt zelf een Mollie-account (betalen), inloggegevens voor
de AI-scan, en eventueel een PSA-token. Lokaal heb je ze geen van alle nodig.

**AI-scan aanzetten** (optioneel): log één keer in met `ant auth login`, of zet `ANTHROPIC_API_KEY` in `.env`.
Zonder werkt alles ook; de moderator beoordeelt dan zelf aan de hand van de checklist.

## 6. Waar begin je met lezen

1. [README.md](README.md): wat het is en hoe de code in elkaar zit.
2. [ONTWIKKELLOG.md](ONTWIKKELLOG.md): ontwerpkeuzes, status en de **actielijst** met wat nog moet.
3. [docs/VERIFICATIE.md](docs/VERIFICATIE.md): de kern van het product, hoe echtheid wordt aangetoond.
4. [docs/STRATEGIE.md](docs/STRATEGIE.md): de business case, het verdienmodel en de risico's.
5. [docs/LIVEGANG.md](docs/LIVEGANG.md): wat er nodig is om online te gaan (server, HTTPS, Mollie Connect, KYC).

Alle bedrijfsregels (commissie, drempels, verificatieniveaus) staan bij elkaar in `kaartkluis/config.py`.
