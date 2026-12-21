# Livegang: van lokaal naar online

Lokaal werkt alles. Voor een echte site is het volgende nodig, in deze volgorde.

## 1. Server

- Draai KaartKluis **apart van andere sites** op dezelfde server: een eigen gebruiker, een eigen map,
  een eigen poort, een eigen systemd-service en een eigen nginx-serverblok. Raak de configuratie van
  andere sites niet aan; voeg alleen een nieuw bestand toe in `sites-available` en test met `nginx -t` vóór een reload.
- Installeren:
  ```bash
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt gunicorn
  .venv/bin/python scripts/import_cards.py
  ```
- Starten met gunicorn achter nginx:
  ```bash
  .venv/bin/gunicorn -w 3 --threads 4 -b 127.0.0.1:4330 server:app
  ```
- Zet `TRUST_PROXY=1` in `.env` als nginx ervoor staat, zodat het IP-adres van de bezoeker klopt
  (nodig voor de rate limiting) en de site weet dat hij via HTTPS draait.
- nginx: `client_max_body_size 60m;` (video's), en serveer `/static/` direct uit `kaartkluis/static/`.

## 2. HTTPS

Verplicht. Browsers geven de camera alleen vrij op een beveiligde verbinding, en de verificatie werkt alleen met
de camera. Gebruik Let's Encrypt (certbot) voor het eigen domein.

## 3. Instellingen (`.env`)

| Instelling | Live |
|---|---|
| `PUBLIC_BASE_URL` | `https://jouwdomein.nl`. Hiermee gaan ook alle lokale testopties uit (nagebootst betalen, bestand kiezen). |
| `SECRET_KEY` | Een vaste, lange willekeurige waarde. |
| `MOLLIE_API_KEY` | Eerst `test_…`, pas na de proef `live_…`. |
| `AI_SCAN` | `on`, met `ANTHROPIC_API_KEY` (op een server is een sleutel handiger dan `ant auth login`). |
| `PSA_API_TOKEN` | Aanvragen bij PSA. |
| `HUB_ADDRESS` | Het echte adres van het controlecentrum. |
| `TRUST_PROXY` | `1` achter nginx. |

## 4. Betalen: Mollie

1. Maak een Mollie-account en test met de testsleutel: betalen, mislukken, annuleren, verlopen en terugbetalen.
   De webhook (`/api/mollie/webhook`) moet van buitenaf bereikbaar zijn; lokaal kan dat niet, online wel.
2. **Voor de echte lancering: Mollie Connect.** Nu komt al het geld op de rekening van KaartKluis en betaal je
   verkopers met de hand uit. Geld van anderen vasthouden mag niet zonder vergunning. Met Mollie Connect
   (split payments) krijgt elke verkoper een eigen Mollie-account, gaat zijn deel direct daarheen en houdt
   KaartKluis alleen de commissie. Mollie doet dan ook de identiteitscontrole (KYC) van verkopers.
3. Pas daarna de uitbetalingen in `market.py` en het beheerscherm Uitbetalingen aan op Connect.

## 5. Identiteitsverificatie (KYC)

Nu zet een beheerder de ID-status met de hand. Live: via de onboarding van Mollie Connect, of een aparte partij
(bijvoorbeeld iDIN via de bank, Onfido of Veriff). Verplicht voor verkopers met advertenties vanaf € 100.

## 6. Vaste taken (cron)

```cron
# prijzen van kaarten die in gebruik zijn: elke nacht
15 3 * * *  cd /pad/naar/pokemon && .venv/bin/python scripts/import_cards.py --owned-only
# volledige catalogus met nieuwe sets: elke zondag
30 4 * * 0  cd /pad/naar/pokemon && .venv/bin/python scripts/import_cards.py
# back-up van de database en uploads: elke nacht
0 2 * * *   cd /pad/naar/pokemon && sqlite3 data/app.db ".backup data/backup/app-$(date +\%F).db"
```

Bewaar back-ups ook buiten de server, en zet `data/uploads` in dezelfde back-up.

## 7. Juridisch

- Algemene voorwaarden en privacyverklaring staan als **concept** op de site. Laat ze nakijken door een jurist,
  vooral: wat we controleren in het controlecentrum, aansprakelijkheid, bewaartermijn van foto's en video's.
- KvK-inschrijving, btw, en de naam KaartKluis laten checken in het merkenregister.
- Voorwaarden van TCGdex en de afbeeldingen controleren voor commercieel gebruik.

## 8. Controlecentrum

- Een vaste plek met goed licht, loep, weegschaal en referentiekaarten.
- Een werkwijze per kaart (foto's bij binnenkomst en vertrek, vastleggen in het beheerscherm).
- Verzekering voor kaarten in bewaring en onderweg.

## 9. Voor de knop omgaat

- [ ] `tests/test_app.py` slaagt op de server.
- [ ] Een complete aankoop met de Mollie-testsleutel, inclusief webhook, controlecentrum en uitbetaling.
- [ ] Verificatie met de camera op een iPhone en een Android-telefoon.
- [ ] Back-up terugzetten geprobeerd.
- [ ] Demodata niet op de live server gezet (`seed_demo.py` weigert dat ook).
