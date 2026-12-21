# Strategie en business case

## Het probleem

- Verzamelaars hebben honderden tot duizenden kaarten, maar geen goed overzicht van wat ze hebben en wat het waard is.
- Kaarten kopen van particulieren is riskant. Namaakkaarten worden steeds beter, ook namaakslabs, en via
  Marktplaats, Vinted en Facebook-groepen is er geen enkele controle. Wie bedrogen wordt, is zijn geld meestal kwijt.
- Grote marktplaatsen werken op reputatie (beoordelingen), niet op bewijs per exemplaar.

## De oplossing

KaartKluis combineert drie dingen die nu los van elkaar bestaan:

1. **Een verzamelapp**: de hele catalogus, je eigen verzameling, waarde en setvoortgang.
2. **Bewijs per exemplaar**: verificatieniveaus van "in bezit" tot "fysiek gecontroleerd" (zie
   [VERIFICATIE.md](VERIFICATIE.md)). Het niveau en de herkomst blijven bij de kaart, ook na verkoop.
3. **Een veilige markt**: het geld staat vast tot de koper de kaart heeft, en dure kaarten gaan langs ons controlecentrum.

De belofte in één zin: **jouw kaarten, aantoonbaar echt.**

## Doelgroep

- **Volwassen verzamelaars (25–45)** met een flinke collectie en geld om uit te geven. Grootste groep kopers van kaarten boven € 50.
- **Ouders** die voor hun kinderen kopen en geen verstand hebben van echt of namaak: zij zoeken zekerheid.
- **Verkopers en kleine winkels** die meer willen vragen omdat hun kaart aantoonbaar echt is.
- Eerst Nederland en België; daarna Duitsland (grootste Europese markt).

## Verdienmodel

| Bron | Bedrag | Opmerking |
|---|---|---|
| Commissie | 5% van de verkoopprijs, betaald door de verkoper | Ingehouden bij uitbetaling |
| Controlecentrum | € 14,95 per kaart, betaald door de koper | Verplicht vanaf € 250, optioneel vanaf € 50 |
| Later: Plus-abonnement | bijv. € 4,99 per maand | Onbeperkt scannen, prijsalarmen, waarderapport voor de verzekering, lagere commissie |
| Later: gradingservice | opslag per kaart | Kaarten verzameld insturen naar PSA/CGC via ons |
| Later: geverifieerde winkels | maandbedrag | Winkelbadge, bulkupload, eigen pagina |

Voorbeeld, een kaart van € 340 via het controlecentrum: € 17 commissie plus € 14,95 controle, samen € 31,95
omzet. Daartegenover staan de betaalkosten (een paar tientjes cent bij iDEAL), de afhandeling in het
controlecentrum (tijd, verpakking, verzekering) en de AI-beoordeling (enkele centen per verificatie).

## Concurrentie

| Partij | Sterk | Zwak, waar wij het verschil maken |
|---|---|---|
| Cardmarket | Grootste markt van Europa, prijsreferentie | Vertrouwen via beoordelingen, geen bewijs per exemplaar |
| eBay | Enorm bereik | Algemeen, echtheidsgarantie niet overal en niet voor elke prijs |
| Marktplaats, Vinted, Facebook | Gratis, lokaal | Geen controle, veel namaak en oplichting |
| Verzamelapps (Collectr, Dex e.d.) | Mooie verzameloverzichten | Geen veilige handel, geen verificatie |
| Gradingbedrijven (PSA, CGC …) | Hoogste zekerheid | Duur en traag, niet voor elke kaart de moeite |

Onze positie zit tussen gratis en onveilig (Marktplaats) en zeker maar duur (graden): **verificatie die
meegroeit met de waarde van de kaart.**

## Risico's en hoe we ze afdekken

- **Merkenrecht**: de naam bevat geen "Pokémon", we gebruiken geen officiële logo's en elke pagina heeft een disclaimer.
  Laat de naam KaartKluis checken bij het merkenregister (BOIP/EUIPO) voor de lancering.
- **Afbeeldingen en kaartdata**: komen van TCGdex. Controleer voor commercieel gebruik hun voorwaarden en die van
  de bron van de afbeeldingen; vermeld de bron (staat in de voettekst).
- **Geld van anderen vasthouden**: dat mag niet zonder vergunning. Live moet het geld via een betaalpartij met
  marktplaatsfunctie lopen (Mollie Connect, split payments), die ook de verkopers identificeert. Zie [LIVEGANG.md](LIVEGANG.md).
- **Fraude**: lagen van verificatie, signalen over alle gebruikers heen, KYC vanaf € 100, het controlecentrum voor dure kaarten.
- **Aansprakelijkheid bij controle**: duidelijke voorwaarden over wat we controleren, en een verzekering voor kaarten in ons bezit.
- **Privacy (AVG)**: foto's en video's zijn persoonsgegevens als er iets van de gebruiker op staat. Bewaartermijn vastleggen,
  EXIF-gegevens worden al verwijderd, privémedia zijn alleen voor eigenaar en moderators.

## Routekaart

1. **Lokaal MVP**: klaar. Volledige catalogus, verzameling, verificatie, markt met nagebootste betalingen, beheer, tests.
2. **Gesloten bèta**: online op een eigen server met HTTPS, Mollie in testmodus, 30–50 verzamelaars die echt met de
   camera verifiëren. Meten: hoe lang duurt een verificatie, hoeveel worden afgewezen, wat kost de AI per stuk.
3. **Lancering NL/BE**: Mollie Connect live, KYC, controlecentrum op één locatie, voorwaarden door een jurist.
4. **Groei**: Plus-abonnement, gradingservice, Japanse kaarten, app voor op het beginscherm (PWA), Duitsland.

## Wat we meten

- Aantal kaarten in verzamelingen en geverifieerde exemplaren.
- Conversie van advertentie naar verkoop, en omzet per maand.
- Percentage geschillen en terugbetalingen (doel: onder 1%).
- Doorlooptijd verificatie (doel: binnen een werkdag) en controlecentrum (doel: binnen twee werkdagen).
