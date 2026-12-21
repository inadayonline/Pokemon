# Verificatie: hoe bewijzen we dat een kaart echt is?

Een foto bewijst weinig: hij kan van internet komen, van iemand anders zijn, of een goede namaakkaart tonen.
KaartKluis lost dat op met **lagen**. Elke laag maakt fraude duurder, en hoe meer een kaart waard is, hoe meer
lagen verplicht zijn. Elk exemplaar draagt zijn niveau als badge, en dat niveau reist mee bij verkoop.

## De niveaus

| Niveau | Naam | Hoe je het haalt | Wat het bewijst |
|---|---|---|---|
| 0 | Niet geverifieerd | Kaart toevoegen | Niets; alleen een claim |
| 1 | In bezit bevestigd | Foto's in de app met een eenmalige code, zonder video | De gebruiker heeft de kaart nu fysiek in handen |
| 2 | Echtheidsscan geslaagd | Video van 8 seconden (kantelen en omdraaien) + foto's voor- en achterkant met code, beoordeeld door AI en een moderator | Bezit + de kaart ziet er echt uit (drukwerk, holo, achterkant) |
| 3 | Gradingcertificaat bevestigd | Certificaatnummer van PSA, BGS, CGC e.d., opgezocht en vergeleken met de foto van de slab | Een erkend gradingbedrijf heeft de kaart echt verklaard |
| 4 | Fysiek gecontroleerd | De kaart is door ons controlecentrum gegaan | Wij hebben hem zelf in handen gehad |

## De verificatieflow (niveau 1 en 2)

1. De gebruiker kiest een exemplaar en start een verificatie. Bij meerdere stuks wordt er één apart gezet.
2. KaartKluis geeft een **eenmalige code van 4 tekens**, 20 minuten geldig. De gebruiker schrijft die met de
   hand op een papiertje naast de kaart.
3. In de app (alleen de camera, geen bestand kiezen) neemt de gebruiker op:
   - een video van 8 seconden waarin de kaart kantelt (het holo-effect beweegt) en omdraait;
   - een foto van de voorkant en van de achterkant, met de code in beeld.
4. Na het indienen draait de analyse op de achtergrond:
   - **hashes**: sha256 (exact dezelfde foto) en dHash (bijna dezelfde foto) tegen alle eerdere uploads van alle gebruikers;
   - **officiële scan**: lijkt de foto te veel op de catalogusafbeelding, dan is hij waarschijnlijk van internet gehaald;
   - **AI-beoordeling** (Claude, als die aan staat): staat de code erop, is het dezelfde kaart, kloppen drukwerk,
     lettertype, kleuren, achterkant en holo-patroon? Het resultaat is advies met per punt een oordeel.
5. Een moderator ziet foto's, video, de officiële afbeelding, alle signalen en het AI-advies naast elkaar,
   loopt een checklist af en kiest: goedkeuren op niveau 1 of 2, of afwijzen met een toelichting.
   Goedkeuren kan alleen als minstens "controlecode zichtbaar" en "zelfde kaart" zijn afgevinkt.
   Vermoedelijke namaak wordt gelogd en telt mee in het profiel van de gebruiker.

Waarom dit werkt:

- **De code** maakt oude of gestolen foto's waardeloos: die kunnen de code van vandaag niet bevatten.
- **Alleen de camera** voorkomt dat iemand bewerkte of gedownloade beelden uploadt. Lokaal kan bestand kiezen
  wel, om te testen; live staat dat altijd uit.
- **De video** laat dingen zien die een foto verbergt: het holo-effect, de dikte van de kaart, de achterkant.
- **Hashes over alle gebruikers** vangen dezelfde kaart die door twee accounts wordt "bezeten".

## Niveau 3: gradingcertificaten

De gebruiker vult bedrijf, certificaatnummer en cijfer in en maakt een foto van de slab. Daarna:

- Elk certificaatnummer kan maar aan **één account** gekoppeld zijn. Een tweede claim wordt geblokkeerd en
  komt als signaal bij de moderator (vaak een namaakslab of een gestolen kaart).
- Met een `PSA_API_TOKEN` zoekt KaartKluis het certificaat zelf op bij PSA en vergelijkt kaart, set en cijfer.
  Zonder token zoekt de moderator het op via de link naar de site van het gradingbedrijf.
- Namaakslabs bestaan. Daarom kijkt de moderator ook naar het label, het hologram en de behuizing op de foto.

## Niveau 4: het controlecentrum

Bij een verkoop via het controlecentrum stuurt de verkoper de kaart naar ons in plaats van naar de koper.
Wij controleren hem fysiek (loep, licht, gewicht, vergelijking met bekende echte exemplaren) en sturen hem door.
Klopt de kaart niet, dan krijgt de koper zijn geld terug en gaat de kaart terug naar de verkoper.
Een kaart die erdoor is, krijgt niveau 4.

## Regels voor verkopen

| Prijs | Minimaal niveau | Extra |
|---|---|---|
| tot € 20 | 0 | Badge "niet geverifieerd" is zichtbaar voor de koper |
| € 20 – € 250 | 2 | Koper kan vanaf € 50 zelf kiezen voor controle (€ 14,95) |
| vanaf € 250 | 2 | Verplicht via het controlecentrum, tenzij de kaart niveau 3 heeft |
| vanaf € 100 | — | De verkoper moet zijn identiteit hebben geverifieerd (KYC) |

Verder: het geld staat vast tot de koper de kaart heeft bevestigd (of 14 dagen na verzending niets meldt),
pakketten vanaf € 100 zijn verplicht verzekerd, en de volledige herkomst van een exemplaar (toegevoegd,
geverifieerd, verkocht) is zichtbaar op de advertentie en gaat mee naar de nieuwe eigenaar.

## Wat we nog niet doen

- Een echte KYC-koppeling (nu zet een beheerder de ID-status met de hand).
- Automatische opzoeking bij BGS, CGC en SGC (die hebben geen openbare API).
- Een eigen beeldmodel voor namaakdetectie; nu doet Claude de eerste beoordeling en beslist een mens.
