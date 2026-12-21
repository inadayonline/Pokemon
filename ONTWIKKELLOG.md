# Ontwikkellog KaartKluis

## Overzicht

KaartKluis is een platform voor Pokémon-kaartverzamelaars: verzameling bijhouden, kaarten laten verifiëren
en veilig verhandelen. De opzet volgt die van de BlueBlueGlass-site: Flask, SQLite, server-side HTML,
eigen CSS en JavaScript zonder externe bibliotheken, Mollie voor betalingen.

## Architectuur

- **Flask 3** met blueprints per onderdeel (`views/`), **Jinja**-templates, geen JavaScript-framework.
- **Twee SQLite-databases**: `catalog.db` (alle kaarten, door het importscript gevuld, kan altijd opnieuw)
  en `app.db` (gebruikers, verzamelingen, verificaties, bestellingen). De catalogus wordt als `cat`
  aan de app-database gekoppeld, zodat queries over beide heen kunnen.
- **Zoeken** met SQLite FTS5 (naam, set, nummer, illustrator), met autocomplete.
- **Kaartdata** van TCGdex: gratis, geen sleutel nodig, en met Cardmarket-prijzen in euro's.
  De Pocket-serie (digitale kaarten) is weggelaten.
- **Betalen** via `payments.py`: Mollie, of lokaal een nagebootste betaalpagina.
- **AI** via `ai.py`: Claude `claude-opus-5-5` met gestructureerde JSON-uitvoer. Herkennen op lage effort
  (snel), echtheid op hoge effort. Bij een weigering valt de aanvraag op de server terug op een ander model.
- **Analyse op de achtergrond** (hashes en AI) in een thread, zodat indienen direct klaar is.

## Ontwerpkeuzes

- **Verificatie in lagen in plaats van één echtheidsoordeel.** Niemand kan op afstand garanderen dat een kaart
  echt is; we kunnen wel per stap bewijs verzamelen, en de verplichte stappen laten meegroeien met de prijs.
- **Alleen de camera, met een eenmalige code.** Dit is de goedkoopste maatregel met het meeste effect tegen
  gestolen en gedownloade foto's.
- **De moderator beslist, niet de AI.** De AI geeft advies per punt van de checklist en versnelt het werk.
- **Herkomst per exemplaar.** Elk exemplaar heeft een tijdlijn die bij verkoop meegaat naar de nieuwe eigenaar.
- **Strikte CSP** (`script-src 'self'`): geen inline scripts of event-attributen, alles in `static/js`.
- **Geen verzonnen geschiedenis.** Grafieken tonen pas iets vanaf twee echte meetpunten.

## Status (21 december 2026)

- Catalogus: 21.439 kaarten uit 206 sets, 20.625 met prijs.
- Alle pagina's gebouwd en in de browser nagelopen; crawl van ±2.000 pagina's als vijf soorten gebruikers zonder fouten.
- Testsuite: 129 controles geslaagd.
- Niet live getest: Mollie (nodig: testsleutel), de AI-scan (nodig: inloggen of API-sleutel),
  de camera op een echte telefoon (nodig: HTTPS).

## Actielijst

- [ ] Mollie-testsleutel in `.env` en een complete testaankoop.
- [ ] AI-scan proberen met echte foto's (`ant auth login`, of `ANTHROPIC_API_KEY`).
- [ ] Online zetten met HTTPS en de camera testen op telefoons (zie [docs/LIVEGANG.md](docs/LIVEGANG.md)).
- [ ] Mollie Connect voor uitbetalingen aan verkopers.
- [ ] KYC-partij kiezen.
- [ ] Voorwaarden en privacyverklaring laten nakijken.
- [ ] Naam laten checken in het merkenregister.

## Log

### 21 december 2026

- Business case uitgewerkt: hoe bewijs je dat kaarten echt zijn (verificatieniveaus 0–4).
- Projectmap `pokemon` opgezet, alles in het Nederlands.
- Importscript voor de volledige TCGdex-catalogus, inclusief prijzen en zoekindex.
- Backend: accounts, verzameling, CSV, scan, verificatie met code en signalen, certificaten,
  markt met escrow, controlecentrum, geschillen, uitbetalingen, beheer, logboek.
- Frontend: alle pagina's, autocomplete, camera-opname, scanner, prijsgrafiek met tooltip en tabelweergave.
- Demodata en testsuite (129 controles).
- In de browser getest en gerepareerd:
  - prijsfouten in de brondata (meerdere promo's met exact € 5.550) uit de toplijst op de homepage gehaald;
  - knopcontrast in de kopregel en de kaartafbeelding op smalle schermen;
  - beheeroverzicht toonde een interne Python-waarde in plaats van het aantal kaarten;
  - Engelse foutteksten vervangen door Nederlandse;
  - verificatiestatus als Nederlands label in plaats van de interne naam;
  - bevestiging na betalen noemt nu het controlecentrum als de kaart daarlangs gaat.
- Documentatie: README, verificatie, strategie, livegang.
