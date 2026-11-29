"""Auto voor Annemarie: elektrisch, plug-in, hybride of benzine, max EUR 10.000, NL.
Alleen automaten van bedrijven (geen particulieren), geen stationwagens, geen diesel en geen waterstof.

Haalt aanbod op van AutoScout24.nl en Marktplaats, filtert microcars, accuhuur,
schade, gewone (niet-plug-in) hybrides en auto's die kleiner zijn dan de compacte
middenklasse (segment C) eruit, geeft elke auto een score op
betrouwbaarheid model + bouwjaar + kilometerstand en schrijft docs/data.json.
Draait dagelijks via GitHub Actions (zie .github/workflows/dagelijks.yml).
"""
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

MAX_PRIJS = 10000
MIN_PRIJS = 1200          # lager = lease, huur, bod of nep
MAX_KM = 260000
MIN_JAAR = 2010
# Zonder stekker geldt alleen nog een strengere eis op bouwjaar (besluit Durk 22-10-2026: de
# grenzen op prijs en kilometerstand zijn gelijkgetrokken met die van elektrisch, want anders
# vielen goedkope maar prima auto's buiten beeld).
MIN_JAAR_BRANDSTOF = 2015   # 2013 maakt er ook Auris, Civic, Jazz en i30 bij, maar wel oudere auto's
MAX_KM_BRANDSTOF = 260000
# Uitzondering per model op MIN_JAAR_BRANDSTOF (besluit Durk 26-11-2026): een Ceed met automaat
# van 2015 of later kost bijna altijd meer dan EUR 10.000, dus voor de Ceed eerst 2014.
MIN_JAAR_MODEL = {'ceed': 2014, "cee'd": 2014}


def min_jaar_brandstof(modelwoord):
    return MIN_JAAR_MODEL.get(modelwoord, MIN_JAAR_BRANDSTOF)


# Uitzondering per model op MAX_PRIJS (besluit Durk 27-11-2026): de Ceed mag tot EUR 11.000,
# want er is meestal nog wat af te praten en tot EUR 10.000 was er geen enkele Ceed.
# Terug: MAX_PRIJS_MODEL = {}.
MAX_PRIJS_MODEL = {'ceed': 11000, "cee'd": 11000}


def max_prijs(modelwoord):
    return MAX_PRIJS_MODEL.get(modelwoord, MAX_PRIJS)


MIN_PRIJS_BRANDSTOF = 1200
# Minstens de compacte middenklasse: segment C (de Golf-klasse) of groter. Besluit Durk
# 27-10-2026, in de plaats van de oude eis "niet korter dan de Citroen C3 Pluriel". Segment A
# (stadsauto) en B (klein) vallen af; C, D, E, F en de SUV's die daarbij horen mogen wel. Staat
# een model niet in SEGMENT, dan valt de auto niet af; dan weten we het simpelweg niet.
SEGMENT_MIN = 'C'
SEGMENT_ORDE = ['A', 'B', 'C', 'D', 'E', 'F']
SEGMENT_NAAM = {'A': 'Stadsauto', 'B': 'Klein', 'C': 'Compacte middenklasse',
                'D': 'Middenklasse', 'E': 'Hogere middenklasse', 'F': 'Topklasse'}
# Modellen die ondanks een te laag segment toch mee mogen doen (besluit Durk 28-10-2026: de
# BMW i3 is weliswaar segment B, maar met 3.999 mm en vier zitplaatsen wil Durk hem zien).
SEGMENT_UITZONDERING = {'i3': 'BMW i3'}
TZ = ZoneInfo('Europe/Amsterdam')
VERSIE = '1.24.0'       # ophogen bij elke release, zie docs/VERSIES.md

# Besluit Durk 22-11-2026: alleen aanbod van bedrijven, geen stationwagens, geen diesel, geen waterstof.
ALLEEN_BEDRIJVEN = True
ALLEEN_AUTOMAAT = True    # besluit Durk 22-11-2026: Annemarie wil automaat rijden
STATIONWAGEN = re.compile(
    r'stationwagon|\bstation\b|sportswagon|sporty\s?wagon|\bwagon\b|touring\s?sports?|\bts\b|\bsw\b'
    r'|estate|kombi|\bcombi\b|tourer|sportbrake|shooting\s?brake|\bbreak\b|\bavant\b|\bvariant\b'
    r'|\bclubman\b', re.I)

ROOT = Path(__file__).parent
DATA = ROOT / 'docs' / 'data.json'
GEZIEN = ROOT / 'docs' / 'gezien.json'

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
    'Accept-Language': 'nl-NL,nl;q=0.9',
}

# Microcars, brommobielen (ook Citroën Ami), quadricycles, Smarts en bestelbussen: nooit tonen.
UITSLUITEN = [
    'ami', 'smart', 'rocks', 'twizy', 'biro', 'estrima', 'aixam', 'ligier', 'microcar',
    'chatenet', 'microlino', 'tazzari', 'topolino', 'brommobiel', '45 km', '45km', 'bellier',
    'jdm', 'casalini', 'kewet', 'buddy', 'reva', 'think city', 'goupil', 'club car',
    'lpg', 'autogas', 'lpg-g3', 'g3',
    'streetscooter', 'c-zero', 'czero', 'ion', 'i-miev', 'imiev', 'fortwo', 'for two',
    'kangoo', 'ducato', 'e-nv200', 'env200', 'bestel', 'express', 'maxi', 'cargo', 'vito',
    'e-ducato', 'master', 'transit', 'golfkar', 'quad', 'renault fluence',
    # Bestelbussen die er nog doorheen kwamen (een Peugeot Partner Electric haalde de lijst).
    'partner', 'berlingo', 'caddy', 'combo', 'doblo', 'nv200', 'proace', 'vivaro',
    'transporter', 'boxer', 'jumper', 'jumpy', 'expert', 'scudo', 'bipper', 'nemo',
]
# Accu niet bij de koop inbegrepen (maandelijkse huur) of overige ellende.
ELLENDE = [
    'huur accu', 'huuraccu', 'accuhuur', 'accu huur', 'ex accu', 'ex. accu', 'excl accu',
    'excl. accu', 'exclusief accu', 'zonder accu', 'accu moet', 'batterijhuur', 'huurbatterij',
    'schade', 'defect', 'export', 'opknapper', 'niet rijdend', 'starten niet', 'motor kapot',
    'huren', 'renting', 'onderdelen', 'sloop', 'accupakket moet',
]
# Advertenties waarin de genoemde prijs niet de hele prijs is: "ACTIE! BETAAL NU 50% 7950, DE REST
# LATER" staat voor 7.950 in de lijst terwijl de auto 16.000 kost. Altijd weg.
# Handelaren die meerdere auto's in een advertentie zetten ("4X TOYOTA AYGO"): de prijs en de
# kilometerstand horen dan bij geen enkele auto in het bijzonder.
PARTIJ = re.compile(r'^\s*\d{1,2}\s*x\b', re.I)

PRIJS_TRUC = re.compile(
    r'betaal\w*\s*(je\s*|u\s*)?(nu\s*)?(de\s*helft|\d{1,2}\s*%)|\d{1,2}\s*%\s*(aan|voor)?betal|'
    r'rest(erend)?\s*(bedrag|deel)|rest\s*(betaal|later|bij\s*aflevering|na\s*aflevering|in\s*termijnen)',
    re.I)

# Handelaren in schadeauto's die schade niet altijd in de advertentie zetten. Aanvullen als er
# een kapotte auto in de lijst opduikt.
SCHADE_VERKOPERS = ['mettler', 'schade', 'damage', 'bdw', 'export', 'demontage', 'sloperij']

# Woorden die zeggen dat de accu wél gekocht is (heft "accu" in ELLENDE niet op, wel informatief).
KOOPACCU = ['koopaccu', 'koop accu', 'incl accu', 'incl. accu', 'inclusief accu', 'accu in eigendom']

# Betrouwbaarheid per model, 1-10 (eigen inschatting op basis van ANWB/TÜV/ADAC-pech- en
# gebruikerservaringen; voor EV's weegt accuveroudering mee). (merk, modelwoord) -> (score, soort, toelichting)
# Dit is ook de toelatingslijst: een model dat hier niet staat, komt niet op de site.
MODELLEN = [
    # Elektrisch
    ('hyundai', 'ioniq', 9.0, None, 'Zeer betrouwbaar, zuinig, accu houdt goed stand'),
    ('kia', 'niro', 8.5, None, 'Betrouwbaar, ruim, 7 jaar fabrieksgarantie (check overdraagbaar)'),
    ('hyundai', 'kona', 8.5, None, 'Betrouwbaar, goede actieradius'),
    ('volkswagen', 'e-golf', 8.5, 'EV', 'Degelijk, geen bekende accuproblemen'),
    ('volkswagen', 'golf', 8.0, None, ''),
    ('volkswagen', 'e-up', 8.0, 'EV', 'Klein maar echte auto, simpel en betrouwbaar'),
    ('volkswagen', 'up', 8.0, None, ''),
    ('skoda', 'citigo', 8.0, None, 'Zelfde techniek als VW e-Up'),
    ('seat', 'mii', 8.0, None, 'Zelfde techniek als VW e-Up'),
    ('kia', 'soul', 7.5, None, 'Betrouwbaar, ruim instappen; 27 kWh-accu veroudert sneller'),
    ('opel', 'ampera-e', 8.0, 'EV', 'Grote accu; check terugroepactie accu uitgevoerd'),
    ('nissan', 'leaf', 7.0, 'EV', 'Simpele techniek; accu zonder koeling, check SoH (accustaat)'),
    ('bmw', 'i3', 6.5, None, 'Licht en sterk (carbon); onderhoud bij BMW duur'),
    ('renault', 'zoe', 6.5, 'EV', 'Alleen met koopaccu tonen; check laadsysteem'),
    ('dacia', 'spring', 6.0, 'EV', 'Eenvoudig, klein, laag vermogen'),
    ('fiat', '500e', 5.5, 'EV', 'Meestal Amerikaanse import; onderdelen lastig'),
    ('peugeot', 'e-208', 7.5, 'EV', ''),
    ('mercedes', 'b 250e', 5.5, 'EV', 'Tesla-aandrijving; reparaties duur'),
    ('mercedes-benz', 'b 250e', 5.5, 'EV', 'Tesla-aandrijving; reparaties duur'),
    ('ford', 'focus', 5.5, None, 'Weinig verkocht, onderdelen lastig'),
    ('tesla', 'model s', 5.0, 'EV', 'Prachtig, maar reparaties (scherm, aandrijving) zeer duur'),
    ('renault', 'twingo', 6.5, 'EV', ''),
    # Plug-in hybride
    ('toyota', 'prius', 9.5, None, 'Toyota-hybride: de betrouwbaarste techniek die er is'),
    ('mitsubishi', 'outlander', 7.0, 'PHEV', 'Robuuste techniek, ruime SUV; verbruik hoog als je niet laadt'),
    ('chevrolet', 'volt', 7.5, 'PHEV', 'Aandrijving zeer betrouwbaar, accu houdt goed stand'),
    ('opel', 'ampera', 7.5, 'PHEV', 'Zelfde techniek als Chevrolet Volt'),
    ('ford', 'c-max', 7.0, None, 'Ford-hybridesysteem met e-CVT, degelijk'),
    ('kia', 'optima', 7.5, None, ''),
    ('hyundai', 'sonata', 7.0, None, ''),
    ('volkswagen', 'passat', 6.0, None, 'GTE: complexe techniek (DSG + accu)'),
    ('audi', 'a3', 6.0, None, 'e-tron: complexe techniek (S tronic + accu)'),
    ('bmw', '225xe', 6.0, 'PHEV', ''),
    ('bmw', '330e', 6.0, 'PHEV', ''),
    ('bmw', '2-serie', 6.0, None, ''),
    ('bmw', '3-serie', 6.0, None, ''),
    ('bmw', 'x5', 4.5, None, 'Onderhoud en reparaties zeer duur'),
    ('mini', 'countryman', 5.5, None, ''),
    ('volvo', 'v60', 4.5, None, 'D6 dieselhybride: bekend om storingen, dure reparaties'),
    ('volvo', 'xc90', 4.5, None, 'T8: complex, dure reparaties'),
    ('volvo', 'v90', 5.0, None, ''),
    ('volvo', 's90', 5.0, None, ''),
    ('mercedes', 'c 350', 5.0, None, ''),
    ('mercedes-benz', 'c 350', 5.0, None, ''),
    ('porsche', 'cayenne', 4.0, None, 'Reparaties extreem duur'),
    ('porsche', 'panamera', 4.0, None, 'Reparaties extreem duur'),
    ('peugeot', '3008', 6.0, None, ''),
    ('peugeot', '508', 5.0, None, ''),
    # Waterstof (brandstofcel). Rijden op waterstof kost ongeveer vijf keer zoveel als op stroom
    # en er zijn maar een stuk of twintig tankstations in Nederland, dus de score blijft laag.
    ('toyota', 'mirai', 5.0, 'H2', 'Toyota-kwaliteit, maar brandstofcel en waterstoftanks: alleen dealeronderhoud'),
    ('hyundai', 'nexo', 5.0, 'H2', 'Brandstofcel; onderdelen en kennis schaars'),
    ('hyundai', 'ix35', 4.5, 'H2', 'Eerste generatie brandstofcel; onderdelen lastig'),
    # Benzine en gewone hybride. Alleen modellen met een bewezen reputatie; zie ZONDER_STEKKER.
    ('toyota', 'aygo', 9.0, None, 'Simpel en zuinig, er gaat vrijwel niets kapot'),
    ('toyota', 'yaris', 9.0, None, 'Toyota-betrouwbaarheid; de hybride is nog zuiniger'),
    ('toyota', 'auris', 8.5, None, 'Ruimer dan de Yaris, zelfde techniek'),
    ('honda', 'jazz', 8.5, None, 'Ruim, hoge instap, zeer betrouwbaar'),
    ('honda', 'civic', 8.0, None, ''),
    ('kia', 'sportage', 7.5, None, '1.6 GDI zonder turbo, 7 jaar fabrieksgarantie vanaf nieuw'),
    ('hyundai', 'tucson', 7.5, None, 'Zelfde 1.6 GDI en platform als de Kia Sportage'),
    ('toyota', 'avensis', 8.5, None, 'Toyota-degelijkheid en veel ruimte; 1.8 Valvematic zonder turbo'),
    ('mitsubishi', 'asx', 7.5, None, '1.6 zonder turbo met distributieketting, handgeschakeld: eenvoudige techniek'),
    ('lexus', 'ct', 8.5, None, 'Prius-techniek in een nettere jas'),
    ('suzuki', 'swift', 8.0, None, 'Licht en eenvoudig'),
    ('kia', 'picanto', 8.0, None, 'Goedkoop in onderhoud, 7 jaar fabrieksgarantie'),
    ('kia', 'rio', 7.5, None, ''),
    ('kia', 'ceed', 7.5, None, ''),
    ('kia', "cee'd", 7.5, None, ''),
    ('hyundai', 'i10', 8.0, None, 'Zelfde techniek als de Kia Picanto'),
    ('hyundai', 'i20', 7.5, None, ''),
    ('hyundai', 'i30', 7.5, None, ''),
    # Mazda staat er bewust niet in (verzoek Durk 30-10-2026). De maten van de 2, 3 en MX-30
    # blijven in GEWICHT, LENGTE en SEGMENT staan, zodat terugzetten alleen deze regels kost.
    ('skoda', 'fabia', 7.5, None, ''),
    ('volkswagen', 'polo', 7.5, None, ''),
    ('seat', 'ibiza', 7.0, None, 'Zelfde techniek als de VW Polo'),
    ('peugeot', '108', 8.0, None, 'Zelfde auto als de Toyota Aygo'),
    ('citroen', 'c1', 8.0, None, 'Zelfde auto als de Toyota Aygo'),
    ('citroën', 'c1', 8.0, None, 'Zelfde auto als de Toyota Aygo'),
]

# Modellen die ook zonder stekker mogen meedoen: modelwoord -> (pad op AutoScout24, liter per 100 km).
# Alleen wat hier staat, komt als benzine of gewone hybride op de site. Bewust niet: Renault, Fiat
# en Alfa met benzinemotor, de Opel 1.4 Turbo, de Ford 1.0 EcoBoost (koelvloeistof, distributieriem)
# en alles met een DSG- of CVT-automaat van voor 2015.
ZONDER_STEKKER = {
    'aygo': ('toyota/aygo', 4.8), 'yaris': ('toyota/yaris', 5.3), 'auris': ('toyota/auris', 6.0),
    'prius': ('toyota/prius', 4.5), 'jazz': ('honda/jazz', 5.6), 'civic': ('honda/civic', 6.2),
    'asx': ('mitsubishi/asx', 7.0), 'ct': ('lexus/ct', 4.6),
    'ioniq': (None, 4.5), 'niro': (None, 4.7),
    'sportage': ('kia/sportage', 8.0), 'tucson': ('hyundai/tucson', 8.0),
    'avensis': ('toyota/avensis', 7.0), 'swift': ('suzuki/swift', 5.2), 'picanto': ('kia/picanto', 5.0),
    'rio': ('kia/rio', 5.5), 'ceed': ('kia/ceed', 6.0), "cee'd": (None, 6.0),
    'i10': ('hyundai/i10', 5.0), 'i20': ('hyundai/i20', 5.5), 'i30': ('hyundai/i30', 6.2),
    'fabia': ('skoda/fabia', 5.3),
    'polo': ('volkswagen/polo', 5.4), 'ibiza': ('seat/ibiza', 5.5), '108': ('peugeot/108', 4.8),
    'c1': ('citroen/c1', 4.8),
}
# Zuiniger als het een hybride is (dezelfde auto, andere aandrijving).
HYBRIDE_VERBRUIK = {'yaris': 4.2, 'auris': 4.5, 'jazz': 4.8, 'prius': 4.5, 'ct': 4.6,
                    'ioniq': 4.5, 'niro': 4.7}

# (merk, modelwoord) voor de zoekopdrachten per model op Marktplaats.
BENZINE_PAREN = []
for _merk, _model, *_rest in MODELLEN:
    if _model in ZONDER_STEKKER and _model not in {x[1] for x in BENZINE_PAREN}:
        BENZINE_PAREN.append((_merk, _model))

# Echte automerken. Model onbekend maar merk hier = neutrale score; merk niet hier = weg
# (vangt de vele Chinese microcars en brommobielen af).
GANGBARE_MERKEN = {
    'alfa romeo', 'audi', 'bmw', 'byd', 'chevrolet', 'citroen', 'citroën', 'cupra', 'dacia', 'ds',
    'fiat', 'ford', 'honda', 'hyundai', 'jaguar', 'jeep', 'kia', 'land rover', 'lexus', 'lynk & co',
    'mercedes', 'mercedes-benz', 'mg', 'mini', 'mitsubishi', 'nissan', 'opel', 'peugeot',
    'polestar', 'porsche', 'renault', 'seat', 'skoda', 'subaru', 'suzuki', 'tesla',
    'toyota', 'volkswagen', 'volvo',
}

# Merkvoorkeur van Annemarie (leeg = alle merken). Bijv. ['Toyota', 'Kia'] geeft die merken
# een bonus van MERK_BONUS punten; ze blijven ook met andere merken vergeleken.
MERK_VOORKEUR = []

# Alleen deze modellen op de site (besluit Durk 21-11-2026: Kia Ceed en Toyota Auris).
# Leeg = alle modellen uit MODELLEN. Terug naar de oude situatie: zet dit op set(), of
# git checkout v1.16.2 (tag van de laatste versie met alle modellen).
# Modelwoord -> naam; de site deelt de auto's dan per model in (keuze Durk 21-11-2026).
ALLEEN_MODELLEN = {'ceed': 'Kia Ceed', "cee'd": 'Kia Ceed', 'auris': 'Toyota Auris'}
MERK_BONUS = 5

# Resterende levensduur (ANWB-tip "kijk naar de resterende levensduur"). Alleen informatie, telt
# niet mee in de score (besluit Durk 12-11-2026). Grove schatting op basis van de betrouwbaarheid
# van het model: betrouwbaarheid 8 geeft 310.000 km en 20 jaar, betrouwbaarheid 5 geeft 250.000 km
# en 17 jaar. Wat het eerst op is (jaren of km bij KM_PER_JAAR), bepaalt de uitkomst.
LEVENSDUUR_KM_BASIS, LEVENSDUUR_KM_PER_PUNT = 150000, 20000
LEVENSDUUR_JAAR_BASIS, LEVENSDUUR_JAAR_PER_PUNT = 12, 1
KM_PER_JAAR = 12000

# ANWB Koerslijst: richtprijs op kenteken of merk/model/bouwjaar. Alleen een knop per auto,
# geen automatisch ophalen (staat op de Nee-lijst; besluit Durk 12-11-2026).
ANWB_KOERSLIJST = 'https://www.anwb.nl/auto/koerslijst'

# Waterstof. De pompprijs liep in 2026 uiteen van ongeveer EUR 10 (Teal Mobility) tot EUR 25 per
# kilo (ANWB-overzicht); EUR 15 is een redelijk midden. Verbruik in kilo per 100 km en een
# realistisch zomerbereik per model (fabrieksopgaven liggen een stuk hoger).
H2_PRIJS = 15.00
H2_VERBRUIK = {'mirai': 1.0, 'nexo': 0.95, 'ix35': 1.05}
H2_VERBRUIK_ONBEKEND = 1.0
H2_BEREIK = {'mirai': 420, 'nexo': 550, 'ix35': 380}
H2_BEREIK_ONBEKEND = 400
H2_STATIONS = 20      # ruwweg het aantal openbare waterstofstations in Nederland (2026)
# Een advertentie moet zelf zeggen dat het waterstof is: een gewone benzine-ix35 doet niet mee.
WATERSTOF_WOORDEN = re.compile(r'waterstof|hydrogen|\bfcev\b|\bfcv\b|\bfuel\s?cell\b|\bmirai\b|\bnexo\b', re.I)

# Woorden die een plug-in hybride verraden (nodig omdat "hybride" ook gewone hybrides bevat).
PHEV_WOORDEN = re.compile(
    r'plug[\s-]?in|\bphev\b|\bgte\b|e-tron|\benergi\b|\b\d{3}x?e\b|\bt8\b|\bd6\b|twin engine|'
    r'e-hybrid|\bvolt\b|\bampera\b|\brex\b|range extender|recharge|\b40e\b|\bi8\b|\bt6 awd\b',
    re.I)


def norm(s):
    return re.sub(r'\s+', ' ', (s or '').lower()).strip()


def bevat(tekst, woorden):
    """Woordgrens-match zodat 'ion' niet in 'navigation' en 'ami' niet in 'familie' matcht."""
    for w in woorden:
        if re.search(r'(?<![a-z0-9])' + re.escape(w) + r'(?![a-z0-9])', tekst):
            return w
    return None


def zoek_model(merk, tekst):
    merk = norm(merk)
    for m, model, score, soort, uitleg in MODELLEN:
        if m == merk and re.search(r'(?<![a-z0-9])' + re.escape(model) + r'(?![a-z0-9])', tekst):
            return score, soort, uitleg, GEWICHT.get(model), model
    if merk in GANGBARE_MERKEN:
        return 5.5, None, 'Model niet in de lijst: neutrale betrouwbaarheid', None, None
    return None  # onbekend merk: bijna altijd een microcar of brommobiel


# ---------------------------------------------------------------- vaste lasten

# Gewicht leeg voertuig (kg, kentekenbewijs) per model, typische uitvoering. Bepaalt de wegenbelasting.
GEWICHT = {
    'ioniq': 1420, 'niro': 1600, 'kona': 1610, 'e-golf': 1510, 'golf': 1540, 'e-up': 1140, 'up': 1140,
    'citigo': 1160, 'mii': 1160, 'soul': 1490, 'ampera-e': 1625, 'leaf': 1450, 'i3': 1250, 'zoe': 1450,
    'spring': 970, '500e': 1265, 'e-208': 1455, 'b 250e': 1650, 'focus': 1645, 'model s': 2100,
    'twingo': 1110, 'mx-30': 1645, 'prius': 1450, 'outlander': 1810, 'volt': 1715,
    'ampera': 1715, 'c-max': 1720, 'optima': 1720, 'sonata': 1700, 'passat': 1700, 'a3': 1540,
    '225xe': 1660, '330e': 1660, '2-serie': 1660, '3-serie': 1660, 'x5': 2230, 'countryman': 1735,
    'v60': 1980, 'xc90': 2300, 'v90': 2000, 's90': 2000, 'c 350': 1780, 'cayenne': 2350,
    'panamera': 2170, '3008': 1900, '508': 1800,
}
GEWICHT.update({
    'aygo': 900, 'yaris': 1050, 'auris': 1250, 'jazz': 1100, 'civic': 1300, 'ct': 1400,
    'asx': 1310, 'sportage': 1450, 'tucson': 1480, 'avensis': 1450, 'swift': 950, 'picanto': 900, 'rio': 1100, 'ceed': 1250, "cee'd": 1250, 'i10': 950,
    'i20': 1050, 'i30': 1250, '3': 1250, '2': 1050, 'fabia': 1050, 'polo': 1100, 'ibiza': 1100,
    '108': 900, 'c1': 900,
})
GEWICHT.update({'mirai': 1850, 'nexo': 1890, 'ix35': 1830})   # waterstof
GEWICHT_ONBEKEND = {'Elektrisch': 1500, 'Plug-in hybride': 1700, 'Hybride': 1300, 'Benzine': 1200,
                    'Waterstof': 1850}

# Lengte in mm per model, typische uitvoering (5-deurs hatchback of sedan waar dat de gangbare is).
# Alleen informatie op de site: er wordt niet meer op lengte gefilterd, dat doet SEGMENT.
LENGTE = {
    'ioniq': 4470, 'niro': 4355, 'kona': 4180, 'e-golf': 4270, 'golf': 4258, 'e-up': 3600,
    'up': 3540, 'citigo': 3597, 'mii': 3557, 'soul': 4140, 'ampera-e': 4166, 'leaf': 4445,
    'i3': 3999, 'zoe': 4084, 'spring': 3734, '500e': 3571, 'e-208': 4055, 'b 250e': 4359,
    'focus': 4358, 'model s': 4979, 'twingo': 3615, 'mx-30': 4395, 'prius': 4460,
    'outlander': 4695, 'volt': 4498, 'ampera': 4498, 'c-max': 4380, 'optima': 4855,
    'sonata': 4855, 'passat': 4767, 'a3': 4313, '225xe': 4342, '330e': 4633, '2-serie': 4342,
    '3-serie': 4633, 'x5': 4886, 'countryman': 4299, 'v60': 4628, 'xc90': 4950, 'v90': 4936,
    's90': 4963, 'c 350': 4686, 'cayenne': 4918, 'panamera': 5049, '3008': 4447, '508': 4750,
}
LENGTE.update({
    'aygo': 3465, 'yaris': 3945, 'auris': 4330, 'jazz': 3955, 'civic': 4300, 'ct': 4350,
    'asx': 4365, 'sportage': 4480, 'tucson': 4475, 'avensis': 4820, 'swift': 3850, 'picanto': 3595, 'rio': 4045, 'ceed': 4310, "cee'd": 4310, 'i10': 3665,
    'i20': 4035, 'i30': 4300, '3': 4580, '2': 4060, 'fabia': 3992, 'polo': 3972, 'ibiza': 4061,
    '108': 3475, 'c1': 3466,
})
LENGTE.update({'mirai': 4890, 'nexo': 4670, 'ix35': 4410})   # waterstof

# Segment per model volgens de Europese indeling (A stadsauto, B klein, C compacte middenklasse,
# D middenklasse, E hogere middenklasse, F topklasse). SUV's en MPV's krijgen het segment van de
# auto waarop ze gebouwd zijn: de Mini Countryman en de Peugeot 3008 zijn C, de Mitsubishi
# Outlander D, de BMW X5 en de Volvo XC90 E. Grensgevallen die bewust B zijn (en dus afvallen):
# BMW i3 (3.999 mm), Renault ZOE, Hyundai Kona, Kia Soul, Opel Ampera-e, Peugeot e-208, Toyota
# Yaris, Honda Jazz, VW Polo en Skoda Fabia. Bewust C: Mercedes B-klasse (C-MPV) en Mazda MX-30.
SEGMENT = {
    'ioniq': 'C', 'niro': 'C', 'kona': 'B', 'e-golf': 'C', 'golf': 'C', 'e-up': 'A', 'up': 'A',
    'citigo': 'A', 'mii': 'A', 'soul': 'B', 'ampera-e': 'B', 'leaf': 'C', 'i3': 'B', 'zoe': 'B',
    'spring': 'A', '500e': 'A', 'e-208': 'B', 'b 250e': 'C', 'focus': 'C', 'model s': 'F',
    'twingo': 'A', 'mx-30': 'C', 'prius': 'C', 'outlander': 'D', 'volt': 'C', 'ampera': 'C',
    'c-max': 'C', 'optima': 'D', 'sonata': 'D', 'passat': 'D', 'a3': 'C', '225xe': 'C',
    '330e': 'D', '2-serie': 'C', '3-serie': 'D', 'x5': 'E', 'countryman': 'C', 'v60': 'D',
    'xc90': 'E', 'v90': 'E', 's90': 'E', 'c 350': 'D', 'cayenne': 'E', 'panamera': 'F',
    '3008': 'C', '508': 'D',
}
SEGMENT.update({
    'aygo': 'A', 'yaris': 'B', 'auris': 'C', 'jazz': 'B', 'civic': 'C', 'ct': 'C',
    'asx': 'C', 'sportage': 'C', 'tucson': 'C', 'avensis': 'D', 'swift': 'B', 'picanto': 'A', 'rio': 'B', 'ceed': 'C', "cee'd": 'C', 'i10': 'A',
    'i20': 'B', 'i30': 'C', '3': 'C', '2': 'B', 'fabia': 'B', 'polo': 'B', 'ibiza': 'B',
    '108': 'A', 'c1': 'A',
})
SEGMENT.update({'mirai': 'E', 'nexo': 'D', 'ix35': 'C'})   # waterstof


def onder_segment(model):
    """Waar als we van dit model weten dat het onder segment C zit (stadsauto of klein)."""
    if model in SEGMENT_UITZONDERING:
        return False
    segment = SEGMENT.get(model)
    return (segment is not None
            and SEGMENT_ORDE.index(segment) < SEGMENT_ORDE.index(SEGMENT_MIN))

# Wegenbelasting per kwartaal, provincie Utrecht, 2026, uit de rekenhulp van de Belastingdienst
# (opgehaald 12-10-2026). Klasse vanaf gewicht -> (benzine, diesel). Elektrisch = 70% van benzine
# (2026-2028); plug-in hybride betaalt sinds 2026 het volle tarief van zijn brandstof.
# Woont Annemarie in een andere provincie, dan scheelt dat tot ca. 10%.
MRB_UTRECHT = [
    (1, 33, 117), (651, 44, 143), (751, 54, 169), (851, 71, 202), (951, 93, 246),
    (1051, 121, 290), (1151, 148, 334), (1251, 175, 378), (1351, 203, 422), (1451, 230, 466),
    (1551, 257, 510), (1651, 285, 554), (1751, 312, 598), (1851, 339, 642), (1951, 367, 686),
    (2051, 394, 729), (2151, 422, 773), (2251, 449, 817), (2351, 476, 861), (2451, 504, 905),
]
PREMIUM_MERKEN = {'bmw', 'mercedes', 'mercedes-benz', 'audi', 'volvo', 'mini', 'lexus', 'jaguar', 'land rover'}
DURE_MERKEN = {'tesla', 'porsche'}


def wegenbelasting(gewicht, soort, diesel):
    """Wegenbelasting per maand in euro."""
    benzine, dieseltarief = next(t[1:] for t in reversed(MRB_UTRECHT) if gewicht >= t[0])
    if soort in ('Elektrisch', 'Waterstof'):
        kwartaal = benzine * 0.7
    else:
        kwartaal = dieseltarief if diesel else benzine
    return round(kwartaal / 3)


BENZINEPRIJS = 2.10          # euro per liter aan de pomp
STROOMPRIJS = 0.28           # euro per kWh, thuis laden
KM_PER_JAAR = 12000
PHEV_BENZINEVERBRUIK = 7.0   # liter per 100 km zodra de accu leeg is
PHEV_DEEL_ELEKTRISCH = 0.5   # een plug-in rijdt ongeveer de helft van de kilometers op stroom


def brandstofkosten(a, model):
    """Benzine en stroom per maand, gerekend op KM_PER_JAAR kilometer per jaar."""
    km = KM_PER_JAAR / 12
    if a['soort'] == 'Elektrisch':
        return round(km * VERBRUIK.get(model, VERBRUIK_ONBEKEND) / 1000 * STROOMPRIJS)
    if a['soort'] == 'Waterstof':
        return round(km * H2_VERBRUIK.get(model, H2_VERBRUIK_ONBEKEND) / 100 * H2_PRIJS)
    if a['soort'] == 'Plug-in hybride':
        stroom = km * PHEV_DEEL_ELEKTRISCH * VERBRUIK.get(model, VERBRUIK_ONBEKEND) / 1000 * STROOMPRIJS
        return round(stroom + km * (1 - PHEV_DEEL_ELEKTRISCH) * PHEV_BENZINEVERBRUIK / 100 * BENZINEPRIJS)
    liter = HYBRIDE_VERBRUIK.get(model) if a['soort'] == 'Hybride' else None
    if liter is None:
        liter = (ZONDER_STEKKER.get(model) or (None, 6.0))[1]
    return round(km * liter / 100 * BENZINEPRIJS)


def verzekering(gewicht, prijs, merk):
    """Grove inschatting WA + beperkt casco per maand, 10 schadevrije jaren, bestuurder 30+.
    Zwaardere auto = hogere WA-premie; beperkt casco groeit met de waarde; premiummerken zijn duurder
    om te repareren."""
    wa = 14 + 6 * max(0, gewicht - 1000) / 500
    bc = 5 + prijs / 1000
    factor = 1.5 if norm(merk) in DURE_MERKEN else 1.25 if norm(merk) in PREMIUM_MERKEN else 1.0
    return round((wa + bc) * factor)


# ---------------------------------------------------------------- AutoScout24

# Was 20 (= 400 advertenties per brandstofsoort). Met de prijsgrens op EUR 10.000 werd die
# grens geraakt en viel alles af wat niet vers geplaatst was: de BMW 225xe en 330e kwamen
# daardoor nooit in beeld. Besluit Durk 28-10-2026: 50, en meten of de zoekactie vanzelf stopt.
MAX_PAGINAS = 50        # brede zoekopdracht op brandstof (elektrisch, plug-in)
MAX_PAGINAS_MODEL = 4   # per model (benzine); gesorteerd op nieuwste, dus dit houdt de beste over


def as24_auto(L):
    v, t = L.get('vehicle', {}), L.get('tracking', {})
    jaar = re.search(r'(\d{4})', t.get('firstRegistration') or '')
    imgs = L.get('images') or []
    return {
        'id': 'as24_' + L['id'],
        'bron': 'AutoScout24',
        'merk': v.get('make') or '',
        'model': v.get('model') or '',
        'titel': f"{v.get('make', '')} {v.get('model', '')} {v.get('modelVersionInput') or ''}".strip(),
        'prijs': int(t.get('price') or L.get('price', {}).get('priceRaw') or 0),
        'km': int(t['mileage']) if str(t.get('mileage', '')).isdigit() else None,
        'jaar': int(jaar.group(1)) if jaar else None,
        'brandstof': v.get('fuel') or '',
        'plaats': (L.get('location') or {}).get('city', '').title(),
        'verkoper': (L.get('seller') or {}).get('companyName') or 'Particulier',
        'bedrijf': (L.get('seller') or {}).get('type') == 'Dealer',
        'bak': v.get('transmission') or '',
        'url': 'https://www.autoscout24.nl' + L.get('url', ''),
        'foto': imgs[0].replace('/250x188.webp', '/480x360.webp') if imgs else '',
    }


def as24_pagina(url):
    """Een zoekpagina: geeft de advertenties en het totale aantal pagina's."""
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    tag = BeautifulSoup(r.text, 'html.parser').find('script', id='__NEXT_DATA__')
    pp = json.loads(tag.string)['props']['pageProps']
    return [as24_auto(L) for L in pp.get('listings', [])], (pp.get('numberOfPages') or 1)


def as24_zoek(naam, basis, maxpaginas):
    if ALLEEN_BEDRIJVEN:
        basis += '&custtype=D'   # alleen autobedrijven
    if ALLEEN_AUTOMAAT:
        basis += '&gear=A'
    uit = []
    for pagina in range(1, maxpaginas + 1):
        try:
            autos, paginas = as24_pagina(f'{basis}&page={pagina}')
        except Exception as e:
            print(f'  AS24 {naam} p{pagina}: {e}')
            break
        uit += autos
        if pagina >= paginas:
            break
        time.sleep(1)
    return uit


def autoscout24():
    """Elektrisch en plug-in: in een keer op brandstof. E = elektrisch, 2 = elektro/benzine,
    3 = elektro/diesel. Dat zijn kleine markten, dus de hele lijst past in een paar pagina's."""
    uit = []
    for fuel in ['E', '2']:   # 3 = elektro/diesel doet niet mee
        basis = (f'https://www.autoscout24.nl/lst?atype=C&cy=NL&fuel={fuel}&priceto={MAX_PRIJS}'
                 f'&pricefrom={MIN_PRIJS}&fregfrom={MIN_JAAR}&kmto={MAX_KM}'
                 f'&damaged_listing=exclude&sort=age&desc=1')
        uit += as24_zoek(f'fuel={fuel}', basis, MAX_PAGINAS)
    print(f'AutoScout24 stekker: {len(uit)} advertenties')
    return uit


def autoscout24_benzine():
    """Benzine per model. De hele benzinemarkt tot EUR 10.000 is te groot om te doorzoeken, maar
    alleen de modellen uit ZONDER_STEKKER komen er toch doorheen. Dus vragen we er meteen om."""
    uit = []
    paden = {}
    for m, (pad, _) in ZONDER_STEKKER.items():
        if pad and not onder_segment(m):
            jaar, prijs = paden.get(pad, (9999, 0))
            paden[pad] = (min(jaar, min_jaar_brandstof(m)), max(prijs, max_prijs(m)))
    for pad, (vanaf, tot) in sorted(paden.items()):
        basis = (f'https://www.autoscout24.nl/lst/{pad}?atype=C&cy=NL&fuel=B&priceto={tot}'
                 f'&pricefrom={MIN_PRIJS_BRANDSTOF}&fregfrom={vanaf}'
                 f'&kmto={MAX_KM_BRANDSTOF}&damaged_listing=exclude&sort=age&desc=1')
        gevonden = as24_zoek(pad, basis, MAX_PAGINAS_MODEL)
        if not gevonden:
            print(f'  let op: {pad} gaf niets terug')
        uit += gevonden
        time.sleep(1)
    print(f'AutoScout24 benzine: {len(uit)} advertenties')
    return uit


H2_PADEN = ['toyota/mirai', 'hyundai/nexo', 'hyundai/ix35']


def autoscout24_waterstof():
    """Waterstof per model. Het zijn er een handvol in heel Nederland, dus een pagina per model
    is genoeg; de ix35 bestaat ook als benzine en diesel, die vallen bij het filteren af."""
    uit = []
    for pad in H2_PADEN:
        basis = (f'https://www.autoscout24.nl/lst/{pad}?atype=C&cy=NL&priceto={MAX_PRIJS}'
                 f'&pricefrom={MIN_PRIJS}&fregfrom={MIN_JAAR}&kmto={MAX_KM}'
                 f'&damaged_listing=exclude&sort=age&desc=1')
        uit += as24_zoek(pad, basis, 1)
        time.sleep(1)
    print(f'AutoScout24 waterstof: {len(uit)} advertenties')
    return uit


# ---------------------------------------------------------------- Marktplaats

MERK_SLUG = {'volkswagen': 'Volkswagen', 'mercedes-benz': 'Mercedes-Benz', 'bmw': 'BMW',
             'mini': 'MINI', 'kia': 'Kia', 'ds': 'DS'}
NIET_PERSONENAUTO = ('bestelauto-s', 'vrachtwagens', 'campers', 'oldtimers', 'aanhangers')


def mp_auto(x, brandstof):
    attr = {a['key']: a.get('value') for a in x.get('attributes', [])}
    if (x.get('priceInfo') or {}).get('priceType') not in ('FIXED', 'MIN_BID', 'NEGOTIABLE', None):
        return None
    vip = x.get('vipUrl') or ''
    delen = vip.split('/')              # /v/auto-s/<merk>/m123-titel
    slug = delen[3] if len(delen) > 3 else ''
    if slug in NIET_PERSONENAUTO:
        return None
    imgs = x.get('imageUrls') or []
    return {
        'id': 'mp_' + x['itemId'],
        'bron': 'Marktplaats',
        'merk': MERK_SLUG.get(slug, slug.replace('-', ' ').title()),
        'model': attr.get('model') or '',
        'titel': x.get('title', ''),
        'beschrijving': x.get('categorySpecificDescription', ''),
        'prijs': ((x.get('priceInfo') or {}).get('priceCents') or 0) // 100,
        'km': int(attr['mileage']) if str(attr.get('mileage', '')).isdigit() else None,
        'jaar': int(attr['constructionYear']) if str(attr.get('constructionYear', '')).isdigit() else None,
        'brandstof': brandstof,
        'plaats': (x.get('location') or {}).get('cityName', ''),
        'verkoper': (x.get('sellerInformation') or {}).get('sellerName', ''),
        'carrosserie': attr.get('body') or '',
        'bak': attr.get('transmission') or '',
        'bedrijf': 'DEALER_ACCESS' in (x.get('traits') or []) or None,
        'url': 'https://www.marktplaats.nl' + vip if vip.startswith('/') else vip,
        'foto': ('https:' + imgs[0].replace('$_82', '$_84')) if imgs else '',
    }


def mp_zoek(naam, basis, brandstof, maxoffset):
    if ALLEEN_BEDRIJVEN:
        basis += '&attributesByKey[]=advertiser:Bedrijf'   # alleen bedrijven
    if ALLEEN_AUTOMAAT:
        basis += '&attributesByKey[]=transmission:Automaat'
    uit, offset = [], 0
    while offset < maxoffset:
        try:
            r = requests.get(f'{basis}&offset={offset}', headers=HEADERS, timeout=30)
            r.raise_for_status()
            lijst = r.json().get('listings') or []
        except Exception as e:
            print(f'  Marktplaats {naam} offset {offset}: {e}')
            break
        uit += [a for a in (mp_auto(x, brandstof) for x in lijst) if a]
        if len(lijst) < 100:
            break
        offset += 100
        time.sleep(1)
    return uit


def marktplaats():
    """Elektrisch en plug-in: in een keer op brandstof."""
    uit = []
    for soort in ['Elektrisch', 'Hybride ElektrischBenzine']:   # dieselhybride doet niet mee
        basis = ('https://www.marktplaats.nl/lrp/api/search?l1CategoryId=91&limit=100'
                 f'&attributeRanges[]=PriceCents:{MIN_PRIJS * 100}:{MAX_PRIJS * 100}'
                 f'&attributeRanges[]=constructionYear:{MIN_JAAR}:null'
                 f'&attributesByKey[]=fuel:{soort}&viewOptions=list-view'
                 '&sortBy=SORT_INDEX&sortOrder=DECREASING')
        uit += mp_zoek(soort, basis, 'Elektrisch' if soort == 'Elektrisch' else 'Hybride', 1000)
    print(f'Marktplaats stekker: {len(uit)} advertenties')
    return uit


def marktplaats_waterstof():
    """Marktplaats kent waterstof als eigen brandstof, dus een zoekopdracht volstaat."""
    basis = ('https://www.marktplaats.nl/lrp/api/search?l1CategoryId=91&limit=100'
             f'&attributeRanges[]=PriceCents:{MIN_PRIJS * 100}:{MAX_PRIJS * 100}'
             f'&attributeRanges[]=constructionYear:{MIN_JAAR}:null'
             '&attributesByKey[]=fuel:Waterstof&viewOptions=list-view'
             '&sortBy=SORT_INDEX&sortOrder=DECREASING')
    uit = mp_zoek('Waterstof', basis, 'Waterstof', 200)
    print(f'Marktplaats waterstof: {len(uit)} advertenties')
    return uit


def marktplaats_benzine():
    """Benzine per model, om dezelfde reden als bij AutoScout24."""
    uit = []
    for merk, model in BENZINE_PAREN:
        if onder_segment(model):
            continue
        zoekterm = requests.utils.quote(f'{merk} {model}')
        basis = ('https://www.marktplaats.nl/lrp/api/search?l1CategoryId=91&limit=100'
                 f'&query={zoekterm}'
                 f'&attributeRanges[]=PriceCents:{MIN_PRIJS_BRANDSTOF * 100}:{max_prijs(model) * 100}'
                 f'&attributeRanges[]=constructionYear:{min_jaar_brandstof(model)}:null'
                 f'&attributeRanges[]=mileage:null:{MAX_KM_BRANDSTOF}'
                 '&attributesByKey[]=fuel:Benzine&viewOptions=list-view'
                 '&sortBy=SORT_INDEX&sortOrder=DECREASING')
        uit += mp_zoek(f'{merk} {model}', basis, 'Benzine', 200)
        time.sleep(1)
    print(f'Marktplaats benzine: {len(uit)} advertenties')
    return uit


# ---------------------------------------------------------------- bereik

# Netto bruikbare accucapaciteit (kWh) per model, per uitvoering van klein naar groot, met het
# eerste bouwjaar waarin die uitvoering te koop was. De uitvoering wordt gekozen op de kWh in de
# titel, maar alleen als die in het bouwjaar van de advertentie al bestond; staat er geen maat in
# de titel, dan de kleinste, want in dit prijssegment is dat bijna altijd de juiste.
ACCU = {
    'ioniq': [(28, 2016), (38, 2020)],
    'niro': [(39, 2019), (64, 2019)],
    'kona': [(39, 2018), (64, 2018)],
    'e-golf': [(21, 2014), (32, 2017)],
    'golf': [(21, 2014), (32, 2017)],
    'e-up': [(16, 2013), (32, 2020)],
    'up': [(16, 2013), (32, 2020)],
    'citigo': [(32, 2020)],
    'mii': [(32, 2020)],
    'soul': [(27, 2014), (30, 2018), (39, 2020), (64, 2020)],
    'ampera-e': [(60, 2017)],
    'leaf': [(22, 2011), (28, 2016), (39, 2018), (59, 2019)],
    'i3': [(19, 2013), (27, 2016), (38, 2019)],
    'zoe': [(22, 2012), (41, 2017), (52, 2020)],
    'spring': [(27, 2021)],
    '500e': [(24, 2013), (37, 2021)],
    'e-208': [(45, 2019)],
    'b 250e': [(28, 2014)],
    'focus': [(23, 2012), (33, 2017)],
    'model s': [(85, 2012)],
    'twingo': [(22, 2020)],
    'mx-30': [(30, 2020)],
}
ACCU_ONBEKEND = 24

# Werkelijk verbruik in de zomer (Wh/km), gemengd stad en buitenweg.
VERBRUIK = {
    'ioniq': 135, 'niro': 165, 'kona': 160, 'e-golf': 155, 'golf': 155, 'e-up': 140, 'up': 140,
    'citigo': 140, 'mii': 140, 'soul': 175, 'ampera-e': 175, 'leaf': 165, 'i3': 145, 'zoe': 165,
    'spring': 145, '500e': 165, 'e-208': 160, 'b 250e': 200, 'focus': 180, 'model s': 200,
    'twingo': 150, 'mx-30': 170,
}
VERBRUIK_ONBEKEND = 170
WINTERFACTOR = 1.35   # kou plus verwarming kosten ruwweg een kwart van het bereik

# Accuslijtage per jaar in procenten, voor als de advertentie geen SoH noemt. De Leaf en de
# 27 kWh-Soul hebben geen accukoeling en lopen sneller terug.
SLIJTAGE = {'leaf': 1.9, 'soul': 1.7, '500e': 1.5}
SLIJTAGE_STANDAARD = 1.2
SOH_MINIMUM = 65

# Elektrisch bereik van een volle accu bij een plug-in hybride (km, zomer, accu met slijtage).
# De i3 REx staat hier ook in: die heeft de gewone i3-accu plus een kleine benzinemotor.
PHEV_BEREIK = {
    'prius': 20, 'outlander': 35, 'volt': 55, 'ampera': 55, 'i3': 90, 'c-max': 30, 'optima': 40,
    'sonata': 40, 'passat': 40, 'a3': 35, '225xe': 30, '330e': 30, '2-serie': 30, '3-serie': 30,
    'x5': 25, 'countryman': 30, 'v60': 30, 'xc90': 35, 'v90': 35, 's90': 35, 'c 350': 25,
    'cayenne': 25, 'panamera': 30, '3008': 40, '508': 40,
}
PHEV_BEREIK_ONBEKEND = 30

NU_JAAR = datetime.now(TZ).year


def accu_kwh(model, titel, jaar=0):
    """Netto accucapaciteit: de uitvoering die het dichtst bij de kWh in de titel ligt, en die in
    het bouwjaar al leverbaar was."""
    varianten = ACCU.get(model) or [(ACCU_ONBEKEND, 0)]
    leverbaar = [kwh for kwh, vanaf in varianten if not jaar or jaar >= vanaf]
    if not leverbaar:
        leverbaar = [varianten[0][0]]       # ouder dan het model zelf: de kleinste uitvoering
    uit_titel = re.search(r'(\d{2}(?:[.,]\d)?)\s*kwh', titel)
    if not uit_titel:
        return leverbaar[0]
    genoemd = float(uit_titel.group(1).replace(',', '.'))
    beste = min((kwh for kwh, _ in varianten), key=lambda k: abs(k - genoemd))
    # Advertenties schrijven ook het vermogen als "83kwh". Ligt het genoemde getal nergens in de
    # buurt van een bestaande uitvoering, dan is het geen accumaat.
    if abs(beste - genoemd) > 0.25 * beste:
        return leverbaar[0]
    # Een uitvoering die er in dat bouwjaar nog niet was ("ZOE uit 2013 met 41 kWh") kan niet
    # kloppen; dan de grootste accu die er toen wel in zat.
    return beste if beste in leverbaar else max(leverbaar)


def accustaat(model, jaar, soh):
    """SoH in procenten, en of dat een schatting is. Uit de advertentie als die het noemt."""
    if soh:
        return soh, False
    per_jaar = SLIJTAGE.get(model, SLIJTAGE_STANDAARD)
    return max(SOH_MINIMUM, round(100 - per_jaar * max(0, NU_JAAR - jaar))), True


def zet_bereik(a, model):
    """Zet de bereikvelden op de auto en geeft een cijfer 1-10 voor de score."""
    if a['soort'] in ('Benzine', 'Hybride'):
        # Een tank is genoeg voor een dag rijden en overal bij te vullen. Geen 10 van 10: tanken is
        # duurder dan thuis laden, en dat verschil zit in de kosten, niet hier.
        a['bereik_zomer'] = 800 if a['soort'] == 'Hybride' else 600
        a['bereik_winter'] = a['bereik_zomer']
        return 8.0
    if a['soort'] == 'Waterstof':
        # Tanken duurt vijf minuten, maar kan maar op een stuk of twintig plaatsen in Nederland.
        # Daarom dezelfde schaal als bij elektrisch en geen bodem zoals bij een plug-in.
        zomer = H2_BEREIK.get(model, H2_BEREIK_ONBEKEND)
        a['bereik_zomer'] = zomer
        a['bereik_winter'] = round(zomer / WINTERFACTOR / 5) * 5
        return max(0.0, min(10.0, (a['bereik_winter'] - 50) / 15))
    if a['soort'] == 'Plug-in hybride':
        zomer = PHEV_BEREIK.get(model, PHEV_BEREIK_ONBEKEND)
        a['bereik_zomer'] = zomer
        a['bereik_winter'] = round(zomer / WINTERFACTOR / 5) * 5
        # Met de benzinemotor erbij kom je overal: bodem van 5, het elektrische deel doet de rest.
        return min(10.0, 5.0 + a['bereik_winter'] / 10)
    kwh = accu_kwh(model, norm(f"{a['merk']} {a['model']} {a['titel']}"), a['jaar'])
    soh, geschat = accustaat(model, a['jaar'], a.get('soh'))
    zomer = kwh * (soh / 100) * 1000 / VERBRUIK.get(model, VERBRUIK_ONBEKEND)
    a['accu_kwh'] = kwh
    a['soh_schatting'] = soh if geschat else None
    a['bereik_zomer'] = round(zomer / 5) * 5
    a['bereik_winter'] = round(zomer / WINTERFACTOR / 5) * 5
    # 50 km winterbereik telt als 0, 200 km als 10.
    return max(0.0, min(10.0, (a['bereik_winter'] - 50) / 15))


def zet_levensduur(a, betrouwbaar):
    """Schat hoeveel jaar en km de auto nog meegaat. Alleen informatie, niet in de score."""
    tot_km = LEVENSDUUR_KM_BASIS + LEVENSDUUR_KM_PER_PUNT * betrouwbaar
    tot_jaar = LEVENSDUUR_JAAR_BASIS + LEVENSDUUR_JAAR_PER_PUNT * betrouwbaar
    leeftijd = datetime.now(ZoneInfo('Europe/Amsterdam')).year - a['jaar']
    rest_jaar = min(tot_jaar - leeftijd, (tot_km - a['km']) / KM_PER_JAAR)
    a['levensduur_km'] = int(round(tot_km, -4))
    a['rest_jaar'] = max(0, int(rest_jaar))


# ---------------------------------------------------------------- filter en score

def beoordeel(a):
    """Geeft de auto terug met score, of None als hij afvalt."""
    tekst = norm(f"{a['merk']} {a['model']} {a['titel']} {a.get('beschrijving', '')}")
    titel = norm(f"{a['merk']} {a['model']} {a['titel']}")
    if not (MIN_PRIJS <= a['prijs'] <= max(MAX_PRIJS, *MAX_PRIJS_MODEL.values())):
        return None   # de grens per model volgt hieronder, als het model bekend is
    if not a['jaar'] or a['jaar'] < MIN_JAAR or a['km'] is None or a['km'] > MAX_KM:
        return None
    if bevat(titel, UITSLUITEN) or bevat(tekst, ELLENDE):
        return None
    if bevat(titel, ['verkocht', 'gereserveerd', 'sold', 'reserved']):
        return None
    if PARTIJ.search(a['titel']):
        return None  # meerdere auto's in een advertentie
    if PRIJS_TRUC.search(tekst):
        return None  # de genoemde prijs is maar een deel van de prijs
    if any(w in norm(a.get('verkoper')) for w in SCHADE_VERKOPERS):
        return None
    if ALLEEN_BEDRIJVEN and a.get('bron') == 'AutoScout24' and not a.get('bedrijf'):
        return None   # particulier (Marktplaats filtert al bij het zoeken op advertiser:Bedrijf)
    if ALLEEN_AUTOMAAT and 'auto' not in norm(a.get('bak')):
        return None   # handgeschakeld of onbekend
    if 'stationwagon' in norm(a.get('carrosserie')) or STATIONWAGEN.search(a['titel']):
        return None   # geen stationwagens
    if 'diesel' in norm(a['brandstof']) or re.search(r'\bd6\b|\bcrdi\b|\btdi\b|\bd-4d\b|\bdci\b|\bdiesel\b', titel):
        return None   # geen diesel, ook geen dieselhybride
    if 'waterstof' in norm(a['brandstof']) or WATERSTOF_WOORDEN.search(titel):
        return None   # geen waterstof

    # Goedkope ZOE's hebben bijna altijd een huuraccu ("ex accu", "(ex)"): alleen met koopaccu.
    if re.search(r'\bzoe\b', titel) and not bevat(tekst, KOOPACCU):
        return None
    model = zoek_model(a['merk'], titel)
    if not model:
        return None
    betrouwbaar, soort, uitleg, gewicht, modelwoord = model
    if ALLEEN_MODELLEN and modelwoord not in ALLEEN_MODELLEN:
        return None
    if a['prijs'] > max_prijs(modelwoord):
        return None
    if onder_segment(modelwoord):
        return None  # kleiner dan de compacte middenklasse (segment C)
    a['lengte'] = LENGTE.get(modelwoord)
    a['segment'] = SEGMENT.get(modelwoord)
    a['modelwoord'] = modelwoord
    elektrisch = 'elektrisch' in norm(a['brandstof']) and '/' not in a['brandstof']
    waterstof = 'waterstof' in norm(a['brandstof']) or bool(WATERSTOF_WOORDEN.search(titel))
    if soort == 'H2' or waterstof:
        return None   # waterstof doet niet meer mee (besluit Durk 22-11-2026)
    elif elektrisch:
        a['soort'] = 'Elektrisch'
    elif soort == 'PHEV' or PHEV_WOORDEN.search(titel):
        a['soort'] = 'Plug-in hybride'
    elif modelwoord in ZONDER_STEKKER:
        brandstof = norm(a['brandstof'])
        if 'hybride' in brandstof or 'elektro' in brandstof:
            a['soort'] = 'Hybride'
        elif 'benzine' in brandstof:
            a['soort'] = 'Benzine'
        else:
            return None  # diesel, lpg of onbekend
        if (a['jaar'] < min_jaar_brandstof(modelwoord) or a['km'] > MAX_KM_BRANDSTOF
                or a['prijs'] < MIN_PRIJS_BRANDSTOF):
            return None
    else:
        return None  # model doet niet mee zonder stekker

    # Totale kosten per maand: wegenbelasting, verzekering en brandstof of stroom.
    a['gewicht'] = gewicht or GEWICHT_ONBEKEND[a['soort']]
    diesel = 'diesel' in norm(a['brandstof']) or bool(re.search(r'\bd6\b', titel))
    a['mrb'] = wegenbelasting(a['gewicht'], a['soort'], diesel)
    a['verzekering'] = verzekering(a['gewicht'], a['prijs'], a['merk'])
    a['brandstofkosten'] = brandstofkosten(a, modelwoord)
    a['totale_kosten'] = a['mrb'] + a['verzekering'] + a['brandstofkosten']

    # Accustaat uit de advertentie: nodig voor het bereik en voor de score.
    gemeld = re.search(r'soh\D{0,3}(\d{2,3})\s*%', tekst)
    if gemeld:
        a['soh'] = int(gemeld.group(1))
    bereik_s = zet_bereik(a, modelwoord)

    # Score 0-100: betrouwbaarheid 35%, bereik 20%, bouwjaar 18%, kilometerstand 17%, lasten 10%.
    jaar_s = max(0.0, min(10.0, (a['jaar'] - 2010) / 1.0))       # 2010 = 0, 2020+ = 10
    km_s = max(0.0, 10.0 - a['km'] / 25000)                      # 0 km = 10, 250.000 km = 0
    kosten_s = max(0.0, min(10.0, (300 - a['totale_kosten']) / 20))   # <= 100/mnd = 10, >= 300/mnd = 0
    a['score'] = (3.5 * betrouwbaar + 2.0 * bereik_s + 1.8 * jaar_s + 1.7 * km_s + 1.0 * kosten_s)
    # Opbouw van de score, voor de uitleg bij de score op de website.
    a['punten'] = {'betrouwbaarheid': round(3.5 * betrouwbaar, 1), 'bereik': round(2.0 * bereik_s, 1),
                   'bouwjaar': round(1.8 * jaar_s, 1), 'km': round(1.7 * km_s, 1),
                   'kosten': round(1.0 * kosten_s, 1)}
    a['betrouwbaarheid'] = betrouwbaar
    a['toelichting'] = uitleg
    zet_levensduur(a, betrouwbaar)

    if norm(a['merk']) in {norm(m) for m in MERK_VOORKEUR}:
        a['score'] += MERK_BONUS
        a['punten']['merk'] = MERK_BONUS

    let_op = []
    if a.get('soh') and a['soh'] < 80:
        a['score'] -= (80 - a['soh']) * 0.5
        a['punten']['accu'] = -round((80 - a['soh']) * 0.5, 1)
        let_op.append(f"Accu versleten (SoH {a['soh']}%)")
    if a['soort'] == 'Elektrisch':
        if a['bereik_winter'] < 80:
            let_op.append(f"Klein winterbereik (± {a['bereik_winter']} km)")
        if not a.get('soh'):
            let_op.append('Vraag accurapport (SoH)')
        if bevat(tekst, KOOPACCU):
            let_op.append('Koopaccu')
    if a['soort'] == 'Waterstof':
        let_op.append(f'Tanken kan op ± {H2_STATIONS} plaatsen in Nederland')
        let_op.append('Waterstof ± € ' + f'{H2_PRIJS:.2f}'.replace('.', ',') + ' per kilo')
    if a['km'] > 180000:
        let_op.append('Hoge kilometerstand')
    a['let_op'] = let_op
    a['score'] = round(a['score'], 1)
    a.pop('beschrijving', None)
    return a


# Schadetaal in de volledige advertentietekst. Geen los "schade": veel dealers hebben een
# disclaimer met dat woord. "Verrijdbaar/movable" is typische taal van schadehandelaren.
DETAIL_SCHADE = [
    'schadeauto', 'schadevoertuig', 'schade aan', 'met schade', 'lichte schade', 'lichte voorschade',
    'voorschade', 'achterschade', 'zijschade', 'flankschade', 'hagelschade', 'waterschade',
    'brandschade', 'stormschade', 'accuschade', 'motorschade', 'aanrijding', 'ongeval', 'verrijdbaar',
    'movable', 'damaged', 'total loss', 'niet rijdend', 'niet rijdbaar', 'opknapper', 'defect',
    'airbag eruit', 'airbags eruit', 'airbag uit', 'gerepareerde schade', 'schadehistorie',
]
# Zinnen over garantie en servicepakketten tellen niet mee bij de schadecontrole: "vrijwel elk
# defect is gedekt" zegt niets over de auto zelf (fout gevonden door Durk 29-11-2026: een Auris
# van Vaartland viel daardoor onterecht af).
GARANTIE_ZIN = re.compile(r'garantie|gedekt|dekking|servicepakket|reparatiekosten|eigen risico|verzeker')


def zonder_garantietekst(tekst):
    zinnen = re.split(r'(?<=[.!?:])\s+|\n+', tekst)
    return ' '.join(z for z in zinnen if not GARANTIE_ZIN.search(z))


DETAIL_AANTAL = 100
PER_SOORT = 25        # hoeveel kandidaten per soort de detailcontrole in gaan en op de site komen
# Hoogstens zoveel van hetzelfde model per soort (besluit Durk 01-11-2026). Zonder deze grens
# vulde een model met veel aanbod de hele categorie: 18 van de 24 benzineplekken was een Kia
# Ceed, waardoor de ASX, Sportage en Tucson er nooit doorheen kwamen.
# Besluit Durk 21-11-2026: nu alleen Ceed en Auris meedoen, de top 10 per model (benzine en
# hybride samen). Was 4 per model per soort; terug: PER_MODEL = 4.
PER_MODEL = 10
# Hetzelfde model onder twee schrijfwijzen telt als een model.
MODEL_ALIAS = {"cee'd": 'ceed'}


def beste_per_soort(autos, per_soort=PER_SOORT, per_model=PER_MODEL):
    """Per soort de beste kandidaten, en hoogstens per_model van hetzelfde model. Zonder de
    grens per soort verdringt een soort met veel jong aanbod (benzine) alle andere; zonder de
    grens per model verdringt een model met veel aanbod (Kia Ceed) alle andere modellen."""
    per_s, per_m, uit = {}, {}, []
    for a in autos:                       # al op score gesorteerd
        model = a.get('modelwoord')
        sleutel = (a['soort'], MODEL_ALIAS.get(model, model) if model else a['id'])
        if ALLEEN_MODELLEN:               # dan telt het model over alle soorten heen
            sleutel = sleutel[1]
        if per_s.get(a['soort'], 0) >= per_soort or per_m.get(sleutel, 0) >= per_model:
            continue
        per_s[a['soort']] = per_s.get(a['soort'], 0) + 1
        per_m[sleutel] = per_m.get(sleutel, 0) + 1
        uit.append(a)
    return uit


def kenteken(html):
    """Kenteken uit de advertentiepagina (Marktplaats en AutoScout24 hebben allebei een veld
    licensePlate; niet elke verkoper vult het in). Voor de ANWB-knop."""
    m = re.search(r'"licensePlate"\s*:\s*"([A-Za-z0-9-]{6,10})"', html)
    if not m or len(m.group(1).replace('-', '')) != 6:
        return ''
    return m.group(1).upper()


def geplaatst(html):
    """Datum waarop de advertentie online kwam (jjjj-mm-dd). Marktplaats: stats.since (op de site
    "Sinds 13 nov."); AutoScout24: createdTimestampWithOffset. Leeg als hij er niet staat."""
    m = re.search(r'"(?:since|createdTimestampWithOffset)"\s*:\s*"(\d{4}-\d\d-\d\d)', html)
    return m.group(1) if m else ''


def detail_tekst(a):
    r = requests.get(a['url'], headers=HEADERS, timeout=30)
    r.raise_for_status()
    a['kenteken'] = kenteken(r.text)
    a['geplaatst'] = geplaatst(r.text)
    soup = BeautifulSoup(r.text, 'html.parser')
    if a['bron'] == 'AutoScout24':
        L = json.loads(soup.find('script', id='__NEXT_DATA__').string)['props']['pageProps']['listingDetails']
        if str(L.get('status', 'Active')).lower() != 'active':
            return 'verkocht'
        schade = (L.get('vehicle') or {}).get('condition', {}).get('damage') or {}
        if schade.get('isCurrentlyDamaged') or schade.get('hadAccident') or schade.get('accidentFree') is False:
            return 'schadeauto'
        return BeautifulSoup(L.get('description') or '', 'html.parser').get_text(' ')
    # Marktplaats: verkoper heeft de auto op gereserveerd/verkocht gezet.
    if re.search(r'"is(?:Reserved|Sold)":\s*true', r.text):
        return 'verkocht'
    blok = soup.find(attrs={'data-collapsable': 'description'})
    return blok.get_text(' ') if blok else ''


def controleer_details(autos):
    """Leest de volledige advertentie van de beste kandidaten en gooit schadeauto's eruit."""
    goed = []
    for a in autos[:DETAIL_AANTAL]:
        try:
            tekst = detail_tekst(a)
            woord = 'verkocht' if tekst == 'verkocht' else bevat(zonder_garantietekst(norm(tekst)), DETAIL_SCHADE)
        except requests.HTTPError as e:
            woord = 'verkocht' if e.response.status_code in (404, 410) else None
        except Exception as e:
            print(f"  detail {a['id']}: {e}")
            woord = None
        if woord:
            print(f"  weg ({woord}): {a['titel'][:60]}")
        else:
            goed.append(a)
        time.sleep(0.7)
    return goed + autos[DETAIL_AANTAL:]


def ontdubbel(autos):
    """Zelfde auto op AutoScout24 en Marktplaats: houd de eerste."""
    gezien, uit = set(), []
    for a in autos:
        sleutel = (norm(a['merk']), a['jaar'], round(a['km'] / 1000), round(a['prijs'] / 100))
        if sleutel in gezien:
            continue
        gezien.add(sleutel)
        uit.append(a)
    return uit


def main():
    nu = datetime.now(TZ)
    ruw = autoscout24() + marktplaats() + autoscout24_benzine() + marktplaats_benzine()
    if not ruw:
        print('Geen enkele advertentie opgehaald, oude data blijft staan.')
        sys.exit(1)

    autos = ontdubbel([a for a in (beoordeel(a) for a in ruw) if a])
    autos.sort(key=lambda a: (-a['score'], a['prijs']))
    passen = len(autos)
    autos = controleer_details(beste_per_soort(autos))

    gezien = json.loads(GEZIEN.read_text('utf-8')) if GEZIEN.exists() else {}
    vandaag = nu.date().isoformat()
    eerste_dag = not gezien or min(gezien.values()) >= vandaag   # dan is alles "nieuw": geen label
    for a in autos:
        gezien.setdefault(a['id'], vandaag)
        a['eerst_gezien'] = gezien[a['id']]
        a['nieuw'] = gezien[a['id']] == vandaag and not eerste_dag
    # Alleen ids bewaren die nog online staan of korter dan 60 dagen geleden gezien zijn.
    actief = {a['id'] for a in autos}
    gezien = {k: v for k, v in gezien.items()
              if k in actief or (nu.date() - datetime.fromisoformat(v).date()).days < 60}

    DATA.parent.mkdir(exist_ok=True)
    DATA.write_text(json.dumps({
        'bijgewerkt': nu.strftime('%Y-%m-%d %H:%M'),
        'versie': VERSIE,
        'anwb_koerslijst': ANWB_KOERSLIJST,
        'km_per_jaar': KM_PER_JAAR,
        'segment_min': SEGMENT_MIN,
        # Harde eisen, zodat de site ze kan tonen zonder dat ze uit elkaar gaan lopen.
        'criteria': {
            'prijs_min': MIN_PRIJS, 'prijs_max': MAX_PRIJS,
            'jaar_min': MIN_JAAR, 'km_max': MAX_KM,
            'jaar_min_brandstof': MIN_JAAR_BRANDSTOF, 'km_max_brandstof': MAX_KM_BRANDSTOF,
            'prijs_min_brandstof': MIN_PRIJS_BRANDSTOF,
            'jaar_min_model': {ALLEEN_MODELLEN.get(m, m): j for m, j in MIN_JAAR_MODEL.items()},
            'prijs_max_model': {ALLEEN_MODELLEN.get(m, m): j for m, j in MAX_PRIJS_MODEL.items()},
            'segment_min': SEGMENT_MIN, 'segment_naam': SEGMENT_NAAM[SEGMENT_MIN],
            'segment_uitzondering': sorted(SEGMENT_UITZONDERING.values()),
            'per_soort': PER_SOORT, 'per_model': PER_MODEL,
            'h2_prijs': H2_PRIJS, 'h2_stations': H2_STATIONS,
        },
        # Leeg = de site deelt in naar soort; gevuld = een blok per model.
        'modelgroepen': [{'woord': w, 'naam': n} for w, n in ALLEEN_MODELLEN.items()
                         if MODEL_ALIAS.get(w, w) == w],
        'aantal_bekeken': len(ruw),
        'aantal': passen,
        'autos': autos,
    }, ensure_ascii=False, indent=1), 'utf-8')
    GEZIEN.write_text(json.dumps(gezien, indent=0, sort_keys=True), 'utf-8')

    per = {}
    for a in autos:
        per[a['soort']] = per.get(a['soort'], 0) + 1
    print(f'{len(ruw)} bekeken, {passen} passen, {len(autos)} op de site: {per}. Top 5:')
    for a in autos[:5]:
        print(f"  {a['score']:5}  {a['titel'][:55]:55} {a['jaar']} {a['km']:>7} km  EUR {a['prijs']}  {a['bron']}")


if __name__ == '__main__':
    main()
