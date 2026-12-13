"""Prüft die von Master_Auswertung_GitHub.py erzeugte index.html.

Warum es diese Tests gibt: Die Seite entsteht aus einem rund 900 Zeilen langen
f-String-Template. Ein Tippfehler bricht dort nichts hörbar – die Seite wird
trotzdem erzeugt, nur eben falsch. Genau so sind in der Vergangenheit entstanden:
ein Spielername der als HTML interpretiert wurde, i18n-Markup das ein Attribut
zerlegt hat, und eine sticky Navigation die nie geklebt hat.

Bewusst NICHT geprüft werden exakte Pixel- und Prozentwerte oder einzelne
CSS-Klassennamen. Solche Tests schlagen bei jeder harmlosen Umgestaltung an,
und ein Test der ohne Grund meckert wird bald ignoriert. Geprüft wird, was teuer
ist wenn es unbemerkt kaputtgeht: Sicherheit, Datenschutz, Bewertungslogik.

Aufruf:  python -m pytest tests/ -q
"""
import base64
import config as _cfg
import html as html_lib
import datetime
import hashlib
import ast
import importlib.util
import inspect
import json
import os
import re
import shutil
import sys
import textwrap

import pytest

from zoneinfo import ZoneInfo

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Zustandsdateien, die generate_html_report nebenbei ins Repo schreibt.
# Wer hier eine vergisst, hinterlaesst Testdaten in einer Datei, die der Cron
# committet. Frueher stand nur player_stats.json in der Sicherung, und die
# stellte auch nur wieder her, was vorher schon existierte - als
# clan_kennzahlen.json dazukam, blieb sie nach jedem Testlauf mit
# synthetischen Zahlen liegen.
NEBENWIRKUNGEN = ("player_stats.json", "clan_kennzahlen.json", "kriegstage.json")


@pytest.fixture(autouse=True)
def karenz_unberuehrt():
    """Stellt config.STRIKES_AUSGESETZT_BIS nach jedem Test wieder her.

    Die Karenzzeit-Tests setzen den Stichtag. Solange karenzzeit_aktiv() im
    Batch-Modul lag, traf das ein frisch geladenes Modul und blieb lokal; seit
    die Funktion in app/verwarnung.py liegt und config zur Laufzeit liest, ist
    der Patch global. Ein Test mit "2099-12-31" haette sonst die Karenzzeit
    fuer alle folgenden Tests aktiv gelassen – und damit jede Pruefung auf
    Verwarnungen und Degradierungen stillschweigend entschaerft.
    """
    vorher = _cfg.STRIKES_AUSGESETZT_BIS
    try:
        yield
    finally:
        _cfg.STRIKES_AUSGESETZT_BIS = vorher


def zustand_sichern() -> dict:
    """Legt Kopien der Zustandsdateien an und merkt sich, welche es schon gab."""
    vorher = {}
    for datei in NEBENWIRKUNGEN:
        pfad = os.path.join(REPO, datei)
        if os.path.exists(pfad):
            shutil.copy2(pfad, pfad + ".pytest-backup")
            vorher[pfad] = True
        else:
            vorher[pfad] = False
    return vorher


def zustand_zurueck(vorher: dict) -> None:
    """Stellt den Ausgangszustand her – auch für Dateien, die es nicht gab.

    Die alte Sicherung stellte nur wieder her, was vorher schon existierte.
    Als clan_kennzahlen.json dazukam, legte sie der erste Testlauf mit
    synthetischen Zahlen an und sie blieb liegen.
    """
    for pfad, gab_es in vorher.items():
        if gab_es:
            shutil.copy2(pfad + ".pytest-backup", pfad)
            os.remove(pfad + ".pytest-backup")
        elif os.path.exists(pfad):
            os.remove(pfad)
sys.path.insert(0, REPO)

TESTPASSWORT = "Test-Passwort-fuer-die-Testsuite"

RIDS = ["zzzcurrent", "20260817", "20260810", "20260803", "20260727", "20260720", "20260713"]
ABGESCHLOSSEN = [r for r in RIDS if r != "zzzcurrent"]


def _krieg(fame, decks, im_clan=1):
    return {"fame": fame, "decks": decks, "im_clan": im_clan}


def _zeile(tag, name, rolle, kriege, spenden=100, empfangen=0):
    """Baut eine CSV-Zeile wie sie fetch_and_build_player_csv erzeugen würde."""
    zeile = {
        "player_tag": tag, "player_name": name, "player_is_current_member": True,
        "player_role": rolle, "player_donations": spenden,
        "player_donations_received": empfangen, "player_trophies": 9000,
    }
    gespielt = decks_gesamt = im_clan_anzahl = 0
    for rid in RIDS:
        k = kriege.get(rid) or _krieg(0, 0, im_clan=0)
        zeile[f"s_{rid}_fame"] = k["fame"]
        zeile[f"s_{rid}_decks_used"] = k["decks"]
        zeile[f"s_{rid}_boat_attacks"] = 0
        zeile[f"s_{rid}_in_clan"] = k["im_clan"]
        if rid != "zzzcurrent" and k["im_clan"]:
            im_clan_anzahl += 1
            decks_gesamt += k["decks"]
            if k["decks"] > 0:
                gespielt += 1
    zeile["player_contribution_count"] = gespielt
    zeile["player_participating_count"] = im_clan_anzahl
    zeile["player_total_decks_used"] = decks_gesamt
    zeile["player_total_boat_attacks"] = 0
    return zeile


@pytest.fixture(scope="module")
def seite():
    """Erzeugt einmalig eine Testseite und gibt ihr HTML zurück.

    generate_html_report schreibt player_stats.json als Nebeneffekt ins Repo.
    Die echte Datei wird deshalb gesichert und danach zurückgespielt – sonst
    landen die Testspieler in einer Zustandsdatei, die der Cron committet.
    """
    import pandas as pd

    os.environ.setdefault("SUPERCELL_API_TOKEN", "dummy")
    os.environ["ADMIN_PASSPHRASE"] = TESTPASSWORT


    alter_pfad = os.getcwd()
    os.chdir(REPO)
    _gesichert = zustand_sichern()
    try:
        spec = importlib.util.spec_from_file_location(
            "master_fuer_test", os.path.join(REPO, "Master_Auswertung_GitHub.py"))
        mg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mg)

        voll = {r: _krieg(2800, 16) for r in RIDS}
        zeilen = [
            # Vorbildlich, alle Decks in allen Kriegen
            _zeile("#AAA", "Vorbild", "elder", voll),
            # Sonderzeichen + Einschleusungsversuch im Namen
            _zeile("#BBB", '>MRK< <img src=x onerror=alert(1)>', "member", voll),
            # Seit 6 Kriegen im Clan, nur einmal gespielt -> kein Welpenschutz
            _zeile("#CCC", "Dauerinaktiv", "member",
                   {"20260817": _krieg(200, 1), "20260810": _krieg(0, 0),
                    "20260803": _krieg(0, 0), "20260727": _krieg(0, 0),
                    "20260720": _krieg(0, 0), "20260713": _krieg(0, 0)},
                   spenden=0, empfangen=500),
            # Erst seit einem Krieg dabei -> Welpenschutz
            _zeile("#DDD", "Neuling", "member", {"20260817": _krieg(2400, 16)}),
            # Zwei Kriege komplett ausgelassen, obwohl im Clan
            _zeile("#EEE", "Luecke", "member",
                   {"20260817": _krieg(2800, 16), "20260810": _krieg(0, 0),
                    "20260803": _krieg(2800, 16), "20260727": _krieg(0, 0),
                    "20260720": _krieg(2800, 16), "20260713": _krieg(2800, 16)}),
        ]

        karten = [{"name": n, "icon": "data:image/gif;base64,R0lGODlhAQABAAAAACw="}
                  for n in ("Hog Rider", "Musketeer", "Cannon", "Ice Spirit",
                            "Skeletons", "Fireball", "Ice Golem", "The Log")]
        karten[0]["name"] = 'Hog "Rider" <b>'   # Kartenname mit Markup

        html, *_ = mg.generate_html_report(
            df_active=pd.DataFrame(zeilen),
            df_history=pd.DataFrame(columns=["player_name", "score", "date", "trophies"]),
            fame_spalte="s_zzzcurrent_fame",
            heute_datum="23.08.2026, 12:00 Uhr",
            header_img_src="data:image/gif;base64,R0lGODlhAQABAAAAACw=",
            radar_clans=[],
            records={"donations": {"name": "<b>Boss</b>", "val": 2174},
                     "delta": {"name": "maghrebi", "val": 80.0},
                     "trophies": {"name": "lukasl 5", "val": 14000}},
            strikes_data={"players": {"Dauerinaktiv": 0}, "last_strike_week": 0,
                          "demoted_this_week": [], "kicked_this_week": []},
            race_state_de="Clankrieg",
            raw_mahnwache=[{"name": '>MRK< <img src=x onerror=alert(1)>', "offen": 4}],
            top_decks_data={"decks": {"d1": {"wins": 12, "losses": 4, "cards": karten,
                                             "players": ["Vorbild"]}}},
            # Gegner-Decks gehoeren mit in die Fixture: Sie bauen ihre Kartenbilder
            # in einem eigenen Codepfad. Ohne sie lief der Test gegen verzerrte
            # Bilder ins Leere – dort stand der kaputte Inline-Stil noch, waehrend
            # der Clan-Deck-Pfad laengst korrigiert war.
            opponent_decks={"g1": {"cards": karten, "seen": 10, "losses": 9}},
            # Der Kriegsverlauf gehoert in die Fixture. Ohne ihn las
            # generate_html_report die echte warlog_cache.json - und als die von
            # Oktober bis Dezember 2026 fuer alle 50 Spieler leer war, fiel es
            # keinem Test auf.
            warlog_data={"#AAA": [
                {"created_date": "20261207", "fame": 2800, "decks_used": 16,
                 "boat_attacks": 3, "our_rank": 1},
                {"created_date": "20261130", "fame": 2100, "decks_used": 12,
                 "boat_attacks": 0, "our_rank": 4},
            ]},
            echte_neulinge=["Neuling"], rueckkehrer=[], warn_rueckkehrer=[],
            kicked_players={}, is_weekly_run=True,
            player_profiles={"#AAA": {"exp_level": 60, "best_trophies": 9000,
                                      "win_rate": 55,
                                      "favourite_card": 'Rascals <script>alert(1)</script>'}},
        )
        return html
    finally:
        os.chdir(alter_pfad)
        zustand_zurueck(_gesichert)


@pytest.fixture(scope="module")
def zeilen(seite):
    return re.findall(r"<tr class='player-row'.*?</tr>", seite, re.S)


def _zeile_von(zeilen, name):
    for z in zeilen:
        if f'data-name="{name}"' in z:
            return z
    return ""


# ── Sicherheit: Spielernamen dürfen kein HTML werden ────────────────────────
# Clash-Royale-Namen dürfen < > & enthalten (im Clan gibt es ">MRK<").

def test_spielername_wird_escaped(seite):
    assert "onerror=alert(1)>" not in seite
    assert "&lt;img src=x onerror=alert(1)&gt;" in seite


def test_kartenname_wird_escaped(seite):
    assert "<script>alert(1)</script>" not in seite


def test_rekordname_wird_escaped(seite):
    assert "&lt;b&gt;Boss&lt;/b&gt;" in seite


def test_kein_i18n_markup_in_attributwerten(seite):
    """t() liefert <span>-Markup – in einem Attribut zerlegt das den Tag."""
    treffer = re.findall(r'\s[a-zA-Z-]+="[^"]*<span[^"]*"', seite)
    assert not treffer, f"Markup im Attribut: {treffer[:2]}"


# ── Datenschutz: keine Drittanbieter, kein Klartext im Leitungs-Bereich ─────

def test_keine_externen_ressourcen(seite):
    """Regel 10: Die oeffentliche Seite laedt von keinem fremden Host.

    Frueher stand hier eine Negativliste (Google Fonts, hdqwalls). Die schuetzt
    nur gegen das, was schon einmal passiert ist - ein neuer fetch() oder ein
    neues <link> an irgendeinen anderen Host waere glatt durchgelaufen.
    Geprueft werden deshalb alle Positionen, die tatsaechlich etwas LADEN.
    Prosa zaehlt nicht: Datenschutz und Impressum nennen royaleapi.com und
    supercell.com als Text, das verraet keine Besucher-IP.
    """
    ERLAUBT = {
        # Kartenbilder im Decks-Reiter, in der Datenschutzerklaerung benannt.
        "api-assets.clashroyale.com",
    }
    ladepositionen = (
        r'\bsrc\s*=\s*[\'"](https?://[^\'"]+)',
        r'<link[^>]+href\s*=\s*[\'"](https?://[^\'"]+)',
        r'url\(\s*[\'"]?(https?://[^)\'"]+)',
        r'@import[^;]*[\'"](https?://[^\'"]+)',
        r'fetch\(\s*[\'"](https?://[^\'"]+)',
        r'new\s+(?:XMLHttpRequest|EventSource|WebSocket)\b[^;]{0,120}?[\'"](https?://[^\'"]+)',
    )
    fremd = set()
    for muster in ladepositionen:
        for url in re.findall(muster, seite, re.I):
            host = url.split("/")[2].lower()
            if host not in ERLAUBT:
                fremd.add(host)
    assert not fremd, f"Seite laedt von fremden Hosts: {sorted(fremd)}"


def test_schrift_wird_selbst_ausgeliefert(seite):
    assert "@font-face" in seite and "fonts/nunito-latin.woff2" in seite
    for datei in ("nunito-latin.woff2", "nunito-latin-ext.woff2"):
        assert os.path.exists(os.path.join(REPO, "fonts", datei)), f"fonts/{datei} fehlt"


def test_leitungsbereich_ist_verschluesselt(seite):
    treffer = re.search(r"var ADMIN_BLOB = (\{.*?\});", seite, re.S)
    assert treffer, "kein verschlüsselter Block eingebettet"
    blob = json.loads(treffer.group(1).replace("<\\/", "</"))
    assert blob["iter"] >= 200_000
    assert len(base64.b64decode(blob["salt"])) == 16
    assert len(base64.b64decode(blob["iv"])) == 12


def test_leitungsbereich_laesst_sich_entschluesseln(seite):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    blob = json.loads(re.search(r"var ADMIN_BLOB = (\{.*?\});", seite, re.S)
                      .group(1).replace("<\\/", "</"))
    key = hashlib.pbkdf2_hmac("sha256", TESTPASSWORT.encode(),
                              base64.b64decode(blob["salt"]), blob["iter"], dklen=32)
    klar = AESGCM(key).decrypt(base64.b64decode(blob["iv"]),
                               base64.b64decode(blob["data"]), None).decode("utf-8")
    assert "chatbox_0" in klar and "Spenden auffällig" in klar


def test_kein_leitungsinhalt_im_klartext(seite):
    """Der sichtbare Text des Geheimteils darf nirgends offen in der Seite stehen."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    blob = json.loads(re.search(r"var ADMIN_BLOB = (\{.*?\});", seite, re.S)
                      .group(1).replace("<\\/", "</"))
    key = hashlib.pbkdf2_hmac("sha256", TESTPASSWORT.encode(),
                              base64.b64decode(blob["salt"]), blob["iter"], dklen=32)
    klar = AESGCM(key).decrypt(base64.b64decode(blob["iv"]),
                               base64.b64decode(blob["data"]), None).decode("utf-8")

    def nur_text(s):
        s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
        return re.sub(r"<[^>]+>", "\n", s)

    # Der Wiki-Text und der Knopf-Titel nennen diese Begriffe bewusst – ohne Namen.
    harmlos = {"Spenden auffällig", "Notable Donations", "Chat-Hilfe", "Chat Helper",
               "Kopieren", "Copy", "Bereich der Clanleitung"}
    geheim = {z.strip() for z in nur_text(klar).splitlines()
              if len(z.strip()) >= 18 and z.strip() not in harmlos}
    oeffentlich = nur_text(seite)
    lecks = sorted(z for z in geheim if z in oeffentlich)
    assert not lecks, f"Leitungsinhalt steht im Klartext: {lecks[:3]}"


def test_ohne_passwort_kein_leitungsbereich():
    """Fehlt ADMIN_PASSPHRASE, darf der Bereich fehlen – nie unverschlüsselt drin sein."""
    import pandas as pd
    alter_pfad, altes_pw = os.getcwd(), os.environ.pop("ADMIN_PASSPHRASE", None)
    os.chdir(REPO)
    _gesichert = zustand_sichern()
    try:
        spec = importlib.util.spec_from_file_location(
            "master_ohne_pw", os.path.join(REPO, "Master_Auswertung_GitHub.py"))
        mg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mg)
        html, *_ = mg.generate_html_report(
            df_active=pd.DataFrame([_zeile("#AAA", "Vorbild", "elder",
                                           {r: _krieg(2800, 16) for r in RIDS})]),
            df_history=pd.DataFrame(columns=["player_name", "score", "date", "trophies"]),
            fame_spalte="s_zzzcurrent_fame", heute_datum="23.08.2026, 12:00 Uhr",
            header_img_src="", radar_clans=[],
            records={"donations": {"name": "-", "val": 0}, "delta": {"name": "-", "val": 0},
                     "trophies": {"name": "-", "val": 0}},
            strikes_data={"players": {}, "last_strike_week": 0,
                          "demoted_this_week": [], "kicked_this_week": []},
            race_state_de="Trainingstag", raw_mahnwache=[], top_decks_data={},
            echte_neulinge=[], rueckkehrer=[], warn_rueckkehrer=[],
            kicked_players={}, is_weekly_run=False)
        assert "var ADMIN_BLOB = null;" in html
        assert "chatbox_0" not in html and "<textarea" not in html
    finally:
        os.chdir(alter_pfad)
        zustand_zurueck(_gesichert)
        if altes_pw is not None:
            os.environ["ADMIN_PASSPHRASE"] = altes_pw


def test_keine_oeffentliche_spenden_markierung(seite, zeilen):
    """📦/💤 stellen einzelne Mitglieder öffentlich bloß – gehören in den Admin-Teil."""
    assert not any("📦" in z or "💤" in z for z in zeilen)


# ── Bewertungslogik: betrifft echte Menschen ────────────────────────────────

def test_welpenschutz_gilt_fuer_echte_neulinge(zeilen):
    assert "🌱" in _zeile_von(zeilen, "Neuling")


def test_kein_welpenschutz_bei_dauerhafter_inaktivitaet(zeilen):
    """6 Kriege im Clan, einmal gespielt: früher dauerhaft geschützt – das war die Lücke."""
    assert "🌱" not in _zeile_von(zeilen, "Dauerinaktiv")


def test_verwarnung_erscheint_nicht_oeffentlich(zeilen):
    assert "❌" not in _zeile_von(zeilen, "Dauerinaktiv")


def test_ausgelassene_kriege_sind_im_trend_sichtbar(zeilen):
    """Wer im Clan war und nicht gespielt hat, bekommt einen roten Punkt."""
    trend = re.search(r"<td class='trend-cell'>([^<]*)</td>",
                      _zeile_von(zeilen, "Luecke")).group(1)
    assert trend.count("🔴") == 2, trend


def test_laufender_krieg_faelscht_den_trend_nicht(zeilen):
    """Nur abgeschlossene Kriege zählen – sonst stünde tagsüber überall Rot."""
    trend = re.search(r"<td class='trend-cell'>([^<]*)</td>",
                      _zeile_von(zeilen, "Vorbild")).group(1)
    assert trend == "🟢" * 6, trend


def test_deck_nutzung_ist_in_sich_stimmig(zeilen):
    """"Gespielt" darf nie über dem Maximum liegen, und das Maximum ist Kriege × 16.

    Klingt selbstverständlich, ist es aber nicht: Beide Zahlen stammen aus getrennten
    CSV-Spalten (player_total_decks_used und player_contribution_count). Laufen die
    auseinander, steht auf der Seite etwas Unmögliches wie "160/96" – und niemand
    kann der Auswertung dann noch trauen.
    """
    for z in zeilen:
        decks = re.search(
            r">(\d+)/(\d+)</span><br><span[^>]*><span class='i18n-de'>Decks gespielt", z)
        dabei = re.search(
            r">(\d+)/(\d+)</span><br><span[^>]*><span class=\"i18n-de\">Kriege aktiv", z)
        if not decks:
            continue
        gespielt, maximum = int(decks.group(1)), int(decks.group(2))
        name = re.search(r'data-name="([^"]*)"', z).group(1)
        assert gespielt <= maximum, f"{name}: {gespielt}/{maximum} – mehr gespielt als möglich"
        if dabei:
            kriege = int(dabei.group(1))
            assert maximum == kriege * 16, \
                f"{name}: Maximum {maximum} passt nicht zu {kriege} Kriegen × 16"


# ── Deck-Vollständigkeit: wer immer dabei ist, aber nie fertig spielt ───────

def _mg():
    spec = importlib.util.spec_from_file_location(
        "master_quote", os.path.join(REPO, "Master_Auswertung_GitHub.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _k(decks, im_clan=True):
    return {"decks": decks, "im_clan": im_clan}


def test_deck_quote_regel_braucht_alle_drei_bedingungen():
    """Die Regel ist seit 08/2026 aktiv – sie darf aber nie an einer Bedingung allein hängen.

    Quote, Mindestanzahl Kriege und Mindest-Fehlmenge müssen zusammenkommen, sonst
    trifft es Neuzugänge und Leute mit ein paar fehlenden Decks.
    """
    import config
    assert 0 < config.DECK_QUOTE_MIN < 1
    assert config.DECK_QUOTE_MIN_KRIEGE >= 3, "zu wenige Kriege = Zufallstreffer"
    assert config.DECK_QUOTE_MIN_FEHLEND >= 10, "zu kleine Fehlmenge = Bagatellen"
    m = _mg()
    m.DECK_QUOTE_REGEL_AKTIV = True
    # Quote weit unter der Grenze, aber nur zwei Kriege -> darf NICHT greifen
    assert m.bewerte_deck_quote([_k(0, False)] * 8 + [_k(4), _k(4)])["auffaellig"] is False


def test_deck_quote_erkennt_dauerhaft_unvollstaendige():
    m = _mg()
    m.DECK_QUOTE_REGEL_AKTIV = True
    q = m.bewerte_deck_quote([_k(12)] * 10)      # immer dabei, nie fertig
    assert q["kriege"] == 10 and q["fehlend"] == 40
    assert q["auffaellig"] is True


def test_beitrittskrieg_zaehlt_nicht_fuer_die_quote():
    """Wer mitten in der Kriegswoche beitritt, konnte keine 16 Decks spielen."""
    m = _mg()
    m.DECK_QUOTE_REGEL_AKTIV = True
    # 6 Kriege nicht im Clan, dann Beitritt mit nur 8 möglichen Decks, dann voll
    q = m.bewerte_deck_quote([_k(0, False)] * 6 + [_k(8)] + [_k(16)] * 3)
    assert q["kriege"] == 3, "Beitrittskrieg darf nicht mitzählen"
    assert q["quote"] == 1.0 and q["auffaellig"] is False


def test_rueckkehrer_wird_nicht_fuer_die_pause_bestraft():
    m = _mg()
    m.DECK_QUOTE_REGEL_AKTIV = True
    q = m.bewerte_deck_quote([_k(16)] * 3 + [_k(0, False)] * 3 + [_k(7)] + [_k(16)] * 3)
    assert q["quote"] == 1.0 and q["auffaellig"] is False


def test_wenige_kriege_schuetzen_vor_der_regel():
    """Eine Quote aus zwei Kriegen ist Zufall, keine Aussage."""
    m = _mg()
    m.DECK_QUOTE_REGEL_AKTIV = True
    q = m.bewerte_deck_quote([_k(0, False)] * 7 + [_k(10), _k(9), _k(10)])
    assert q["kriege"] < 4 and q["auffaellig"] is False


def test_kleine_fehlmenge_loest_nicht_aus():
    m = _mg()
    m.DECK_QUOTE_REGEL_AKTIV = True
    q = m.bewerte_deck_quote([_k(14), _k(15), _k(15), _k(14), _k(15)])
    assert q["fehlend"] < 15 and q["auffaellig"] is False


def test_langzeitmitglied_verliert_keinen_krieg(zeilen):
    """Der älteste Krieg im Fenster zählt, wenn der Spieler dort schon im Clan war."""
    m = _mg()
    m.DECK_QUOTE_REGEL_AKTIV = True
    q = m.bewerte_deck_quote([_k(16)] * 10)
    assert q["kriege"] == 10, "sonst verlieren Veteranen grundlos einen Krieg"


def test_verwarnungen_haengen_am_spieler_tag():
    """Namen sind änderbar – über den Namen wäre eine Verwarnung umgehbar."""
    spec = importlib.util.spec_from_file_location(
        "master_migration", os.path.join(REPO, "Master_Auswertung_GitHub.py"))
    mg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mg)
    umgeschluesselt = mg.migrate_strikes_to_tags(
        {"elazeto": 1, "Ehemaliger": 2, "#AAA": 3}, {"elazeto": "#ELA1"})
    assert umgeschluesselt == {"#AAA": 3, "#ELA1": 1, "Ehemaliger": 2}
    # Tag-Eintrag gewinnt, damit in der Übergangsphase nichts doppelt zählt
    assert mg.migrate_strikes_to_tags({"#ELA1": 5, "elazeto": 1},
                                      {"elazeto": "#ELA1"}) == {"#ELA1": 5}


# ── Spieler-Suche ───────────────────────────────────────────────────────────

def test_jede_zeile_traegt_ihren_namen(zeilen):
    """Die Suche liest data-name; über den Zelltext würde sie Tooltips mitfinden."""
    assert zeilen and all("data-name=" in z for z in zeilen)


def test_suchfeld_steht_vor_den_tabellen(seite):
    pos_feld = seite.find('id="spieler-suche-feld"')
    pos_tabelle = seite.find("<div class='tier-section' data-tier=")
    assert pos_feld > 0 and pos_tabelle > pos_feld


def test_alle_leistungsstufen_sind_waehlbar(seite):
    """Auch unbesetzte Stufen bleiben sichtbar – sonst wirken sie abgeschafft."""
    for stufe in ("alle", "sehr-stark", "solide-basis", "mehr-drin", "ausbaufaehig"):
        assert f'data-tier="{stufe}"' in seite
    assert not re.search(r"\.stufe-btn\.leer \{\{?[^}]*display:\s*none", seite)


def test_stufe_mehr_drin_existiert_weiterhin(seite):
    assert "Mehr drin" in seite and "Underperforming" in seite


def test_name_und_stufe_schliessen_sich_aus(seite):
    """Beides gleichzeitig ergäbe 0 Treffer ohne erkennbaren Grund."""
    rumpf = seite[seite.find("function stufeSetzen"):seite.find("function stufeZuruecksetzen")]
    assert 'feld.value = ""' in rumpf
    assert "function stufeZuruecksetzen" in seite


# ── Layout-Fallen, die schon einmal zugeschlagen haben ──────────────────────

def test_body_ist_kein_scroll_container(seite):
    """overflow-x auf <body> macht jedes position:sticky darin wirkungslos."""
    assert not re.search(r"\bbody \{[^}]*overflow-x", seite)
    assert re.search(r"\bhtml \{[^}]*overflow-x:\s*hidden", seite)


def test_tabwechsel_springt_ohne_animation(seite):
    """Tabwechsel muss hart nach oben springen, nicht smooth.

    Gemessen: behavior:'smooth' wird je nach Browser und Systemeinstellung
    ignoriert – window.scrollTo tut dann gar nichts. Die Seite bleibt stehen wo
    sie war, und die Ueberschrift des neuen Tabs liegt hinter der sticky
    Tab-Leiste. Genau so ist die Top-Decks-Ansicht aufgefallen.

    Der scrollIntoView im Akkordeon ist bewusst nicht mitgemeint: Dort hat der
    Nutzer das Element gerade selbst angeklickt, es ist also ohnehin sichtbar.
    """
    for name in ("openTab", "openTabByName"):
        treffer = re.search(rf"function {name}\(.*?\n            \}}", seite, re.S)
        assert treffer, f"{name} nicht gefunden"
        code = re.sub(r"//[^\n]*", "", treffer.group(0))   # Kommentare raus, sonst
        assert "behavior" not in code, f"{name} scrollt noch animiert"
        assert re.search(r"window\.scrollTo\(0,\s*0\)", code), \
            f"{name} springt nicht an den Seitenanfang"


# ── Top-Decks: Siegquote ohne Stichprobe ist keine Aussage ─────────────────
#
# Stand 22.09.2026 standen 93 von 100 gespeicherten Decks auf 100 %, 38 davon
# aus einem einzigen Spiel. Ursache war das Kuerzen der Datei nach Siegquote:
# Decks mit Niederlagen flogen zuerst raus, uebrig blieb eine Gewinnerauswahl.

def _deck_karten(variante=1):
    """Acht Karten mit eindeutigen Namen – build_deck_sections dedupliziert danach."""
    return [{"name": f"Karte {variante}-{i}", "icon": "data:image/gif;base64,R0lGODlhAQABAAAAACw="}
            for i in range(8)]


def test_guete_bevorzugt_die_belastbare_bilanz():
    """6:0 darf nicht vor 14:1 stehen – der Kern des Problems."""
    m = _mg()
    assert m.get_deck_guete(14, 15) > m.get_deck_guete(6, 6)
    assert m.get_deck_guete(15, 15) > m.get_deck_guete(14, 15)
    assert m.get_deck_guete(5, 5) > m.get_deck_guete(1, 1)
    assert m.get_deck_guete(0, 0) == 0.0


def test_decks_werden_nach_spielanzahl_gekuerzt_nicht_nach_quote():
    """Sonst bleibt eine Gewinnerauswahl uebrig und die Quote sagt nichts mehr."""
    with open(os.path.join(REPO, "Master_Auswertung_GitHub.py"), encoding="utf-8") as f:
        code = f.read()
    block = code[code.index("--- DECK CLEANUP"):]
    block = block[:block.index("top_decks_data[")]
    schluessel = re.search(r"key=lambda k: \((.*?)\)\n", block, re.S).group(1)
    assert schluessel.strip().startswith('decks[k]["wins"] + decks[k]["losses"]'), (
        f"gekuerzt wird nach '{schluessel.strip()}' – die Spielanzahl muss zuerst kommen"
    )


def test_meta_decks_sortieren_nach_guete():
    """Ein Zufallstreffer darf nicht oben auf der Seite landen."""
    m = _mg()
    daten = {"decks": {
        "zufall":   {"cards": _deck_karten(1), "wins": 6,  "losses": 0, "players": ["A"], "tags": ["#A"]},
        "bewaehrt": {"cards": _deck_karten(2), "wins": 14, "losses": 1, "players": ["B"], "tags": ["#B"]},
    }}
    meta = [s for s in m.build_deck_sections(daten) if "Meta" in s["title"]][0]["decks"]
    assert meta, "keine Meta-Decks gebildet"
    assert meta[0]["wins"] == 14, "der 6:0-Zufallstreffer steht vorn"


def test_winrate_nennt_die_stichprobe(seite):
    """100 % ohne Spielanzahl ist die eigentliche Irrefuehrung."""
    # Das Badge enthaelt i18n-Spans – ohne sie zu entfernen stuende im Text
    # "aus from 16 Spielen games". Also erst die englische Fassung raus, dann
    # alle Tags, dann auf dem reinen deutschen Text pruefen.
    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    nur_text = re.sub(r"<[^>]+>", " ", nur_de)
    assert re.search(r"\d+%\s+aus\s+\d+\s+Spielen", nur_text), \
        "kein Winrate-Badge nennt die Spielanzahl"
    assert not re.search(r"\d+%\s+Win\b", nur_text), \
        "altes Badge '100% Win' ohne Stichprobe ist noch da"


# ── Filter "Offene Decks" (oeffentlich, Entscheidung vom 22.09.2026) ───────

def test_offene_decks_ist_waehlbar(seite):
    assert 'data-tier="offene-decks"' in seite, "Filterknopf fehlt"
    assert "Offene Decks" in seite and "Unplayed decks" in seite, "nicht zweisprachig"


def test_jede_zeile_sagt_ob_decks_offen_sind(seite, zeilen):
    """Ohne data-offen an JEDER Zeile filtert der Knopf ins Leere."""
    alle = re.findall(r"<tr class='player-row'[^>]*>", seite)
    assert alle, "keine Spielerzeilen"
    ohne = [z for z in alle if "data-offen=" not in z]
    assert not ohne, f"{len(ohne)} Zeilen ohne data-offen"
    assert any('data-offen="1"' in z for z in alle), "niemand als auffaellig markiert"
    assert any('data-offen="0"' in z for z in alle), "alle markiert – das waere unplausibel"


def test_urlauber_gilt_nicht_als_auffaellig():
    """Angemeldeter Urlaub nimmt aus beiden Clan-Werten heraus – dann auch hier."""
    m = _mg()
    kriege = [_k(2) for _ in range(6)]             # dauerhaft unvollstaendig
    ohne_urlaub = m.bewerte_deck_quote(kriege)
    assert ohne_urlaub["auffaellig"], "Testfall trifft die Regel gar nicht"
    # Die Ausnahme greift im Seitenbau, nicht in bewerte_deck_quote selbst:
    quelle = open(os.path.join(REPO, "Master_Auswertung_GitHub.py"), encoding="utf-8").read()
    assert re.search(r"if is_urlaub:\s*\n\s*deck_quote = dict\(deck_quote, auffaellig=False\)", quelle), \
        "Urlauber werden nicht von der Auffaelligkeit ausgenommen"


def test_offene_decks_filtert_ueber_die_stufen_hinweg(seite):
    """Die Auffaelligkeit ist eine Zeilen-Eigenschaft, kein eigener Tier-Block.

    Ein eigener Abschnitt wuerde die Score-Reihenfolge zerreissen – auch ein
    Spieler aus "Sehr stark" kann Decks liegen lassen.
    """
    assert 'data-tier="offene-decks"' not in re.sub(
        r"<button[^>]*>", "", seite), "es gibt einen Tier-Block statt eines Zeilenfilters"
    assert re.search(r'aktuelleStufe === "offene-decks"', seite), \
        "die Filterlogik kennt den Knopf nicht"
    assert re.search(r'player-row\[data-offen="1"\]', seite), \
        "der Zaehler am Knopf fehlt"


def test_spaltenbreiten_ergeben_hundert_prozent(seite):
    breiten = [int(b) for b in re.findall(r"th:nth-child\(\d\) \{ width: (\d+)%", seite)]
    assert sum(breiten) == 100, f"{sum(breiten)}% statt 100%"


def test_kartenbilder_werden_nicht_verzerrt(seite):
    """Breite per CSS ohne Hoehe laesst die Attribut-Hoehe stehen.

    Die Kartenbilder tragen width='300' height='360' als Attribut. Setzt das CSS
    nur die Breite, bleibt height=360px wirksam und die Karte wird gequetscht –
    gemessen am 22.09.2026: 64x360 statt 64x77, Verhaeltnis 0,18 statt 0,83.
    """
    # Beide Bildpfade muessen in der Fixture vorkommen – Clan-Decks und
    # Gegner-Decks werden an verschiedenen Stellen gebaut. Genau daran ist die
    # erste Fassung dieses Tests vorbeigelaufen.
    assert "Meta-Decks" in seite, "Fixture rendert keine Clan-Decks"
    assert "Gegner-Deck" in seite, "Fixture rendert keine Gegner-Decks"

    regel = re.search(r"\.deck-images img \{([^}]*)\}", seite)
    assert regel, "keine eigene Regel fuer .deck-images img"
    assert "height: auto" in regel.group(1), "ohne height:auto gewinnt das Attribut"
    assert "aspect-ratio" in regel.group(1), \
        "ohne aspect-ratio faellt das Deck zusammen, wenn die Bilder blockiert sind"

    # Und inline darf keine Breite ohne Hoehe mehr auftauchen.
    for bild in re.findall(r"<img [^>]*>", seite):
        stil = re.search(r"style=['\"]([^'\"]*)['\"]", bild)
        if stil and "width" in stil.group(1):
            assert "height" in stil.group(1), f"Breite ohne Hoehe inline: {bild[:90]}"


def test_kartenbilder_haben_alt_und_laden_verzoegert(seite):
    bilder = re.findall(r"<img [^>]*>", seite)
    assert bilder, "keine Kartenbilder gerendert"
    assert all(re.search(r'alt="[^"]+"', b) for b in bilder)
    assert all("loading='lazy'" in b for b in bilder)


def test_keine_deutschen_reste_in_der_englischen_ansicht(seite):
    ohne_deutsch = re.sub(r"<span class=['\"]i18n-de['\"]>.*?</span>", "", seite, flags=re.S)
    # Wortgrenze am Ende, sonst schlaegt "Uhr" auch in deutschen Code-Kommentaren
    # an ("Uhrzeit"). Die sind nie sichtbar, ein Treffer dort waere ein
    # Fehlalarm - und ein Test, der ohne Grund meckert, wird bald ignoriert.
    marker = (r"Gespendet:", r"Lieblingskarte", r"Kriegssiege", r"Boot-Angriffe",
              r"Welpenschutz aktiv", r"\d\sUhr\b")
    reste = [m for m in marker if re.search(m, ohne_deutsch)]
    assert not reste, f"deutsche Reste in der EN-Ansicht: {reste}"


# ── Karenzzeit nach einer Regeländerung ─────────────────────────────────────

def test_karenzzeit_erkennt_zeitraum_korrekt():
    """Vor und am Stichtag aktiv, danach nicht mehr – sie läuft von selbst ab."""
    from datetime import date
    m = _mg()
    _cfg.STRIKES_AUSGESETZT_BIS = "2026-10-20"
    assert m.karenzzeit_aktiv(date(2026, 10, 1))[0] is True
    assert m.karenzzeit_aktiv(date(2026, 10, 20))[0] is True, "Stichtag zählt noch dazu"
    assert m.karenzzeit_aktiv(date(2026, 10, 21))[0] is False
    assert m.karenzzeit_aktiv(date(2026, 10, 1))[1] == "20.10.2026"


def test_karenzzeit_ohne_datum_ist_aus():
    m = _mg()
    _cfg.STRIKES_AUSGESETZT_BIS = None
    assert m.karenzzeit_aktiv()[0] is False


def test_karenzzeit_bei_unsinnigem_datum_ist_aus():
    """Ein Tippfehler darf nicht stillschweigend alle Maßnahmen abschalten."""
    m = _mg()
    _cfg.STRIKES_AUSGESETZT_BIS = "20.10.2026"   # falsches Format
    assert m.karenzzeit_aktiv()[0] is False


def _lauf_mit_karenz(karenz_bis, is_weekly=True):
    """Erzeugt einen Wochenlauf mit einem Spieler, der klar unter der Grenze liegt."""
    import pandas as pd
    import shutil
    alter_pfad = os.getcwd()
    os.chdir(REPO)
    _gesichert = zustand_sichern()
    try:
        m = _mg()
        _cfg.STRIKES_AUSGESETZT_BIS = karenz_bis
        # 6 Kriege im Clan, nur einer gespielt -> Score weit unter 50
        zeile = _zeile("#ZZZ", "Aussetzer", "elder",
                       {"20260817": _krieg(200, 1), "20260810": _krieg(0, 0),
                        "20260803": _krieg(0, 0), "20260727": _krieg(0, 0),
                        "20260720": _krieg(0, 0), "20260713": _krieg(0, 0)})
        strikes = {"players": {}, "last_strike_week": 0,
                   "demoted_this_week": ["AlterEintrag"], "kicked_this_week": []}
        html, _, _, _, strikes_nachher, gekickt = m.generate_html_report(
            df_active=pd.DataFrame([zeile]),
            df_history=pd.DataFrame(columns=["player_name", "score", "date", "trophies"]),
            fame_spalte="s_zzzcurrent_fame", heute_datum="20.10.2026, 12:00 Uhr",
            header_img_src="", radar_clans=[],
            records={"donations": {"name": "-", "val": 0}, "delta": {"name": "-", "val": 0},
                     "trophies": {"name": "-", "val": 0}},
            strikes_data=strikes, race_state_de="Trainingstag", raw_mahnwache=[],
            top_decks_data={}, echte_neulinge=[], rueckkehrer=[], warn_rueckkehrer=[],
            kicked_players={}, is_weekly_run=is_weekly)
        return html, strikes_nachher, gekickt
    finally:
        os.chdir(alter_pfad)
        zustand_zurueck(_gesichert)


def test_karenzzeit_verhindert_jede_massnahme():
    """Kernzusage: in der Karenzzeit keine Verwarnung, keine Degradierung, kein Kick."""
    html, strikes, gekickt = _lauf_mit_karenz("2099-12-31")
    assert strikes["demoted_this_week"] == [], "niemand darf degradiert werden"
    assert strikes["kicked_this_week"] == [], "niemand darf entfernt werden"
    assert not strikes["players"], "es darf auch keine Verwarnung gesammelt werden"


def test_wochenwechsel_wird_auch_in_der_karenzzeit_gebucht():
    """Sonst zeigte der Konsequenzen-Block die Namen der Vorwoche als 'diese Woche'."""
    _, strikes, _ = _lauf_mit_karenz("2099-12-31")
    assert "AlterEintrag" not in strikes["demoted_this_week"]
    assert strikes["last_strike_week"] != 0, "Woche muss weitergezählt werden"


def test_ohne_karenzzeit_greift_die_massnahme_wieder():
    """Gegenprobe – die Schonfrist darf die Regel nicht dauerhaft aushebeln."""
    _, strikes, _ = _lauf_mit_karenz("2020-01-01")   # längst abgelaufen
    assert strikes["demoted_this_week"] == ["Aussetzer"]


def test_karenzzeit_wird_auf_der_seite_angekuendigt():
    html, _, _ = _lauf_mit_karenz("2099-12-31")
    assert "Schonfrist bis" in html and "31.12.2099" in html
    assert "keine Verwarnungen" in html


# ---------------------------------------------------------------------------
# Wochenlauf: Wird RUN_MODE=weekly ueberhaupt jemals gesetzt?
#
# Warum es diese drei Tests gibt: Genau das war von April bis September 2026
# nicht der Fall. Der einzige Workflow hatte `RUN_MODE: radar` fest verdrahtet
# und keinen zweiten Ausloeser, also blieb `is_weekly_run` dauerhaft False.
# Folge: keine Verwarnung, keine Degradierung, kein Kick, kein Eintrag in
# score_history.csv und keine Wochenmail – fuenf Monate lang, ohne eine einzige
# Fehlermeldung. Die gesamte Bewertungslogik lief ins Leere, und von aussen war
# das nicht zu sehen.
#
# Bewusst als Textpruefung statt ueber pyyaml: Die Testsuite soll ohne
# zusaetzliche Abhaengigkeit laufen, und geprueft wird ohnehin die Anwesenheit
# bestimmter Werte, nicht die YAML-Struktur.
# ---------------------------------------------------------------------------
WORKFLOW = os.path.join(REPO, ".github", "workflows", "main.yml")


def _workflow_text():
    with open(WORKFLOW, encoding="utf-8") as f:
        return f.read()


def test_wochenlauf_ist_ueberhaupt_erreichbar():
    """RUN_MODE darf nicht auf einen einzigen Wert festgenagelt sein."""
    text = _workflow_text()
    assert "schedule:" in text, "ohne schedule-Block laeuft der Wochenlauf nie automatisch"
    assert "weekly" in text, "RUN_MODE=weekly kommt im Workflow gar nicht vor"
    assert not re.search(r"^\s*RUN_MODE:\s*radar\s*$", text, re.M), (
        "RUN_MODE ist fest auf radar verdrahtet – genau der Fehler von 04-09/2026"
    )


def test_zehn_minuten_lauf_bleibt_radar():
    """Gegenprobe: cron-job.org schickt keinen Input, da muss radar herauskommen."""
    text = _workflow_text()
    assert "default: radar" in text, "ohne Default verliert der 10-Minuten-Lauf seinen Modus"
    assert "'radar'" in text, "der Ausdruck braucht radar als letzten Rueckfallwert"


def test_wochenlauf_startet_erst_nach_dem_warlog_refresh():
    """Montags, aber nicht zu frueh.

    Das Flussrennen endet um 10:00 UTC (is_clan_war_period), und Supercells
    riverracelog fuehrt den gerade beendeten Krieg nicht im selben Moment. Ein
    Lauf direkt danach wuerde auf veralteten Daten bewerten – der Fehler waere
    still, die Zahlen einfach falsch. Deshalb 12:00 UTC.
    """
    treffer = re.findall(r"-\s*cron:\s*['\"]([^'\"]+)['\"]", _workflow_text())
    assert treffer, "kein cron-Eintrag gefunden"
    for ausdruck in treffer:
        minute, stunde, _tag, _monat, wochentag = ausdruck.split()
        assert wochentag == "1", f"Wochenlauf soll montags starten, steht aber auf {wochentag}"
        assert int(stunde) >= 12, f"{ausdruck} liegt vor dem Warlog-Refresh"
        assert minute.isdigit(), f"{ausdruck} laeuft mehrmals pro Stunde"


# ── Erklaertext zur Score-Formel ────────────────────────────────────────────


def test_regelseite_nennt_die_geltenden_gewichte(seite):
    """Jedes Gewicht im Erklaertext muss zu config.py passen.

    Vom 22.09. bis 11.12.2026 stand auf der Regelseite "50% Deck-Nutzung,
    30% Anwesenheit, 20% Kampfqualität", obwohl SCORE_MODELL_ERFUELLUNG
    laengst mit 80/20 rechnete. Fast drei Monate lang erklaerte die Seite
    damit eine Formel, die es nicht mehr gab - und niemandem fiel es auf,
    weil nichts kaputt war, nur falsch.
    """
    from config import (
        SCORE_GEWICHT_ERFUELLUNG,
        SCORE_GEWICHT_QUALITAET,
        SCORE_MODELL_ERFUELLUNG,
    )

    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    nur_text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())

    erwartet = {
        "Erfüllung": SCORE_GEWICHT_ERFUELLUNG,
        "Qualität": SCORE_GEWICHT_QUALITAET,
        "Kampfqualität": SCORE_GEWICHT_QUALITAET,
    }
    # Nur GEWICHTE pruefen, keine Schwellwerte. Die Farblegende sagt zu Recht
    # "🟢 ≥ 80% Anwesenheit" - das ist eine Grenze, kein Gewicht. Ein Test, der
    # darauf anspringt, meckert bei harmlosem Text und wird bald ignoriert.
    VERGLEICH = ("≥", "≤", ">", "<", "unter", "über", "ab ", "mindestens", "mehr als")
    muster = r"(\d+)\s?%\s?(Erfüllung|Kampfqualität|Qualität|Deck-Nutzung|Anwesenheit|Dabei-Quote)"

    treffer = []
    for m in re.finditer(muster, nur_text):
        davor = nur_text[max(0, m.start() - 14):m.start()]
        if any(v in davor for v in VERGLEICH):
            continue
        treffer.append((m.group(1), m.group(2)))
    assert treffer, "die Seite erklaert die Score-Formel gar nicht mehr"

    for wert, faktor in treffer:
        assert faktor in erwartet, (
            f"'{wert}% {faktor}' benennt einen Faktor, den es im aktiven Modell "
            f"nicht gibt (SCORE_MODELL_ERFUELLUNG={SCORE_MODELL_ERFUELLUNG})"
        )
        assert int(wert) == erwartet[faktor], (
            f"Seite sagt '{wert}% {faktor}', config.py sagt {erwartet[faktor]}%"
        )

    # Die Summe muss 100 ergeben, sonst erklaert die Seite eine Rechnung,
    # die nicht aufgeht - egal ob die Einzelwerte zu config.py passen.
    assert SCORE_GEWICHT_ERFUELLUNG + SCORE_GEWICHT_QUALITAET == 100, \
        "SCORE_GEWICHT_ERFUELLUNG + SCORE_GEWICHT_QUALITAET ergibt nicht 100"


# ── Nachholen eines ausgefallenen Wochenlaufs ───────────────────────────────
#
# Der schedule-Trigger von GitHub kam zwischen 28.09. und 08.12.2026 um 7 bis
# 13,5 Stunden zu spaet und fiel an drei Montagen ganz aus - darunter der
# 26.10., die erste Woche nach Ablauf der Schonfrist. Diese Tests halten fest,
# dass ein Ausfall nachgeholt wird UND dass daraus kein Dauerfeuer wird.


def test_wochenschluessel_vergleich_ueberlebt_json():
    """strikes.json macht aus (2026, 50) ein [2026, 50].

    Der alte Vergleich `last_strike_week != curr_week` war Liste gegen Tupel
    und damit IMMER True - die Wochensperre hat nie gegriffen. Genau darauf
    steht aber die Nachhol-Logik.
    """
    m = _mg()
    woche = m.kriegswoche()
    aus_json = json.loads(json.dumps({"w": woche}))["w"]

    assert isinstance(aus_json, list), "Annahme falsch: JSON liefert kein list"
    assert aus_json != woche, "Annahme falsch: Liste und Tupel sind hier gleich"
    assert m.gleiche_woche(aus_json, woche), \
        "gleiche_woche erkennt den JSON-Rueckweg nicht – Wochensperre greift nicht"


def test_wochenschluessel_unterscheidet_verschiedene_wochen():
    m = _mg()
    assert not m.gleiche_woche([2026, 49], (2026, 50))
    assert not m.gleiche_woche([2025, 50], (2026, 50))
    # Startwert 0 und Schrott gelten als "noch nicht gebucht".
    assert not m.gleiche_woche(0, (2026, 50))
    assert not m.gleiche_woche(None, (2026, 50))
    assert not m.gleiche_woche(["kaputt"], (2026, 50))


def test_gebuchte_woche_wird_nicht_nachgeholt():
    """Sonst liefe die Durchsetzung bei jedem 10-Minuten-Lauf erneut."""
    m = _mg()
    mi = datetime.datetime(2026, 12, 9, 14, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    strikes = {"last_strike_week": list(m.kriegswoche(mi))}

    faellig, _ = m.wochenlauf_faellig(strikes, jetzt=mi)
    assert not faellig, "nachgeholt, obwohl die Woche schon gebucht ist"


def test_ausgefallener_wochenlauf_wird_nachgeholt():
    """Der 26.10.2026 fiel aus – ein Lauf danach muss ihn nachholen."""
    m = _mg()
    strikes = {"last_strike_week": [2026, 43]}  # Vorwoche gebucht, KW 44 nicht

    # Montag 26.10.2026, 14:10 Berlin – Fenster offen, nichts gebucht.
    mo = datetime.datetime(2026, 10, 26, 14, 10, tzinfo=ZoneInfo("Europe/Berlin"))
    faellig, wann = m.wochenlauf_faellig(strikes, jetzt=mo)
    assert faellig, "ausgefallener Wochenlauf wird nicht nachgeholt"
    assert "26.10.2026" in wann


def test_nachholen_laeuft_nie_vor_dem_schedule():
    """Der Nachholer darf nicht früher feuern als der Auslöser, den er ersetzt.

    Das Flussrennen endet montags 10:00 UTC, und Supercells riverracelog führt
    den gerade beendeten Krieg nicht im selben Moment. Der schedule steht auf
    12:00 UTC = 14:00 Berlin (Sommer) bzw. 13:00 (Winter); das Nachhol-Fenster
    liegt deshalb bei 14:00 Berlin und damit in beiden Varianten mindestens
    zwei Stunden hinter dem Rennende.
    """
    m = _mg()
    strikes = {"last_strike_week": [2026, 43]}

    for stunde in (9, 12, 13):
        frueh = datetime.datetime(2026, 10, 26, stunde, 30, tzinfo=ZoneInfo("Europe/Berlin"))
        faellig, grund = m.wochenlauf_faellig(strikes, jetzt=frueh)
        assert not faellig, f"um {stunde}:30 Berlin schon nachgeholt – zu früh"
        assert "14:00" in grund

    spaet = datetime.datetime(2026, 10, 26, 14, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    assert m.wochenlauf_faellig(strikes, jetzt=spaet)[0], \
        "ab 14:00 muss nachgeholt werden"


def test_nachholen_auch_spaeter_in_der_woche():
    """Ein Ausfall am Montag darf nicht die ganze Woche kosten."""
    m = _mg()
    strikes = {"last_strike_week": [2026, 43]}

    for tag, label in [(27, "Dienstag"), (29, "Donnerstag"), (1, "Sonntag")]:
        monat = 10 if tag != 1 else 11
        jetzt = datetime.datetime(2026, monat, tag, 3, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        assert m.wochenlauf_faellig(strikes, jetzt=jetzt)[0], \
            f"am {label} wird der fehlende Wochenlauf nicht nachgeholt"


# ── Kriegsverlauf ohne Render-Umweg ─────────────────────────────────────────
#
# Der Verlauf kam bis 12/2026 über prefetch_warlog.py von der Render-API: 50
# Einzel-Requests für Daten, die der Lauf selbst schon hatte. Als die
# Render-Instanz von Anfang Oktober bis Mitte Dezember 2026 auf "suspended"
# stand, zeigte die Seite zwei Monate lang für ALLE Spieler "Keine
# Kriegsdaten vorhanden" - und kein Test schlug an, weil die Fixture nie
# warlog_data übergab.


def _race(datum, teilnehmer, unser_platz=1, fremde_clans=0):
    """Ein riverracelog-Eintrag, wie Supercell ihn liefert."""
    standings = [{"clan": {"tag": f"#FREMD{i}", "participants": []}}
                 for i in range(fremde_clans)]
    unser = {"clan": {"tag": "#Y9YQC8UG", "participants": teilnehmer}}
    standings.insert(unser_platz - 1, unser)
    return {"createdDate": datum, "standings": standings}


def test_warlog_cache_entsteht_aus_dem_riverracelog():
    """Die fünf Felder, die buildTable() im Browser braucht."""
    m = _mg()
    races = [_race("20261207T100000.000Z",
                   [{"tag": "#AAA", "fame": 2800, "decksUsed": 16, "boatAttacks": 3}],
                   unser_platz=2, fremde_clans=4)]

    cache = m.baue_warlog_cache(races)

    assert "#AAA" in cache, "Spieler fehlt im Kriegsverlauf"
    krieg = cache["#AAA"][0]
    assert krieg["created_date"] == "20261207", \
        "buildTable zerlegt das Datum per slice – es muss JJJJMMTT sein"
    assert krieg["fame"] == 2800
    assert krieg["decks_used"] == 16
    assert krieg["boat_attacks"] == 3
    assert krieg["our_rank"] == 2, "Platzierung wird aus der standings-Reihenfolge gelesen"


def test_warlog_cache_sortiert_neueste_zuerst():
    """buildTable zeigt die ersten 12 Einträge – also müssen die aktuellen vorn stehen."""
    m = _mg()
    races = [
        _race("20261123", [{"tag": "#AAA", "fame": 1000, "decksUsed": 8}]),
        _race("20261207", [{"tag": "#AAA", "fame": 3000, "decksUsed": 16}]),
        _race("20261130", [{"tag": "#AAA", "fame": 2000, "decksUsed": 12}]),
    ]

    daten = m.baue_warlog_cache(races)["#AAA"]
    assert [w["created_date"] for w in daten] == ["20261207", "20261130", "20261123"]


def test_warlog_cache_ueberspringt_fremde_kriege():
    """Kriege ohne unseren Clan in den standings liefern keine Zeilen."""
    m = _mg()
    races = [{"createdDate": "20261207",
              "standings": [{"clan": {"tag": "#ANDERER",
                                      "participants": [{"tag": "#XXX", "fame": 9}]}}]}]

    cache = m.baue_warlog_cache(races)
    assert cache == {}, "Teilnehmer eines fremden Clans im Kriegsverlauf"


def test_warlog_cache_braucht_keinen_fremden_dienst():
    """Kein Netzzugriff in baue_warlog_cache.

    Das war die Ursache des Zwei-Monats-Ausfalls: Die Daten lagen im Lauf
    bereits vor, wurden aber über einen fremden Dienst nochmal geholt.

    Geprüft wird der Syntaxbaum, nicht der Text - der Docstring der Funktion
    nennt "Requests" und "Render" absichtlich, um den Vorfall festzuhalten.
    """
    m = _mg()
    baum = ast.parse(textwrap.dedent(inspect.getsource(m.baue_warlog_cache)))

    namen = {n.id for n in ast.walk(baum) if isinstance(n, ast.Name)}
    namen |= {n.attr for n in ast.walk(baum) if isinstance(n, ast.Attribute)}
    # Bewusst nur eindeutige Namen: ein pauschales "get" würde dict.get treffen.
    for verboten in ("requests", "httpx", "urlopen", "urlretrieve", "urlretrieve"):
        assert verboten not in namen, \
            f"baue_warlog_cache ruft '{verboten}' auf – holt die Daten also wieder aus der Ferne"

    # Auch keine URL als Literal.
    texte = [n.value for n in ast.walk(baum) if isinstance(n, ast.Constant)
             and isinstance(n.value, str)]
    for t in texte:
        assert "://" not in t, f"URL im Code von baue_warlog_cache: {t!r}"


def test_seite_bettet_den_kriegsverlauf_ein(seite):
    """WARLOG_DATA darf nicht für alle Spieler leer sein.

    Genau dieser Zustand stand zwei Monate live: 50 Tags, überall 0 Kriege.
    Die Seite sah dabei vollständig aus - nur klappte jeder Spieler eine
    leere Tabelle auf.
    """
    treffer = re.search(r"var WARLOG_DATA = (\{.*?\});\n", seite, re.S)
    assert treffer, "WARLOG_DATA steht nicht in der Seite"

    daten = json.loads(treffer.group(1).replace("<\\/", "</"))
    assert daten, "WARLOG_DATA ist ein leeres Objekt"

    mit_kriegen = {tag: w for tag, w in daten.items() if w}
    assert mit_kriegen, \
        "kein einziger Spieler hat Kriegsdaten – der Verlauf bleibt für alle leer"

    krieg = mit_kriegen["#AAA"][0]
    # Die Felder, die buildTable() liest. Fehlt eines, bleibt die Spalte leer,
    # ohne dass irgendwo ein Fehler auftaucht.
    for feld in ("created_date", "fame", "decks_used", "boat_attacks", "our_rank"):
        assert feld in krieg, f"buildTable braucht '{feld}', es fehlt im eingebetteten Verlauf"


def test_warlog_cache_laesst_ehemalige_draussen():
    """Der riverracelog führt auch längst Ausgetretene.

    Beim ersten Lauf von baue_warlog_cache standen 83 Spieler in der Datei,
    33 davon ohne Tabellenzeile auf der Seite. Deren Kriegsstatistik lag damit
    unsichtbar, aber dauerhaft lesbar in der öffentlichen index.html und in
    der Git-Historie.
    """
    m = _mg()
    races = [_race("20261207", [
        {"tag": "#AKTIV", "fame": 2800, "decksUsed": 16},
        {"tag": "#EHEMALIG", "fame": 900, "decksUsed": 4},
    ])]

    cache = m.baue_warlog_cache(races, erlaubte_tags={"#AKTIV"})

    assert "#AKTIV" in cache
    assert "#EHEMALIG" not in cache, \
        "Kriegsstatistik eines Ausgetretenen landet in der öffentlichen Seite"


def test_warlog_cache_achtet_auf_das_opt_out():
    """Wer sich von der Website abmeldet, verschwindet auch aus dem Verlauf."""
    m = _mg()
    races = [_race("20261207", [
        {"tag": "#BLEIBT", "fame": 2800, "decksUsed": 16},
        {"tag": "#OPTOUT", "fame": 2700, "decksUsed": 15},
    ])]

    # So entsteht die Menge im Lauf: aktuelle Mitglieder minus Opt-outs.
    mitglieder = {"#BLEIBT": {"name": "Bleibt"}, "#OPTOUT": {"name": "Weg"}}
    erlaubt = {
        m.normalize_player_tag(t) for t, d in mitglieder.items()
        if not m.is_player_opted_out(tag=t, name=d["name"],
                                     opted_out_tags={"#OPTOUT"}, opted_out_names=set())
    }

    cache = m.baue_warlog_cache(races, erlaubte_tags=erlaubt)
    assert "#BLEIBT" in cache
    assert "#OPTOUT" not in cache, "Opt-out wird beim Kriegsverlauf übergangen"


def test_seite_bettet_nur_spieler_mit_zeile_ein(seite):
    """Jeder Tag in WARLOG_DATA muss eine Tabellenzeile haben.

    Zweite Schranke neben baue_warlog_cache: Die warlog_cache.json im Repo
    kann älter sein als der Lauf. Was hier durchrutscht, steht dauerhaft in
    der öffentlichen Seite.
    """
    treffer = re.search(r"var WARLOG_DATA = (\{.*?\});\n", seite, re.S)
    assert treffer, "WARLOG_DATA steht nicht in der Seite"
    daten = json.loads(treffer.group(1).replace("<\\/", "</"))

    zeilen_tags = set(re.findall(r'data-tag="([^"]+)"', seite))
    ohne_zeile = set(daten) - zeilen_tags
    assert not ohne_zeile, \
        f"Kriegsdaten ohne Tabellenzeile in der öffentlichen Seite: {sorted(ohne_zeile)}"


# ── Seitenkopf und Aktualitaetshinweis ──────────────────────────────────────


def test_seitenkopf_ist_vollstaendig(seite):
    """Beschreibung und Favicon - die Seite ist oeffentlich und wird indexiert."""
    kopf = seite[:seite.find("</head>")]
    assert re.search(r'<meta\s+name="description"\s+content="[^"]{60,}"', kopf), \
        "keine (oder zu knappe) meta-description – bestimmt den Suchmaschinen-Eintrag"
    assert re.search(r'<link\s+rel="icon"', kopf), \
        "kein Favicon – jeder Browser fragt /favicon.ico an und bekommt 404"
    # Regel 10 gilt auch hier: das Favicon darf nicht von fremdem Host kommen.
    icon = re.search(r'<link\s+rel="icon"[^>]*href="([^"]+)"', kopf)
    assert icon and not icon.group(1).startswith("http"), \
        "Favicon von einem fremden Host statt inline"


def test_kein_dauerhafter_aufruf_zum_neuladen(seite):
    """Die Seite weist nicht mehr pauschal auf F5 hin.

    Der Hinweis stand dauerhaft im Kopf, auch wenn die Seite die aktuellste
    war, und half genau dann nicht, wenn man ihn gebraucht haette. Ersetzt
    durch eine Pruefung, die sich nur meldet, wenn es wirklich Neues gibt.
    """
    # Erst Skript und Stil raus, dann die Tags. Deren Inhalt ueberlebt das
    # Tag-Strippen als Textknoten, und die Kommentare in diesem Projekt zitieren
    # absichtlich alte Formulierungen, um festzuhalten was warum geaendert
    # wurde. Ein Test, der darauf anspringt, verbietet genau diese Kommentare.
    ohne_code = re.sub(r"<(script|style)\b.*?</\1>", " ", seite, flags=re.S | re.I)
    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", ohne_code, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())
    assert "manuell neu laden" not in text, "alter Dauerhinweis auf F5 ist zurück"
    assert "document.lastModified" in seite, "Versionsprüfung fehlt"


# ── Kriegsverlauf im Hochformat ─────────────────────────────────────────────


def _master_quelle():
    with open(os.path.join(REPO, "Master_Auswertung_GitHub.py"), encoding="utf-8") as f:
        return f.read()


def test_kartenansicht_erreicht_den_kriegsverlauf_nicht():
    """Die Karten-Ansicht darf nicht in die verschachtelte Kriegstabelle greifen.

    Hier wird ausnahmsweise die Form der Selektoren geprüft und nicht das
    Ergebnis, weil genau sie der Fehler war: Die Regeln hießen
    "table:not(.war-hist-table) td" und sollten den Kriegsverlauf aussparen.
    Der ist aber eine Tabelle IN der Spielertabelle, und die äußere erfüllt
    das :not() – also griffen sie doch durch. Mit (0,2,2) schlugen sie dabei
    .war-history-row (0,1,0), weshalb sich der Verlauf am Handy nicht mehr
    zuklappen ließ, die Spaltenköpfe verschwanden und jede Kriegszeile die
    Beschriftungen der Spielertabelle trug ("Spieler: 30.11.2026").

    Ein Nachfahren-Selektor ist nicht an sich falsch – er ist es hier, weil
    diese Tabellen verschachtelt sind. Python kann keine Kaskade auswerten,
    deshalb prüft der Test die einzige Eigenschaft, die den Unterschied macht:
    die Kindkette.
    """
    quelle = _master_quelle()
    pre = r"table:not\(\.radar-table\):not\(\.war-hist-table\)"
    # Nachfahren-Selektor = Leerzeichen und danach ein Element statt ">".
    lose = re.findall(pre + r"(?::not\([^)]*\))* +(?![>{,])(\w[\w-]*)", quelle)
    assert not lose, (
        "Karten-Regeln mit Nachfahren-Selektor gefunden – die erreichen die "
        f"verschachtelte .war-hist-table: {sorted(set(lose))}"
    )


def test_aufklappzeile_bleibt_von_der_kartenansicht_verschont():
    """Die Verlaufszeile ist keine Spielerkarte, sondern deren Aufklappbereich.

    Sie hängt als direktes Kind in derselben tbody, die Kindkette allein nimmt
    sie also nicht aus. Ohne die Ausnahme bekäme sie display:block statt
    table-row und ließe sich nicht mehr schließen.
    """
    quelle = _master_quelle()
    pre = "table:not(.radar-table):not(.war-hist-table) > tbody > tr"
    ohne_ausnahme = []
    for treffer in re.finditer(re.escape(pre), quelle):
        rest = quelle[treffer.end():treffer.end() + 24]
        if rest.startswith(":not(.war-history-row)"):
            continue
        if rest.startswith(" > th"):   # th gibt es in der Verlaufszeile nicht
            continue
        ohne_ausnahme.append(quelle[treffer.start():treffer.end() + 24])
    assert not ohne_ausnahme, (
        "Zeilen-Regeln ohne :not(.war-history-row) – die Aufklappzeile würde "
        f"zur Karte und ließe sich nicht mehr zuklappen: {ohne_ausnahme}"
    )


def test_kriegsverlauf_bleibt_im_hochformat_kompakt():
    """Kurzdatum und ausgeblendete Boot-Spalte, damit die Tabelle schmal passt.

    Gemessen auf 375px: vorher 2233px für zehn Kriege, nachher 455px. Geprüft
    wird nicht die Pixelzahl, sondern dass beide Stellschrauben vorhanden sind –
    das Markup, das sie überhaupt erst ansprechbar macht.
    """
    quelle = _master_quelle()
    assert 'class="datum-lang"' in quelle and 'class="datum-kurz"' in quelle, \
        "Datum wird nicht in Lang- und Kurzform ausgegeben"
    assert quelle.count('class="spalte-boot"') >= 1 and "spalte-boot" in quelle, \
        "Boot-Spalte ist nicht markiert und lässt sich nicht ausblenden"
    # Beides muss auch wirklich geschaltet werden, nicht nur dastehen.
    for regel in (".datum-kurz", ".spalte-boot"):
        assert re.search(re.escape(regel) + r"[^{]*\{\{[^}]*display", quelle), \
            f"{regel} wird nirgends per display geschaltet"


def test_regelseite_nennt_keinen_falschen_score_anteil(seite):
    """Auch "N% des Scores" muss zu config.py passen, nicht nur "N% Erfüllung".

    Diese Lücke war real und hat drei Monate gekostet:
    test_regelseite_nennt_die_geltenden_gewichte sucht eine Prozentzahl direkt
    vor einem Faktornamen. Der Abschnitt Deck-Nutzung schrieb aber "der
    wichtigste Einzelfaktor im Bewertungs-System (50% des Scores)" – kein
    Faktorname dahinter, also lief die Angabe durch und stand im Dezember 2026
    immer noch auf der Seite, zwei Bildschirme unter den korrekten 80/20.
    """
    from config import (
        SCORE_ALT_GEWICHT_ANWESENHEIT,
        SCORE_ALT_GEWICHT_DECKS,
        SCORE_GEWICHT_ERFUELLUNG,
        SCORE_GEWICHT_QUALITAET,
        SCORE_MODELL_ERFUELLUNG,
    )
    erlaubt = ({SCORE_GEWICHT_ERFUELLUNG, SCORE_GEWICHT_QUALITAET}
               if SCORE_MODELL_ERFUELLUNG else
               {SCORE_ALT_GEWICHT_DECKS, SCORE_ALT_GEWICHT_ANWESENHEIT, SCORE_GEWICHT_QUALITAET})

    text = " ".join(re.sub(r"<[^>]+>", " ", seite).split())
    muster = (r"(\d{1,3})\s?%\s*(?:des Scores?|der Bewertung|der Gesamtwertung"
              r"|of the score|of the rating|of the total)")
    falsch = [int(w) for w in re.findall(muster, text) if int(w) not in erlaubt]
    assert not falsch, (
        f"Die Seite nennt {falsch} als Anteil am Score, config.py kennt nur "
        f"{sorted(erlaubt)} (SCORE_MODELL_ERFUELLUNG={SCORE_MODELL_ERFUELLUNG})"
    )


def test_deck_formel_beschreibt_die_tatsaechliche_rechnung(seite):
    """Der Nenner Y zählt Kriege IM CLAN, nicht nur die mit Teilnahme.

    Die Seite erklärte "Y = Anzahl der Kriege, in denen du dabei warst × 16".
    Seit SCORE_MODELL_ERFUELLUNG wird aber gegen wars_in_history_window
    gerechnet, also gegen die Kriege im Clan. Ein voll gespielter und ein
    verpasster Krieg ergeben dadurch 16/32 – nach dem alten Satz wären es
    16/16 gewesen. Live belegt an pacemenn: dabei 3/6, Decks 24/96.

    Geprüft wird beides zusammen, Text und Rechnung. Nur so fällt auf, wenn
    eins von beiden wandert.
    """
    from config import SCORE_MODELL_ERFUELLUNG
    if not SCORE_MODELL_ERFUELLUNG:
        pytest.skip("altes Modell rechnet gegen die Kriege mit Teilnahme")

    quelle = _master_quelle()
    assert 'max_moegliche_decks   = deck_quote["moeglich"]' in quelle, \
        "Der Score bildet den Nenner nicht mehr aus den gewerteten Kriegen – Text prüfen"

    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())
    assert "in denen du dabei warst × 16" not in text, \
        "alte Formel zurück: zählt verpasste Kriege nicht in den Nenner"
    assert "gewerteten Kriege × 16" in text, "Y wird nicht über die gewerteten Kriege erklärt"
    assert "0 von 16" in text, "dass ein verpasster Krieg als 0 von 16 zählt, steht nirgends"
    assert "in dem du beigetreten bist" in text, \
        "dass der Beitrittskrieg herausfällt, steht nicht auf der Seite"


# ── Beitrittskrieg: ein Massstab für Score und Deck-Quote ───────────────────


def test_beitrittskrieg_zaehlt_im_score_genauso_wie_in_der_deckquote():
    """Wer mit 2 Decks einsteigt und danach alles spielt, ist nicht auffällig.

    Gemeldet und nachgerechnet: Die Deck-Quote ließ den angebrochenen
    Beitrittskrieg aus, der Score rechnete für denselben Krieg trotzdem mit 16
    möglichen Decks. Ergebnis für 2 Decks beim Einstieg und danach 16/16:
    Quote 100 %, Score 48,33 – unter der Warngrenze von 50, bei perfekter
    Deck-Nutzung. Der Welpenschutz fing das nicht ab, der deckt nur den
    allerersten Krieg (MIN_PARTICIPATION = 1), und hier ist es der zweite.
    """
    from config import (SCORE_GEWICHT_ERFUELLUNG, SCORE_GEWICHT_QUALITAET,
                        SCORE_MODELL_ERFUELLUNG, STRIKE_THRESHOLD)
    if not SCORE_MODELL_ERFUELLUNG:
        pytest.skip("gilt nur für das Erfüllungs-Modell")
    m = _mg()

    # Krieg 1: nicht im Clan. Krieg 2: Beitritt mitten drin, 2 Decks.
    # Krieg 3: voll dabei, alle 16 gespielt.
    kriege = [{"decks": 0, "im_clan": False},
              {"decks": 2, "im_clan": True},
              {"decks": 16, "im_clan": True}]
    quote = m.bewerte_deck_quote(kriege)
    assert quote["moeglich"] == 16 and quote["decks"] == 16, \
        "bewerte_deck_quote wertet den Beitrittskrieg plötzlich mit"

    # Derselbe Maßstab im Score: Erfüllung aus den gewerteten Kriegen.
    erfuellung = quote["decks"] / quote["moeglich"]
    qualitaet = max(0.0, min(1.0, (100 - 75) / 150))   # magere 100 Fame/Deck
    score = round(SCORE_GEWICHT_ERFUELLUNG * erfuellung + SCORE_GEWICHT_QUALITAET * qualitaet, 2)
    assert score >= STRIKE_THRESHOLD, (
        f"Score {score} liegt unter der Warngrenze {STRIKE_THRESHOLD}, obwohl jedes "
        f"spielbare Deck gespielt wurde"
    )


def test_score_und_deckquote_nutzen_dieselbe_grundlage():
    """Beide Zahlen müssen aus bewerte_deck_quote kommen, nicht aus zwei Quellen.

    Die Spalte zeigte die rohen Decks (18), der Score rechnete mit 16 – das wäre
    derselbe Widerspruch an anderer Stelle gewesen.
    """
    quelle = _master_quelle()
    assert 'max_moegliche_decks   = deck_quote["moeglich"]' in quelle
    assert 'decks_gewertet        = deck_quote["decks"]' in quelle
    assert '"total_decks": decks_gewertet if SCORE_MODELL_ERFUELLUNG else decks_total' in quelle, \
        "Die Tabelle zeigt wieder die rohen Decks statt der gewerteten"
    # Reihenfolge: die Quote muss VOR dem Score stehen, sonst gibt es sie dort nicht.
    assert quelle.index("deck_quote = bewerte_deck_quote(") < quelle.index("# Score-Logik."), \
        "bewerte_deck_quote läuft wieder nach der Score-Berechnung"


# ── Spenden-Gedächtnis, Prognose, Wortwahl ─────────────────────────────────


def test_spenden_reset_prueft_die_woche_wie_die_strikes():
    """Der Donnerstags-Reset darf nicht bei jedem Lauf greifen.

    json.dump schreibt das Tupel (2026, 50) als Liste [2026, 50], und
    list != tuple ist in Python immer True. Der alte Vergleich
    `memory.get("last_reset_week") != curr_week` hielt deshalb nie – das
    Spenden-Gedächtnis, das den Höchststand hält, wurde donnerstags bei jedem
    10-Minuten-Lauf geleert. Derselbe Fehler wie früher bei last_strike_week;
    dies war die letzte Stelle dieser Art im Repo.
    """
    quelle = _master_quelle()
    assert 'gleiche_woche(memory.get("last_reset_week", 0), curr_week)' in quelle, \
        "Der Spenden-Reset vergleicht die Woche wieder direkt"
    assert 'memory.get("last_reset_week") != curr_week' not in quelle

    # Und der Helfer muss den JSON-Umweg wirklich überleben.
    m = _mg()
    gespeichert = json.loads(json.dumps(m.kriegswoche()))
    assert isinstance(gespeichert, list), "Annahme geändert: JSON liefert keine Liste mehr"
    assert m.gleiche_woche(gespeichert, m.kriegswoche()) is True


def test_keine_weiteren_wochenvergleiche_ohne_helfer():
    """Sucht im ganzen Repo nach Wiederholungen des Liste-gegen-Tupel-Fehlers."""
    import glob
    treffer = []
    for pfad in glob.glob(os.path.join(REPO, "**", "*.py"), recursive=True):
        if os.sep + "tests" + os.sep in pfad or "__pycache__" in pfad:
            continue
        with open(pfad, encoding="utf-8") as f:
            for nr, zeile in enumerate(f, 1):
                if re.search(r"_week[\"']?\)?\s*[!=]=", zeile) and "gleiche_woche" not in zeile:
                    treffer.append(f"{os.path.basename(pfad)}:{nr}")
    assert not treffer, f"Wochenvergleich ohne gleiche_woche(): {treffer}"


def test_prognose_rechnet_den_best_case_fuer_uns():
    """Best Case heißt bestes Ergebnis für uns, nicht gleicher Ertrag für alle.

    Vorher bekam im Best Case jeder Clan 200 Medaillen pro Deck, auch die
    Gegner. Wer zurücklag, aber pro Deck mehr holen konnte, las deshalb
    "Platz 1 nicht mehr erreichbar", obwohl Platz 1 möglich war.
    """
    with open(os.path.join(REPO, "app", "routes", "war.py"), encoding="utf-8") as f:
        quelle = f.read()
    assert "gegner_pro_deck" in quelle, "Prognose trennt uns nicht mehr von den Gegnern"
    # Die Grenzen kommen aus config.py (PROGNOSE_EFF_MIN/MAX). Dass die
    # Rechnung damit auch läuft, prüft test_prognose_endpunkt_laeuft am Ergebnis –
    # dieser Textvergleich allein hat den NameError vom 11.12. nicht bemerkt.
    assert "project_rank(clans, PROGNOSE_EFF_MAX, gegner_pro_deck=PROGNOSE_EFF_MIN)" in quelle, \
        "Best Case ist nicht unserer"
    assert "project_rank(clans, PROGNOSE_EFF_MIN, gegner_pro_deck=PROGNOSE_EFF_MAX)" in quelle, \
        "Worst Case ist nicht unserer"
    assert "project_rank(clans, 200)" not in quelle


def test_tagespunkte_null_bleibt_null():
    """0 Tagespunkte ist eine Antwort, kein fehlender Wert.

    `c.get("periodPoints", 0) or sum(fame)` griff auch bei echten 0 Punkten –
    normal, solange am Kriegstag noch niemand gespielt hat – und setzte dann
    die Fame des ganzen Kriegs als Tagesleistung an.
    """
    with open(os.path.join(REPO, "app", "routes", "war.py"), encoding="utf-8") as f:
        quelle = f.read()
    assert 'c.get("periodPoints", 0) or sum(' not in quelle, "der alte or-Rückfall ist zurück"
    assert "_period if _period is not None else" in quelle


def test_seite_verwechselt_kriegstag_nicht_mit_krieg(seite):
    """Ein Kriegstag hat 4 Decks, ein ganzer Krieg 16.

    Die Score-Erklärung schrieb "Ein ausgelassener Kriegstag zählt als 0 von
    16", während dieselbe Seite den Kriegstag zwei Absätze höher korrekt als
    "0 von 4 Kämpfen" definiert – dasselbe Wort in zwei Bedeutungen.
    """
    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())
    for treffer in re.finditer(r"Kriegstag(.{0,40})", text):
        rest = treffer.group(1)
        assert "16" not in rest, (
            f"'Kriegstag{rest}' – ein Kriegstag hat 4 Decks, nicht 16. Gemeint ist der Krieg."
        )
    assert "ausgelassener Krieg zählt als 0 von 16" in text, \
        "die Erklärung nennt den ausgelassenen Krieg nicht mehr"


def test_nebenwirkungen_liste_ist_vollstaendig():
    """Jede Datei, die generate_html_report schreibt, muss gesichert werden.

    Die Liste von Hand zu pflegen reicht nicht: Als clan_kennzahlen.json
    dazukam, fiel erst beim git status auf, dass jeder Testlauf sie mit
    synthetischen Zahlen im Repo liegen ließ – in einer Datei, die der Cron
    committet. Dieser Test sucht die Schreibzugriffe im AST, damit die nächste
    neue Zustandsdatei nicht wieder durchrutscht.

    Lesezugriffe zählen nicht: warlog_cache.json wird hier nur gelesen,
    geschrieben wird sie an anderer Stelle.
    """
    with open(os.path.join(REPO, "Master_Auswertung_GitHub.py"), encoding="utf-8") as f:
        baum = ast.parse(f.read())
    fn = next(n for n in ast.walk(baum)
              if isinstance(n, ast.FunctionDef) and n.name == "generate_html_report")

    # Variablen, die auf BASE_DIR / "datei" zeigen
    pfade = {}
    for n in ast.walk(fn):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)
                and isinstance(n.value, ast.BinOp) and isinstance(n.value.op, ast.Div)
                and isinstance(n.value.left, ast.Name) and n.value.left.id == "BASE_DIR"
                and isinstance(n.value.right, ast.Constant)):
            pfade[n.targets[0].id] = n.value.right.value

    geschrieben = set()
    for n in ast.walk(fn):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in ("write_text", "write_bytes")
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id in pfade):
            geschrieben.add(pfade[n.func.value.id])

    assert geschrieben, "keine Schreibzugriffe gefunden – prüft der Test noch das Richtige?"
    fehlt = geschrieben - set(NEBENWIRKUNGEN)
    assert not fehlt, (
        f"generate_html_report schreibt {sorted(fehlt)}, aber NEBENWIRKUNGEN sichert das "
        f"nicht – ein Testlauf hinterlässt Testdaten in einer Datei, die der Cron committet."
    )


# ── Noch nicht bewertbar + Beförderungsregel ───────────────────────────────


def test_jeder_spieler_hat_einen_block(seite, zeilen):
    """Kein Spieler darf still aus der Tabelle fallen.

    Die Leistungsstufen-Blöcke suchen ihre Zeilen über `p["tier"] == tier_name`,
    also über einen Zeichenvergleich. Als die Stufe "Noch nicht bewertbar"
    dazukam, trug die Zuweisung den Namen ohne 🌱-Präfix, die Blockliste mit –
    der Spieler erschien in keinem Block und fehlte komplett in der öffentlichen
    Tabelle. Kein Fehler, keine Warnung, nur weg.
    """
    # data-name traegt den escapeten Namen – vor dem Vergleich zuruecklesen,
    # sonst scheitert der Test am Spieler mit Markup im Namen statt am Fehler.
    namen_in_zeilen = {html_lib.unescape(re.search(r'data-name="([^"]*)"', z).group(1))
                       for z in zeilen}
    # Alle Spieler, die die Fixture füttert (ohne Urlaub – die Fixture hat keine)
    erwartet = {"Vorbild", ">MRK< <img src=x onerror=alert(1)>",
                "Dauerinaktiv", "Neuling", "Luecke"}
    fehlt = erwartet - namen_in_zeilen
    assert not fehlt, f"Spieler ohne Tabellenzeile: {fehlt} – Stufenname passt nicht zur Blockliste"

    # Und jede Zeile muss in genau einem Block stecken.
    bloecke = re.findall(r"<div class='tier-section' data-tier='([^']*)' data-anzahl='(\d+)'", seite)
    assert bloecke, "keine Stufen-Blöcke gefunden"
    assert sum(int(n) for _, n in bloecke) == len(zeilen), (
        f"Blocksummen {[(s, n) for s, n in bloecke]} passen nicht zu {len(zeilen)} Zeilen"
    )


def test_beitrittskrieg_allein_ist_nicht_bewertbar(seite, zeilen):
    """Wer nur im Beitrittskrieg dabei war, bekommt keinen Score-Stempel.

    Die Fixture-Spieler "Neuling" steht nur im jüngsten Krieg im Clan. Er
    konnte dort keine 16 Decks spielen, also ist jeder Score ein Artefakt des
    Eintrittszeitpunkts. Gemessen vor der Änderung: ein solcher Spieler, der
    beide verfügbaren Decks gespielt hatte, zog den Clan-Schnitt von 93,33 %
    auf 56,66 % und die Bewertung von STARK auf KRITISCH.
    """
    neuling = _zeile_von(zeilen, "Neuling")
    assert neuling, "Neuling fehlt in der Tabelle"
    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())
    assert "Noch nicht bewertbar" in text, "die Stufe fehlt auf der Seite"

    # Der Neuling steckt im Block "noch-nicht-bewertbar", nicht bei den Schwachen
    block = re.search(
        r"<div class='tier-section' data-tier='noch-nicht-bewertbar'.*?(?=<div class='tier-section'|\Z)",
        seite, re.S)
    assert block and 'data-name="Neuling"' in block.group(0), \
        "Neuling liegt nicht im Block 'noch nicht bewertbar'"


def test_clan_schnitt_laesst_unbewertbare_draussen():
    """Der Clan-Schnitt zählt nur Spieler mit mindestens einem wertbaren Krieg."""
    quelle = _master_quelle()
    assert "bewertbare_spieler = [p for p in aktive_spieler if p[\"score_bewertbar\"]]" in quelle
    assert "_n = len(bewertbare_spieler)" in quelle, "Clan-Schnitt teilt wieder durch alle"
    assert 'if _p["score_bewertbar"]:\n            _score_sum += _p["score"]' in quelle
    # Fame/Decks des laufenden Kriegs bleiben bewusst drin – die werden gepoolt.
    assert '_fame_sum  += _p["fame"]' in quelle


def test_unbewertbarer_score_landet_nicht_im_verlauf():
    """score_history.csv speist die Trend-Deltas – ein Artefakt wäre dort dauerhaft."""
    quelle = _master_quelle()
    assert "if is_weekly_run and score_bewertbar:" in quelle, \
        "der Wochenlauf schreibt wieder jeden Score in den Verlauf"


def test_keine_massnahme_ohne_wertbaren_krieg():
    """Auch ein Rückkehrer ohne wertbaren Krieg darf keine Verwarnung bekommen.

    Der Welpenschutz hängt an wars_in_history_window – ein Rückkehrer hat
    davon mehrere und wäre damit nicht geschützt, obwohl sein einziger Krieg
    im Clan der Rückkehrkrieg ist.
    """
    quelle = _master_quelle()
    assert 'if (not is_urlaub and score_bewertbar' in quelle, \
        "die Maßnahmen-Sperre prüft score_bewertbar nicht"


def test_befoerderung_blockiert_bei_verwarnung(zeilen):
    """Niemand darf gleichzeitig "BEFÖRDERN" und eine Verwarnung angezeigt bekommen."""
    quelle = _master_quelle()
    assert "ist_befoerderungsreif(aktueller_fame, strike_val, raw_role, _krieg_laeuft)" in quelle, \
        "das Badge nutzt nicht die gemeinsame Regel"
    assert 'aktueller_fame >= APP_CONFIG["PROMOTION_FAME_MIN"]' not in quelle, \
        "die alte Nur-Fame-Prüfung ist zurück"


def test_befoerderung_braucht_laufenden_krieg():
    """Ohne laufenden Krieg keine Empfehlung – die Fame stammt dann aus dem letzten.

    Die Prüfung muss an der FAME-SPALTE hängen, nicht an race_state_de. Das
    war vorher anders und enthielt zwei Fehler: das Kolosseum fiel raus, und
    die Phase kam aus einem zweiten API-Abruf, der dem Abruf für die Fame
    widersprechen kann.
    """
    quelle = _master_quelle()
    assert "_krieg_laeuft = (fame_spalte == LIVE_FAME_SPALTE)" in quelle, \
        "die Prüfung hängt nicht an der Fame-Spalte"
    # Über den AST, nicht über Text: der erklärende Kommentar direkt darüber
    # nennt die alte Zeile absichtlich, und ein Textabgleich würde darauf
    # anspringen statt auf echten Code.
    import ast
    for knoten in ast.walk(ast.parse(quelle)):
        if not isinstance(knoten, ast.Compare):
            continue
        namen = {n.id for n in ast.walk(knoten) if isinstance(n, ast.Name)}
        werte = [n.value for n in ast.walk(knoten)
                 if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        assert not ("race_state_de" in namen and werte == ["Clankrieg"]), \
            f"alte Phasenprüfung in Zeile {knoten.lineno} – sie lässt das Kolosseum aus"
    assert '"krieg_laeuft": _krieg_laeuft,' in quelle, \
        "der Kriegszustand wird nicht exportiert, die API kann ihn nicht lesen"


def test_kolosseum_zaehlt_als_laufender_krieg():
    """Im Kolosseum wird genauso Fame gesammelt – die Empfehlung muss kommen.

    Gemessen vor der Änderung: `race_state_de == "Clankrieg"` ließ das
    Kolosseum aus, während der Export die Live-Fame-Spalte dafür sehr wohl
    baute (`period_type in ("warDay", "colosseum")`). Die Fame war also
    korrekt und aktuell – nur die Prüfung erkannte die Phase nicht. Das
    Kolosseum läuft etwa jede vierte Woche, die Empfehlung fiel damit
    regelmäßig für eine ganze Woche aus, ohne dass etwas kaputt aussah.
    """
    for phase in _cfg.KAMPFTAG_ZUSTAENDE:
        zeile = _lauf_befoerderung(race_state=phase, stark_in_historie=True)
        assert "BEFÖRDERN" in zeile, \
            f"keine Empfehlung bei 2.800 Fame in der Phase {phase}"


def test_ohne_live_daten_keine_empfehlung():
    """Fehlt die Live-Spalte, ist die Fame die des Vorkriegs – dann kein Badge.

    Der Lauf holt `currentriverrace` an ZWEI Stellen: einmal für die
    Live-Fame-Spalte, einmal für die Phase. Fällt der erste Abruf aus
    (Timeout, 503) und der zweite nicht, gibt es keine Live-Spalte, aber
    einen gemeldeten Kampftag. `fame_spalte` rutscht dann auf den letzten
    abgeschlossenen Krieg – dessen Fame galt als aktuelle Leistung.

    Beide Ausfälle werden nur geloggt, nichts bricht ab. Deshalb wird hier
    der Kampftag absichtlich MIT einer historischen Spalte kombiniert.
    """
    ohne_live = _lauf_befoerderung(race_state="Clankrieg", stark_in_historie=True,
                                   fame_spalte=f"s_{ABGESCHLOSSEN[0]}_fame")
    assert "BEFÖRDERN" not in ohne_live, \
        "Empfehlung ohne Live-Daten – die Fame stammt aus dem letzten Krieg"

    mit_live = _lauf_befoerderung(race_state="Clankrieg", stark_in_historie=True,
                                  fame_spalte=_cfg.LIVE_FAME_SPALTE)
    assert "BEFÖRDERN" in mit_live, \
        "Gegenprobe: mit Live-Daten muss die Empfehlung stehen"


def test_kampfphasen_stehen_nur_in_der_config():
    """Die Phasenprüfung darf nicht wieder an mehreren Stellen stehen.

    Der Fehler entstand genau so: `ist_kampftag` prüfte auf beide Phasen,
    `_krieg_laeuft` auf eine – dieselbe Frage, zwei Antworten.
    """
    quelle = _master_quelle()
    assert '("Clankrieg", "Colosseum")' not in quelle, \
        "Kampftag-Zustände wieder im Code statt in KAMPFTAG_ZUSTAENDE"
    assert '("warDay", "colosseum")' not in quelle, \
        "periodType-Werte wieder im Code statt in KAMPF_PERIOD_TYPES"
    # Der Live-Schlüssel steht in config.LIVE_RACE_ID – im Code nur noch
    # als erklärender Kommentar, nie als Vergleichswert.
    import ast
    for knoten in ast.walk(ast.parse(quelle)):
        if isinstance(knoten, ast.Compare):
            werte = [n.value for n in ast.walk(knoten)
                     if isinstance(n, ast.Constant) and isinstance(n.value, str)]
            assert "zzzcurrent" not in werte, \
                f"Vergleich gegen \"zzzcurrent\" in Zeile {knoten.lineno} statt LIVE_RACE_ID"


def _lauf_befoerderung(race_state="Clankrieg", strikes=None, stark_in_historie=False,
                       fame_spalte=None):
    """Rendert einen Lauf mit einem Mitglied, das 2.800 Fame im laufenden Krieg hat.

    `stark_in_historie=False` baut absichtlich eine schwache Historie: Sonst
    raeumt der Wochenlauf die Verwarnung wegen der guten Woche ab, und das
    Szenario "Verwarnung UND Beförderungsempfehlung" entsteht gar nicht.

    `fame_spalte` wird standardmaessig AUS DER PHASE abgeleitet, so wie es der
    echte Lauf tut: Die Live-Spalte entsteht nur an einem Kampftag. Wer beides
    entkoppelt setzt, baut einen Zustand, den es in echt nicht gibt - ausser
    dem einen, der geprueft werden muss: Kampftag ohne Live-Daten.
    """
    import pandas as pd

    os.environ.setdefault("SUPERCELL_API_TOKEN", "dummy")
    os.environ["ADMIN_PASSPHRASE"] = TESTPASSWORT
    kriege = {"zzzcurrent": _krieg(2800, 16)}
    for rid in ABGESCHLOSSEN:
        kriege[rid] = _krieg(2800, 16) if stark_in_historie else _krieg(100, 1)

    # An einem Kampftag baut der Export die Live-Spalte, sonst nicht.
    if fame_spalte is None:
        fame_spalte = (_cfg.LIVE_FAME_SPALTE if race_state in _cfg.KAMPFTAG_ZUSTAENDE
                       else f"s_{ABGESCHLOSSEN[0]}_fame")
    _spalte = fame_spalte

    _gesichert = zustand_sichern()
    alter_pfad = os.getcwd()
    os.chdir(REPO)
    try:
        mg = _mg()
        html, *_ = mg.generate_html_report(
            df_active=pd.DataFrame([_zeile("#STR", "Kandidat", "member", kriege)]),
            df_history=pd.DataFrame(columns=["player_name", "score", "date", "trophies"]),
            fame_spalte=_spalte, heute_datum="23.08.2026, 12:00 Uhr",
            header_img_src="data:image/gif;base64,R0lGODlhAQABAAAAACw=", radar_clans=[],
            records={"donations": {"name": "B", "val": 1}, "delta": {"name": "B", "val": 1.0},
                     "trophies": {"name": "B", "val": 1}},
            strikes_data={"players": strikes or {}, "last_strike_week": 0,
                          "demoted_this_week": [], "kicked_this_week": []},
            race_state_de=race_state, raw_mahnwache=[], top_decks_data={"decks": {}},
            opponent_decks={}, warlog_data={}, echte_neulinge=[], rueckkehrer=[],
            warn_rueckkehrer=[], kicked_players={}, is_weekly_run=True, player_profiles={})
    finally:
        os.chdir(alter_pfad)
        zustand_zurueck(_gesichert)

    zeile = [z for z in re.findall(r"<tr class='player-row'.*?</tr>", html, re.S)
             if 'data-name="Kandidat"' in z]
    assert zeile, "Kandidat fehlt in der Tabelle"
    return zeile[0]


def test_verwarnung_und_befoerderung_schliessen_sich_aus():
    """Niemand bekommt gleichzeitig "BEFÖRDERN" und eine aktive Verwarnung.

    Gemessen vor der Änderung: ein Mitglied mit 2.800 Fame und einer
    Verwarnung trug das Badge. Die Seite prüfte nur die Fame, die API
    zusätzlich Verwarnung und Spenden – dieselbe Person war dort
    befoerderungsreif und hier nicht.
    """
    # Strikes sind nach Spieler-TAG geschluesselt, nicht nach Namen.
    mit_warnung = _lauf_befoerderung(strikes={"#STR": 2})
    assert "BEFÖRDERN" not in mit_warnung, \
        "Badge trotz aktiver Verwarnung"

    ohne_warnung = _lauf_befoerderung(strikes={}, stark_in_historie=True)
    assert "BEFÖRDERN" in ohne_warnung, \
        "ohne Verwarnung muss die Empfehlung erscheinen – sonst prüft der Test nichts"


def test_keine_befoerderung_am_trainingstag():
    """Ohne laufenden Krieg stammt die Fame aus dem vergangenen Krieg."""
    im_krieg = _lauf_befoerderung(race_state="Clankrieg", stark_in_historie=True)
    assert "BEFÖRDERN" in im_krieg, "Gegenprobe: im Krieg muss das Badge stehen"

    am_trainingstag = _lauf_befoerderung(race_state="Trainingstag", stark_in_historie=True)
    assert "BEFÖRDERN" not in am_trainingstag, \
        "Badge am Trainingstag – die Fame ist dort die des letzten Krieges"


def test_seite_nennt_die_beiden_befoerderungsbedingungen(seite):
    """Der Regeltext muss die geltende Beförderungsregel beschreiben.

    Er stand bis 12/2026 auf "Dieser Score ist die Grundlage für Verwarnungen
    und Beförderungen" – obwohl der Score seit 08/2026 keine Rolle mehr spielt
    und die Fame im laufenden Krieg entscheidet. Nichts war kaputt, nur falsch.
    """
    from config import PROMOTION_FAME_MIN

    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())

    assert "Grundlage für Verwarnungen und Beförderungen" not in text, \
        "der Text nennt den Score wieder als Beförderungsgrundlage"
    assert str(PROMOTION_FAME_MIN) in text, "die Fame-Schwelle fehlt im Text"
    assert re.search(r"Beförderung.{0,200}laufenden", text, re.S), \
        "der Text sagt nicht, dass der laufende Krieg zählt"
    assert re.search(r"Beförderung.{0,250}Verwarnung", text, re.S), \
        "der Text nennt die Verwarnung nicht als Hinderungsgrund"


def test_zz_stichtag_bleibt_unveraendert():
    """Läuft als letzter Test der Datei: beweist, dass kein Vorgänger config verändert hat.

    Ohne die autouse-Fixture karenz_unberuehrt schlägt dieser Test fehl –
    nachgeprüft. Ein Test, der "2099-12-31" setzt und nicht zurücksetzt, hätte
    jede folgende Prüfung auf Verwarnungen entschärft, ohne selbst zu scheitern.
    """
    assert _cfg.STRIKES_AUSGESETZT_BIS == "2026-10-20", \
        f"Stichtag aus einem anderen Test übrig geblieben: {_cfg.STRIKES_AUSGESETZT_BIS!r}"


def test_streak_legende_beschreibt_die_geltende_regel(seite):
    """Die Legende erklärte "Mehrere Wochen 100% Score" – das gab es nie.

    Score 100 ist unerreichbar (Höchstwert über 278 Verlaufseinträge: 94,67),
    und die Regel lautet seit 12/2026: alle 16 Decks in jedem gewerteten Krieg,
    mindestens STREAK_MIN_KRIEGE davon. Die Legende blieb bei der entfernten
    Bedingung stehen.
    """
    from config import STREAK_MIN_KRIEGE

    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())
    assert "100% Score" not in text, "die Legende nennt wieder das unerreichbare Score-Kriterium"
    streak_stelle = re.search(r"Streak:?\s*(.{0,80})", text)
    assert streak_stelle, "keine Streak-Legende gefunden"
    erklaerung = streak_stelle.group(1)
    assert str(STREAK_MIN_KRIEGE) in erklaerung, f"Mindestzahl fehlt: {erklaerung!r}"
    assert "Decks" in erklaerung, f"Decks als Grundlage fehlen: {erklaerung!r}"


def test_qualitaetsschwellen_stehen_nur_in_der_config():
    """162 / 130 / 185 standen als nackte Zahlen im Code und viermal im Text."""
    quelle = _master_quelle()
    assert "_fpd >= 162" not in quelle, "die Verteilungsampel ist wieder hart verdrahtet"
    assert "_fpd >= QUALITAET_SPIELER_GUT" in quelle
    assert "_fpd >= QUALITAET_SPIELER_SOLIDE" in quelle
    # Und im Seitentext darf keine dieser Zahlen mehr literal stehen.
    for zahl in ("≥ 162", "&lt; 130", "&lt;130", "<b>185+</b>", "(130–161)"):
        assert zahl not in quelle, f"{zahl!r} steht wieder als Zahl im Seitentext"


def test_zwei_zeichen_fuer_zwei_bedeutungen(seite):
    """🌱 ist der Welpenschutz, ⏳ die Stufe "Noch nicht bewertbar".

    Beides hieß kurzzeitig 🌱 – sie überlappen aber nicht: ein Rückkehrer
    bekommt die Stufe, aber keinen Welpenschutz.
    """
    quelle = _master_quelle()
    assert '"⏳ " + t("Noch nicht bewertbar"' in quelle
    assert '"🌱 " + t("Noch nicht bewertbar"' not in quelle, "🌱 bedeutet wieder zweierlei"
    # Der Welpenschutz behält sein Zeichen.
    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())
    assert re.search(r"🌱.{0,40}Welpenschutz|Welpenschutz.{0,40}🌱", text), \
        "der Welpenschutz hat sein Zeichen verloren"


def test_karenzzeit_regel_steht_nur_an_einer_stelle():
    """Batch und API müssen dieselbe Karenzzeit-Funktion benutzen."""
    import ast

    quelle = _master_quelle()
    assert "def karenzzeit_aktiv" not in quelle, \
        "der Batch hat wieder eine eigene Karenzzeit-Funktion"
    # Ueber den Syntaxbaum, damit die Schreibweise des Imports (einzeilig oder
    # in Klammern) den Test nicht bricht - genau das ist mir hier passiert.
    importiert = {
        alias.name
        for knoten in ast.walk(ast.parse(quelle))
        if isinstance(knoten, ast.ImportFrom) and knoten.module == "app.verwarnung"
        for alias in knoten.names
    }
    assert "karenzzeit_aktiv" in importiert, \
        f"karenzzeit_aktiv kommt nicht aus app.verwarnung (importiert: {importiert})"


def test_punkte_skala_ist_in_zelle_und_ampel_dieselbe():
    """Zellfarbe nahm BADGE_STARK_FAME (185), die Ampel darunter 162.

    162–184 Punkte ergaben eine gelbe Zelle und direkt darunter einen grünen
    Punkt – derselbe Spieler, dieselbe Zeile, dieselbe Größe. Der Rückfall
    `.get("BADGE_STARK_FAME", 162)` bestritt obendrein die Konstante.
    """
    quelle = _master_quelle()
    assert 'APP_CONFIG.get("BADGE_STARK_FAME"' not in quelle, \
        "der lügende Rückfallwert ist zurück"
    assert "fpd >= QUALITAET_SPIELER_GUT" in quelle
    assert "fpd >= QUALITAET_SPIELER_SOLIDE" in quelle
    # BADGE_STARK_FAME bleibt für den Clan-Wert und das Abzeichen zuständig.
    assert 'APP_CONFIG["BADGE_STARK_FAME"]' in quelle


def test_deckquote_hat_eine_gelbgrenze():
    """Trend-Punkte nahmen 0.50, die Deck-Spalte 0.70 – gleiche Größe."""
    quelle = _master_quelle()
    assert "ratio >= 0.90" not in quelle and "ratio >= 0.50" not in quelle, \
        "die Trend-Punkte rechnen wieder mit eigenen Zahlen"
    assert "ratio >= DECK_QUOTE_GUT" in quelle
    assert "ratio >= DECK_QUOTE_SOLIDE" in quelle
    assert "deck_vollst >= DECK_QUOTE_GUT" in quelle
    assert "deck_vollst >= DECK_QUOTE_SOLIDE" in quelle


def test_punkt_legende_nennt_grundlage_und_grenzen(seite):
    """Die Legende sagte nicht, was die Punkte messen, und nannte keine Grenzen."""
    from config import DECK_QUOTE_GUT, DECK_QUOTE_SOLIDE

    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())
    stelle = re.search(r"Ampel-Punkte(.{0,400})", text)
    assert stelle, "Punkt-Legende nicht gefunden"
    erklaerung = stelle.group(1)
    assert "Deck-Nutzung" in erklaerung, f"Grundlage fehlt: {erklaerung[:160]!r}"
    assert f"{DECK_QUOTE_GUT:.0%}" in erklaerung, "obere Grenze fehlt"
    assert f"{DECK_QUOTE_SOLIDE:.0%}" in erklaerung, "untere Grenze fehlt"
    assert "steht für eine Woche" not in erklaerung, \
        "ein Punkt ist ein Krieg, nicht eine Woche"


def test_regeltext_nennt_den_tatsaechlichen_ausloeser(seite):
    """Die Seite sagte "0 von 4 Decks", der Code prüft den Score.

    Gemessen (16 mögliche Decks, gute Qualität): 8 Decks → Score 54, 7 Decks
    → 49. Die Maßnahme greift also bei rund der Hälfte der Decks, nicht erst
    bei null. Und Mitglieder haben keine Degradierungsstufe – das stand
    nirgends.
    """
    from config import STRIKE_THRESHOLD

    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "", seite, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())
    assert "0 von 4 Decks), muss mit sofortiger" not in text, \
        "der Text nennt wieder nur den Null-Deck-Fall"
    stelle = re.search(r"Maßgeblich ist danach der Score(.{0,400})", text)
    assert stelle, "der neue Regeltext fehlt"
    regel = stelle.group(1)
    assert str(STRIKE_THRESHOLD) in regel, f"die Grenze fehlt: {regel[:140]!r}"
    assert "Mitglieder" in regel and "Verabschiedungsliste" in regel, \
        "der Unterschied zwischen Rang und Mitglied fehlt"


def test_massnahme_laeuft_ueber_die_gemeinsame_regel():
    """Der Batch darf die Rolle nicht selbst gegen eine Liste prüfen."""
    quelle = _master_quelle()
    assert 'raw_role in ["leader", "coleader", "elder"]' not in quelle, \
        "der Batch entscheidet wieder selbst über Degradierung vs. Rauswurf"
    assert "massnahme_fuer(" in quelle
    assert "from app.verwarnung import" in quelle


# ── Maßnahmen-Empfehlung: Gegenstück zur Beförderungsempfehlung ────────────


# ── Maßnahmen-Empfehlung: Gegenstück zur Beförderungsempfehlung ────────────


@pytest.fixture(scope="module")
def leitung(seite):
    """Der entschlüsselte Leitungsbereich."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    blob = json.loads(re.search(r"var ADMIN_BLOB = (\{.*?\});", seite, re.S)
                      .group(1).replace("<\\/", "</"))
    key = hashlib.pbkdf2_hmac("sha256", TESTPASSWORT.encode(),
                              base64.b64decode(blob["salt"]), blob["iter"], dklen=32)
    return AESGCM(key).decrypt(base64.b64decode(blob["iv"]),
                               base64.b64decode(blob["data"]), None).decode("utf-8")


@pytest.fixture(scope="module")
def massnahmen_karte(leitung):
    """Nur die Maßnahmen-Karte als Klartext – der Leitungsbereich enthält auch
    Chat-Vorschläge, in denen Spielernamen vorkommen."""
    treffer = re.search(r'<div class="card massnahmen".*?</div>', leitung, re.S)
    assert treffer, "Maßnahmen-Karte nicht im Leitungsbereich"
    # Nur die deutsche Fassung: t() rendert beide Sprachen nebeneinander, und
    # im getagten Text stehen sie dann direkt hintereinander ("unter below").
    nur_de = re.sub(r"<span class=['\"]i18n-en['\"]>.*?</span>", "",
                    treffer.group(0), flags=re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", nur_de).split())


def test_massnahmen_empfehlung_existiert(leitung):
    """Es gab nur die positive Richtung als Empfehlung.

    "➔ BEFÖRDERN" steht öffentlich an der Rolle; auf der anderen Seite entstand
    ein Text erst, nachdem der Wochenlauf die Maßnahme schon gebucht hatte.
    Wer darauf zulief, stand nirgends.
    """
    assert "Maßnahmen-Empfehlung" in leitung


def test_massnahmen_empfehlung_nennt_den_faelligen_spieler(massnahmen_karte):
    """"Dauerinaktiv" ist Mitglied, 6 Kriege im Clan, einmal gespielt."""
    stelle = re.search(r"Jetzt fällig.{0,600}", massnahmen_karte)
    assert stelle, f"kein Abschnitt 'Jetzt fällig': {massnahmen_karte[:300]!r}"
    assert "Dauerinaktiv" in stelle.group(0)
    assert "Verabschiedung" in stelle.group(0), "die Folge wird nicht genannt"


def test_massnahmen_empfehlung_nennt_die_fehlenden_decks(massnahmen_karte):
    """Das Gegenstück zu `missing_fame`: eine Zahl, die man sagen kann."""
    from config import STRIKE_THRESHOLD

    stelle = re.search(r"Dauerinaktiv.{0,200}", massnahmen_karte)
    assert stelle, "Spieler nicht in der Empfehlung"
    zeile = stelle.group(0)
    assert re.search(r"\d+ Decks fehlen", zeile), f"keine Deckzahl genannt: {zeile!r}"
    # Sprachunabhängig: der t()-Helfer rendert beide Sprachen nebeneinander,
    # "unter" und "below" stehen also direkt hintereinander.
    assert re.search(rf"[\d.]+ unter {STRIKE_THRESHOLD}", zeile), \
        f"der Abstand zur Grenze fehlt: {zeile!r}"


def test_massnahmen_empfehlung_nennt_den_schutz(massnahmen_karte):
    """Eine Empfehlung, die jemanden weglässt, muss den Grund nennen.

    "Neuling" ist erst einen Krieg dabei. Ohne die Begründung sieht das
    Fehlen in der Liste wie ein Fehler aus.
    """
    if "Geschützt" not in massnahmen_karte:
        # Der Neuling kann auch über der Grenze liegen – dann ist der Abschnitt
        # zu Recht leer. Dann darf er aber auch nicht als fällig auftauchen.
        faellig = re.search(r"Jetzt fällig.{0,600}", massnahmen_karte)
        assert not faellig or "Neuling" not in faellig.group(0)
        return
    stelle = re.search(r"Geschützt.{0,400}", massnahmen_karte)
    assert "Welpenschutz" in stelle.group(0) or "Urlaub" in stelle.group(0), \
        f"kein Schutzgrund genannt: {stelle.group(0)!r}"


def test_massnahmen_empfehlung_steht_nicht_in_der_oeffentlichen_seite(seite):
    """CLAUDE.md Regel 15: Mängel neben dem Namen bleiben nicht öffentlich.

    Die Beförderung darf öffentlich stehen – sie ist ein Lob. Eine
    Verabschiedungs- oder Degradierungsempfehlung ist das Gegenteil.
    """
    oeffentlich = re.sub(r"var ADMIN_BLOB = \{.*?\};", "", seite, flags=re.S)
    for verraeter in ("Maßnahmen-Empfehlung", "Jetzt fällig",
                      "Decks fehlen bis zur Grenze", "Knapp über der Grenze"):
        assert verraeter not in oeffentlich, \
            f"{verraeter!r} steht im Klartext in der öffentlichen Seite"


def test_massnahmen_empfehlung_benutzt_die_gemeinsame_regel():
    """Empfehlung und Wochenlauf dürfen nicht wieder auseinanderlaufen."""
    import ast

    quelle = _master_quelle()
    importiert = {
        alias.name
        for knoten in ast.walk(ast.parse(quelle))
        if isinstance(knoten, ast.ImportFrom) and knoten.module == "app.verwarnung"
        for alias in knoten.names
    }
    assert "massnahmen_details" in importiert
    # Keine eigene Score-Grenze in der Karte.
    assert "massnahmen_card_html" in quelle
    karte = quelle[quelle.index("_faellig, _vorwarnung, _geschuetzt"):
                   quelle.index("massnahmen_card_html = f")]
    assert "STRIKE_THRESHOLD" not in karte, \
        "die Karte vergleicht wieder selbst gegen die Grenze"


def test_namen_in_der_empfehlung_sind_escaped(leitung):
    """Der Einschleusungs-Name darf auch im Leitungsbereich kein HTML werden."""
    assert "<img src=x onerror=alert(1)>" not in leitung, \
        "ungeescapter Spielername im Leitungsbereich"


def test_leitungstexte_landen_nicht_im_lauf_log():
    """Der Actions-Log eines öffentlichen Repos ist öffentlich lesbar.

    Der Wochenlauf druckte `mail_chat_text` komplett – darin stehen die
    Verabschiedungs- und Degradierungsnachrichten mit Spielernamen
    ("👋 Verabschiedung: Name. Grund: über längere Zeit zu wenig
    Kriegsaktivität"). Derselbe Inhalt, der in der Seite verschlüsselt wird,
    lief am Verschlüsseln vorbei in den Log.
    """
    import ast

    quelle = _master_quelle()
    verdaechtig = []
    for knoten in ast.walk(ast.parse(quelle)):
        if not (isinstance(knoten, ast.Call) and isinstance(knoten.func, ast.Name)
                and knoten.func.id == "print"):
            continue
        namen = {n.id for n in ast.walk(knoten) if isinstance(n, ast.Name)}
        for heikel in ("mail_chat_text", "chat_blocks", "admin_inner_html",
                       "massnahmen_card_html", "top_leecher_html"):
            if heikel in namen:
                verdaechtig.append(f"{heikel} in print() Zeile {knoten.lineno}")
    assert not verdaechtig, "Leitungsinhalt wird in den Log gedruckt: " + ", ".join(verdaechtig)


# ── Teilnahme-Bilanz ──────────────────────────────────────────────────────

def _bilanz(tage, t_fn=lambda de, en: de, krieg_laeuft=True, heute=None):
    """Rendert die Teilnahme-Karte aus gestellten Tageswerten.

    `heute` ist der laufende Kriegstag. Ohne Angabe der zuletzt erfasste –
    so sehen die Tests den Normalfall, in dem der Radar-Abruf geklappt hat.
    """
    if heute is None:
        heute = max(tage) if tage else "2026-12-13"
    return _mg().baue_teilnahme_html(
        {"rennen": "2026-12-10", "tage": tage}, t_fn, krieg_laeuft, heute)


def _nur_text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


_TAG_1 = {
    "#G": {"name": "GERMANY", "decks": 140, "moeglich": 188, "medaillen": 21325},
    "#Y9YQC8UG": {"name": "Hamburg", "decks": 100, "moeglich": 200, "medaillen": 17350},
}
_TAG_2 = {
    "#G": {"name": "GERMANY", "decks": 150, "moeglich": 188, "medaillen": 22000},
    "#Y9YQC8UG": {"name": "Hamburg", "decks": 90, "moeglich": 200, "medaillen": 16000},
}


def test_bilanz_summiert_ueber_die_kriegstage():
    """Tag 2 wird zu Tag 1 addiert – das ist der Zweck der Karte.

    Die Radar-Spalte `decks_used` ist nur `decksUsedToday`. Ohne die Ablage
    je Kriegstag gäbe es keinen Verlauf, sondern immer nur den heutigen Tag.
    """
    txt = _nur_text(_bilanz({"2026-12-11": _TAG_1, "2026-12-12": _TAG_2}))
    assert "290 / 376" in txt, f"GERMANY nicht aufsummiert: {txt}"
    assert "190 / 400" in txt, f"Hamburg nicht aufsummiert: {txt}"
    assert "Kriegstag 2, 3 von 4" in txt

    ein_tag = _nur_text(_bilanz({"2026-12-11": _TAG_1}))
    assert "140 / 188" in ein_tag and "Kriegstag 2 von 4" in ein_tag


def test_bilanz_sortiert_nach_decks_und_sagt_es():
    """Nach Decks sortiert – und der Hinweis darauf muss dastehen.

    Der Radar darüber sortiert nach Medaillen. Ohne den Hinweis liest sich
    unser Platz in dieser Karte wie ein Platz im Rennen.
    """
    tage = {"2026-12-11": {
        "#A": {"name": "Wenig", "decks": 50, "moeglich": 200, "medaillen": 30000},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 150, "moeglich": 200, "medaillen": 10000},
    }}
    html = _bilanz(tage)
    assert html.index("Hamburg") < html.index("Wenig"), \
        "nicht nach gespielten Decks sortiert"
    assert "sortiert nach gespielten Decks" in _nur_text(html)


def test_bilanz_zeigt_quote_und_absolute_zahl():
    """Beides, denn die Quote allein widerlegt die Aussage der Karte.

    Gemessen am Rennen vom 13.12.2026: gespielte Decks korrelieren mit +0,95
    zu den Medaillen, die Quote in Prozent nur mit +0,47 – ein kleiner Clan
    kann 64 % spielen und Letzter sein, weil 64 % von 152 weniger sind als
    50 % von 200.
    """
    txt = _nur_text(_bilanz({"2026-12-11": _TAG_1}))
    assert "100 / 200" in txt, "absolute Deckzahl fehlt"
    assert "(50%)" in txt, "Quote fehlt"


def test_bilanz_fazit_wird_gerechnet_nicht_behauptet():
    """Spielt der Clan vor uns weniger Decks, muss genau das dastehen.

    Die Karte soll belegen, dass Mitkämpfen entscheidet. Ein Schlusssatz,
    der das behauptet, während die Tabelle daneben das Gegenteil zeigt,
    entwertet die ganze Karte.
    """
    mehr = _nur_text(_bilanz({"2026-12-11": _TAG_1}))
    assert "40 Decks mehr" in mehr, f"Vorsprung nicht benannt: {mehr}"

    # Wir spielen mehr und liegen trotzdem zurück.
    tage = {"2026-12-11": {
        "#G": {"name": "GERMANY", "decks": 80, "moeglich": 188, "medaillen": 21325},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 100, "moeglich": 200, "medaillen": 17350},
    }}
    txt = _nur_text(_bilanz(tage))
    assert "20 Decks mehr" in txt and "entscheiden die Siege" in txt, \
        f"behauptet mehr Decks, obwohl wir mehr gespielt haben: {txt}"

    # An der Spitze gibt es keinen Clan über uns.
    tage = {"2026-12-11": {
        "#G": {"name": "GERMANY", "decks": 80, "moeglich": 188, "medaillen": 100},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 100, "moeglich": 200, "medaillen": 99999},
    }}
    assert "die meisten Medaillen" in _nur_text(_bilanz(tage))


def test_bilanz_ohne_daten_zeigt_nichts():
    """Kein Kriegstag erfasst – dann keine leere Karte mit Nullen."""
    assert _bilanz({}) == ""
    assert _mg().baue_teilnahme_html({}, lambda de, en: de) == ""


def test_kriegstag_beginnt_um_zehn_uhr_utc():
    """Der Kriegstag läuft 10:00 bis 10:00 UTC, nicht von Mitternacht an.

    Mit einem Kalenderdatum stünde ein laufender Kriegstag auf zwei Zeilen,
    und die Summe "von wie vielen möglich" wäre doppelt so groß wie die
    Wirklichkeit. Dieselbe Grenze benutzt is_clan_war_period().
    """
    from datetime import datetime, timezone
    mg = _mg()
    vor = mg.kriegstag_schluessel(datetime(2026, 12, 11, 9, 59, tzinfo=timezone.utc))
    nach = mg.kriegstag_schluessel(datetime(2026, 12, 11, 10, 1, tzinfo=timezone.utc))
    nachts = mg.kriegstag_schluessel(datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc))
    assert vor == "2026-12-10", vor
    assert nach == "2026-12-11", nach
    assert nachts == nach, "die Nacht gehört noch zum laufenden Kriegstag"


def test_neues_rennen_faengt_bei_null_an():
    """Donnerstag startet ein neues Rennen – die alten Tage dürfen nicht mitzählen."""
    mg = _mg()
    for tag in ("2026-12-10", "2026-12-11", "2026-12-13", "2026-12-14"):
        assert mg.rennen_schluessel(tag) == "2026-12-10", tag
    assert mg.rennen_schluessel("2026-12-17") == "2026-12-17", "neuer Donnerstag"

    alt = {"rennen": "2026-12-10", "tage": {"2026-12-11": _TAG_1}}
    clans = [{"tag": "#G", "name": "GERMANY", "decks_used": 10,
              "max_decks": 188, "medals_tag": 500}]
    neu = mg.merke_kriegstag(alt, "2026-12-17", clans)
    assert list(neu["tage"]) == ["2026-12-17"], "altes Rennen nicht verworfen"
    assert neu["rennen"] == "2026-12-17"


def test_tageswert_wird_nicht_kleingerechnet():
    """Ein verspäteter Lauf darf einen vollen Tag nicht zurücksetzen.

    decksUsedToday wächst innerhalb eines Tages nur. Liefe nach dem
    Tageswechsel noch ein Lauf mit dem alten Schlüssel, würde eine Zuweisung
    den fertigen Tag auf einen kleineren Wert ziehen.
    """
    mg = _mg()
    daten = {"rennen": "2026-12-10", "tage": {}}
    daten = mg.merke_kriegstag(daten, "2026-12-11", [
        {"tag": "#G", "name": "GERMANY", "decks_used": 140, "max_decks": 188, "medals_tag": 21325}])
    daten = mg.merke_kriegstag(daten, "2026-12-11", [
        {"tag": "#G", "name": "GERMANY", "decks_used": 3, "max_decks": 188, "medals_tag": 100}])
    assert daten["tage"]["2026-12-11"]["#G"]["decks"] == 140
    assert daten["tage"]["2026-12-11"]["#G"]["medaillen"] == 21325


def test_bilanz_escaped_clannamen():
    """Clannamen kommen von fremden Clans – sie dürfen kein HTML werden."""
    tage = {"2026-12-11": {
        "#X": {"name": "<img src=x onerror=alert(1)>", "decks": 10,
               "moeglich": 100, "medaillen": 50}}}
    html = _bilanz(tage)
    # Entscheidend ist, dass kein TAG entsteht. html.escape entfernt das Wort
    # "onerror" nicht – als Text ist es harmlos, nur die Klammern zählen.
    assert "<img" not in html, "unescapter Tag im HTML"
    assert "&lt;img src=x onerror=alert(1)&gt;" in html, "Name nicht escaped"


# ── Effizienz-Spalte im Radar ─────────────────────────────────────────────

def test_effizienz_ueberlebt_den_zehn_uhr_reset():
    """Nach dem periodPoints-Reset um 10:00 UTC muss die Spalte weiterzählen.

    Gemessen am 13.12.2026: vier von fünf Clans zeigten 0, richtig wären
    152 bis 174 Medaillen pro Deck gewesen. Ursache: periodPoints setzt um
    10:00 UTC zurück, die Tagesbasis wurde aber um Mitternacht UTC gesetzt.
    Nach dem Reset war periodPoints kleiner als die Basis, max(0, …) ergab
    0 — fast den ganzen echten Kriegstag lang.
    """
    mg = _mg()
    # Cache aus dem vorherigen Kriegstag, Basis aus der Nacht.
    alt = {"date": "2026-12-10", "baseline": 15000}
    for punkte in (0, 5000, 17350):
        heute, _ = mg.tages_medaillen("warDay", punkte, alt, "2026-12-11")
        assert heute == punkte, \
            f"periodPoints {punkte} wird zu {heute} verrechnet statt direkt genommen"


def test_effizienz_rechnet_im_regulaeren_krieg_nichts_ab():
    """periodPoints IST der Tageswert – die Subtraktion war überflüssig.

    Zähler und Nenner der Spalte müssen denselben Zeitraum haben:
    decks_used ist decksUsedToday, also muss der Zähler der Kriegstag sein.
    """
    mg = _mg()
    for cache in ({}, {"date": "2026-12-11", "baseline": 9000},
                  {"date": "2026-12-10", "baseline": 99999}):
        heute, _ = mg.tages_medaillen("warDay", 17350, cache, "2026-12-11")
        assert heute == 17350, f"abgezogen trotz Tageswert (Cache {cache})"


def test_effizienz_im_kolosseum_braucht_die_tagesbasis():
    """Dort ist medals die Fame seit Kolosseumsstart, nicht des Tages.

    Ohne Tagesbasis wüchse der Zähler über die Tage, während der Nenner
    (decksUsedToday) täglich zurücksetzt — die Spalte zeigte dann eine von
    Tag zu Tag steigende Zahl, die keine Tagesleistung ist.
    """
    mg = _mg()
    erst, cache = mg.tages_medaillen("colosseum", 40000, {}, "2026-12-11")
    assert erst is None, "erster Lauf erfindet eine Tagesleistung"
    assert cache == {"date": "2026-12-11", "baseline": 40000}

    spaeter, _ = mg.tages_medaillen("colosseum", 46000, cache, "2026-12-11")
    assert spaeter == 6000, f"Tagesdelta falsch: {spaeter}"

    # Neuer Kriegstag: Basis neu setzen, nicht die alte weiterbenutzen.
    neu, cache2 = mg.tages_medaillen("colosseum", 46000, cache, "2026-12-12")
    assert neu is None and cache2["baseline"] == 46000


def test_effizienz_basis_haengt_am_kriegstag_nicht_am_datum():
    """Die Basis darf nicht um Mitternacht UTC wechseln.

    Zwischen 00:00 und 10:00 UTC hat sich das Kalenderdatum gedreht, der
    Kriegstag aber nicht. Ein Wechsel dort würde den laufenden Kriegstag
    mitten im Rennen auf null zurücksetzen.
    """
    quelle = _master_quelle()
    assert "today_str = kriegstag_schluessel()" in quelle, \
        "die Tagesbasis hängt wieder am Kalenderdatum"
    assert 'today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")' not in quelle, \
        "die alte Mitternachts-Basis ist zurück"


def test_bilanz_nennt_den_echten_kriegstag():
    """Nicht die Zahl der gespeicherten Tage, sondern den Tag des Rennens.

    Am 13.12.2026 stand "Kriegstag 1 bis 1" auf der Seite, obwohl das
    Rennen am 10.12. begonnen hatte und Sonntag der VIERTE Kriegstag war.
    Eine Beschriftung, die den falschen Tag nennt, ist schlimmer als keine:
    sie sieht richtig aus.
    """
    mg = _mg()
    for tag, nr in [("2026-12-10", 1), ("2026-12-11", 2),
                    ("2026-12-12", 3), ("2026-12-13", 4)]:
        assert mg.kriegstag_nummer(tag) == nr, tag

    nur_sonntag = {"2026-12-13": {"#Y9YQC8UG": {"name": "Hamburg", "decks": 83,
                                                "moeglich": 196, "medaillen": 13550}}}
    txt = _nur_text(_bilanz(nur_sonntag))
    assert "Kriegstag 4 von 4" in txt, txt[:200]
    assert "Frühere Kriegstage wurden noch nicht erfasst" in txt, \
        "die Lücke wird verschwiegen"


def test_bilanz_benennt_luecken():
    """Fehlt ein Tag in der Mitte, darf die Karte keine Reihe vortäuschen."""
    luecke = {t: {"#Y9YQC8UG": {"name": "Hamburg", "decks": 50,
                                "moeglich": 50, "medaillen": 9000}}
              for t in ("2026-12-11", "2026-12-13")}
    txt = _nur_text(_bilanz(luecke))
    assert "Kriegstag 2, 4 von 4" in txt, txt[:200]

    voll = {f"2026-12-1{i}": {"#Y9YQC8UG": {"name": "Hamburg", "decks": 50,
                                            "moeglich": 50, "medaillen": 9000}}
            for i in range(0, 4)}
    voll_txt = _nur_text(_bilanz(voll))
    assert "Kriegstag 1 bis 4 von 4" in voll_txt
    assert "noch nicht erfasst" not in voll_txt, "Hinweis ohne Lücke"


def test_nur_kampftage_werden_abgelegt():
    """An einem Trainingstag läuft dieselbe Schleife – er darf nicht hinein.

    Ohne die Bedingung wäre der Trainingstag als fünfter Kriegstag in der
    Bilanz gelandet.
    """
    quelle = _master_quelle()
    assert "if radar_clans and period_type in KAMPF_PERIOD_TYPES:" in quelle, \
        "die Ablage prüft die Kriegsphase nicht"


def test_fazit_ohne_medaillen_behauptet_keine_platzierung():
    """Im Kolosseum stand für alle Clans 0 – dann gibt es keine Rangfolge.

    Das Fazit sortierte trotzdem danach und meldete den Clan mit den
    meisten Decks als Führenden, auch wenn er in Wahrheit Letzter war.
    """
    nullen = {"2026-12-13": {
        "#G": {"name": "GERMANY", "decks": 180, "moeglich": 188, "medaillen": 0},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 190, "moeglich": 200, "medaillen": 0}}}
    txt = _nur_text(_bilanz(nullen))
    assert "meisten Medaillen" not in txt, "Führung aus lauter Nullen behauptet"
    assert "liegt vor uns" not in txt, "Platzierung aus lauter Nullen behauptet"
    # Die Tabelle selbst bleibt sichtbar – nur die Platzierung fehlt.
    assert "190 / 200" in txt


def test_ausblick_verspricht_nur_was_heute_noch_geht():
    """Decks vergangener Kriegstage sind weg – sie sind keine Chance mehr.

    Der Satz stand vorher unbesehen als "mehr als genug, um das zu drehen"
    da: bei 80 Decks Rückstand und 10 offenen Decks schlicht falsch, und
    bei 0 offenen Decks sinnlos.
    """
    # Rückstand 80, heute nur noch 10 Decks offen.
    eng = {"2026-12-13": {
        "#G": {"name": "GERMANY", "decks": 180, "moeglich": 188, "medaillen": 30000},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 100, "moeglich": 110, "medaillen": 20000}}}
    txt = _nur_text(_bilanz(eng))
    assert "80 Decks mehr" in txt
    assert "holt das nicht mehr ein" in txt, f"verspricht zu viel: {txt[-200:]}"
    assert "genug, um" not in txt

    # Rückstand 8, heute 96 Decks offen – hier trägt das Versprechen.
    weit = {"2026-12-13": {
        "#G": {"name": "GERMANY", "decks": 108, "moeglich": 188, "medaillen": 30000},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 100, "moeglich": 196, "medaillen": 20000}}}
    assert "genug, um die 8 aufzuholen" in _nur_text(_bilanz(weit))

    # Nichts mehr offen: kein Ausblick.
    voll = {"2026-12-13": {
        "#G": {"name": "GERMANY", "decks": 188, "moeglich": 188, "medaillen": 30000},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 200, "moeglich": 200, "medaillen": 20000}}}
    voll_txt = _nur_text(_bilanz(voll))
    assert "offen" not in voll_txt, f"Ausblick ohne offene Decks: {voll_txt[-160:]}"


def test_ohne_laufenden_krieg_kein_ausblick():
    """Außerhalb eines Kriegstags gibt es nichts mehr zu spielen."""
    weit = {"2026-12-13": {
        "#G": {"name": "GERMANY", "decks": 108, "moeglich": 188, "medaillen": 30000},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 100, "moeglich": 196, "medaillen": 20000}}}
    im_krieg = _nur_text(_bilanz(weit, krieg_laeuft=True))
    danach = _nur_text(_bilanz(weit, krieg_laeuft=False))
    assert "noch 96 Decks offen" in im_krieg, "Gegenprobe: im Krieg muss der Ausblick stehen"
    assert "offen" not in danach, f"Ausblick ohne laufenden Krieg: {danach[-160:]}"
    # Der Rückblick bleibt – er ist eine Tatsache.
    assert "8 Decks mehr" in danach


def test_tagesablage_nimmt_den_echten_tageswert():
    """Auch im Kolosseum, sonst steht dort für alle Clans eine harte 0.

    Der Schutz im Fazit (keine Platzierung ohne Medaillen) fängt nur das
    Symptom ab – die Karte zeigte dann gar keine Rangfolge mehr, obwohl es
    eine gibt. Die Quelle ist die Ablage selbst: `medals_heute` ist in
    beiden Phasen der Tageswert, den auch die Effizienz-Spalte benutzt.
    """
    quelle = _master_quelle()
    assert '"medals_tag": medals_heute or 0,' in quelle, \
        "die Tagesablage nimmt nicht den berechneten Tageswert"
    assert '"medals_tag": 0 if period_type == "colosseum"' not in quelle, \
        "die harte Null für das Kolosseum ist zurück"


def test_fazit_behauptet_keine_rennfuehrung():
    """Die Karte summiert Medaillen ERFASSTER Tage – das ist nicht das Rennen.

    Das Flussrennen entscheidet sich an der Bootsbewegung über das ganze
    Rennen, und erfasst sind unter Umständen nur einzelne Tage — die
    Überschrift sagt das selbst. "Wir führen das Rennen an" behauptete
    beides, was die Karte gar nicht messen kann.
    """
    vorn = {"2026-12-13": {
        "#G": {"name": "GERMANY", "decks": 180, "moeglich": 188, "medaillen": 10000},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 100, "moeglich": 200, "medaillen": 20000}}}
    txt = _nur_text(_bilanz(vorn))
    assert "An den erfassten Kriegstagen haben wir die meisten Medaillen" in txt, txt[-200:]
    assert "führen das Rennen an" not in txt, "behauptet wieder die Rennführung"


def test_gleichstand_ist_keine_fuehrung():
    """Bei gleichen Medaillen gewann schlicht der Erste der Deck-Sortierung.

    sorted() ist stabil: bei Gleichstand stand die Karte auf "wir führen",
    weil wir in der nach Decks sortierten Liste vorn standen.
    """
    gleich = {"2026-12-13": {
        "#G": {"name": "GERMANY", "decks": 180, "moeglich": 188, "medaillen": 20000},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 190, "moeglich": 200, "medaillen": 20000}}}
    txt = _nur_text(_bilanz(gleich))
    assert "gleichauf" in txt, f"Gleichstand als Führung gemeldet: {txt[-200:]}"
    assert "GERMANY" in txt
    assert "die meisten Medaillen" not in txt


def test_ausblick_nur_mit_dem_heutigen_kriegstag():
    """Fehlt der heutige Tag in der Ablage, gibt es keine heutige Chance.

    krieg_laeuft stammt aus dem currentriverrace-Abruf des CSV-Exports, die
    Ablage aus dem des Radars — zwei Abrufe, von denen einer ausfallen
    kann. Reproduziert: der Radar-Abruf fiel aus, der letzte erfasste Tag
    war gestern, und die Karte versprach "noch 156 Decks offen – genug, um
    die 140 aufzuholen", obwohl kein einziges davon noch spielbar war.
    """
    stand = {
        "#G": {"name": "GERMANY", "decks": 180, "moeglich": 188, "medaillen": 30000},
        "#Y9YQC8UG": {"name": "Hamburg", "decks": 40, "moeglich": 196, "medaillen": 20000}}

    veraltet = _nur_text(_bilanz({"2026-12-12": stand}, heute="2026-12-13"))
    assert "offen" not in veraltet, f"Ausblick aus gestrigen Resten: {veraltet[-200:]}"
    # Die Bilanz selbst bleibt stehen, nur das Versprechen fällt weg.
    assert "40 / 196" in veraltet and "180 / 188" in veraltet
    assert "140 Decks mehr" in veraltet, "der Rückblick fehlt ebenfalls"

    aktuell = _nur_text(_bilanz({"2026-12-13": stand}, heute="2026-12-13"))
    assert "noch 156 Decks offen" in aktuell, \
        "Gegenprobe: mit heutigem Tag muss der Ausblick stehen"


# ── Ein Abruf pro Ressource ──────────────────────────────────────────────
# currentriverrace wurde zweimal geholt: für die Live-Fame im CSV-Export und
# für Phase, Mahnwache und Radar. Fiel einer der beiden aus, widersprachen
# sich die Hälften der Seite. Drei Folgefehler sind bereits einzeln behoben
# (Beförderung, Regel 10; Teilnahme-Ausblick, Regel 20); der dritte war eine
# falsche Entwarnung in der Mahnwache. Die Tests hier halten die Ursache fest.

def _seite_mahnwache(race_state, mahnwache):
    """Rendert die Seite mit zwei Spielern, die heute noch nichts gespielt haben."""
    import pandas as pd

    os.environ.setdefault("SUPERCELL_API_TOKEN", "dummy")
    os.environ["ADMIN_PASSPHRASE"] = TESTPASSWORT
    kriege = {"zzzcurrent": _krieg(800, 8)}
    for rid in ABGESCHLOSSEN:
        kriege[rid] = _krieg(2000, 16)
    mg = _mg()
    _gesichert = zustand_sichern()
    alter_pfad = os.getcwd()
    os.chdir(REPO)
    try:
        html, *_ = mg.generate_html_report(
            df_active=pd.DataFrame([_zeile("#A", "Anna", "member", kriege),
                                    _zeile("#B", "Bert", "member", kriege)]),
            df_history=pd.DataFrame(columns=["player_name", "score", "date", "trophies"]),
            fame_spalte=mg.LIVE_FAME_SPALTE, heute_datum="12.12.2026, 16:00 Uhr",
            header_img_src="data:image/gif;base64,R0lGODlhAQABAAAAACw=", radar_clans=[],
            records={"donations": {"name": "B", "val": 1}, "delta": {"name": "B", "val": 1.0},
                     "trophies": {"name": "B", "val": 1}},
            strikes_data={"players": {}, "last_strike_week": 0,
                          "demoted_this_week": [], "kicked_this_week": []},
            race_state_de=race_state, raw_mahnwache=mahnwache, top_decks_data={"decks": {}},
            opponent_decks={}, warlog_data={}, echte_neulinge=[], rueckkehrer=[],
            warn_rueckkehrer=[], kicked_players={}, is_weekly_run=False, player_profiles={})
    finally:
        os.chdir(alter_pfad)
        zustand_zurueck(_gesichert)
    return _nur_text(re.sub(r'<span class="i18n-en">.*?</span>', "", html))


def test_ohne_livedaten_keine_entwarnung():
    """Ein ausgefallener Abruf ist keine Aussage über die Spieler.

    Reproduziert vor der Änderung: Niemand hatte gespielt, der Radar-Abruf
    fiel aus, die Phase wurde aus dem Wochentag geraten ("Clankrieg") und
    traf auf eine leere Mahnwache. Die Seite meldete "Alle aktiven Spieler
    haben ihre Decks für heute gespielt!" und 8 / 8 Decks (100 %) – das
    genaue Gegenteil, und es sah nach Erfolg aus statt nach einem Fehler.
    """
    mg = _mg()
    txt = _seite_mahnwache(mg.kriegsphase_de(None), None)
    assert "Alle aktiven Spieler haben" not in txt, "falsche Entwarnung ohne Daten"
    # Auf die Balken-Überschrift prüfen: das Wort "Tagesziel" steht auch im
    # Hinweistext ("Offene Decks und Tagesziel erscheinen wieder …").
    assert "🎯 Tagesziel" not in txt, "Tagesziel-Balken ohne Daten"
    assert "Decks (100%)" not in txt, "100 % ohne Daten"
    assert "Live-Kriegsdaten gerade nicht abrufbar" in txt, \
        "eine fehlende Grundlage muss gesagt werden, nicht verschwiegen"


def test_ohne_eigene_teilnehmerliste_keine_entwarnung():
    """Phase bekannt, aber unser Clan fehlt in der Antwort: auch keine Entwarnung."""
    txt = _seite_mahnwache("Clankrieg", None)
    assert "Alle aktiven Spieler haben" not in txt
    assert "Live-Kriegsdaten gerade nicht abrufbar" in txt


def test_leere_mahnwache_mit_daten_bleibt_echte_entwarnung():
    """Gegenprobe: Mit Daten und ohne offene Decks ist die Entwarnung richtig."""
    txt = _seite_mahnwache("Clankrieg", [])
    assert "Alle aktiven Spieler haben ihre Decks für heute gespielt" in txt
    assert "8 / 8 Decks (100%)" in txt
    assert "nicht abrufbar" not in txt

    offen = _seite_mahnwache("Clankrieg", [{"name": "Anna", "offen": 4},
                                           {"name": "Bert", "offen": 4}])
    assert "Anna (4 offen)" in offen and "0 / 8 Decks (0%)" in offen


def test_kriegsphase_kommt_aus_den_daten_nicht_aus_dem_kalender():
    mg = _mg()
    assert mg.kriegsphase_de(None) == _cfg.KRIEGSPHASE_UNBEKANNT
    assert mg.kriegsphase_de({}) == _cfg.KRIEGSPHASE_UNBEKANNT
    assert mg.kriegsphase_de({"periodType": ""}) == _cfg.KRIEGSPHASE_UNBEKANNT
    assert mg.kriegsphase_de({"periodType": "warDay"}) == "Clankrieg"
    assert mg.kriegsphase_de({"periodType": "colosseum"}) == "Colosseum"
    assert mg.kriegsphase_de({"periodType": "training"}) == "Trainingstag"
    assert _cfg.KRIEGSPHASE_UNBEKANNT not in _cfg.KAMPFTAG_ZUSTAENDE

    # race_state_de darf nur aus kriegsphase_de() entstehen. Der Wochentag-
    # Rueckfall war die erfundene Haelfte der falschen Entwarnung.
    baum = ast.parse(_master_quelle())
    for knoten in ast.walk(baum):
        if isinstance(knoten, ast.Assign) and any(
                isinstance(z, ast.Name) and z.id == "race_state_de" for z in knoten.targets):
            wert = knoten.value
            assert (isinstance(wert, ast.Call) and getattr(wert.func, "id", "") == "kriegsphase_de"), \
                f"race_state_de wird in Zeile {knoten.lineno} anders gesetzt als über kriegsphase_de()"


def test_rennen_wird_genau_einmal_abgerufen():
    """Ein Abruf, ein Zustand: Phase, Live-Fame, Mahnwache und Radar aus einer Antwort.

    Mit zwei Abrufen derselben Ressource kann immer einer ausfallen, während
    der andere klappt – und dann stammt die eine Hälfte der Seite aus dem
    laufenden Kriegstag und die andere aus einer Lücke.
    """
    baum = ast.parse(_master_quelle())
    abrufe = []
    for knoten in ast.walk(baum):
        if not (isinstance(knoten, ast.Call) and getattr(knoten.func, "attr", "") == "get"
                and getattr(getattr(knoten.func, "value", None), "id", "") == "requests"):
            continue
        teile = [c.value for c in ast.walk(knoten.args[0]) if isinstance(c, ast.Constant)
                 and isinstance(c.value, str)] if knoten.args else []
        if any("currentriverrace" in t for t in teile):
            abrufe.append(knoten.lineno)
    assert len(abrufe) == 1, f"currentriverrace wird {len(abrufe)}x abgerufen (Zeilen {abrufe})"

    # Und beide Verbraucher bekommen dieselbe Antwort.
    quelle = _master_quelle()
    assert "rennen = lade_aktuelles_rennen()" in quelle
    assert "fetch_and_build_player_csv(rennen)" in quelle
    assert "race_state_de = kriegsphase_de(rennen)" in quelle


def test_mahnwache_ist_ohne_eigene_daten_none():
    """Leer heißt "niemand offen" – nur wenn unsere Teilnehmerliste da war.

    main() startet mit None und setzt die leere Liste ausschließlich in dem
    Zweig, der unseren Clan in der Antwort gefunden hat. Startet die Liste
    wieder als [], ist die falsche Entwarnung zurück – und main() läuft in
    keinem Test, deshalb prüft das hier der Syntaxbaum.
    """
    baum = ast.parse(_master_quelle())
    main = next(n for n in ast.walk(baum)
                if isinstance(n, ast.FunctionDef) and n.name == "main")

    eltern = {}
    for knoten in ast.walk(main):
        for kind in ast.iter_child_nodes(knoten):
            eltern[kind] = knoten

    def unter_is_us(knoten):
        while knoten in eltern:
            knoten = eltern[knoten]
            if isinstance(knoten, ast.If) and getattr(knoten.test, "id", "") == "is_us":
                return True
        return False

    zuweisungen = [k for k in ast.walk(main) if isinstance(k, ast.Assign)
                   and any(getattr(z, "id", "") == "raw_mahnwache" for z in k.targets)]
    leer = [k for k in zuweisungen if isinstance(k.value, ast.List) and not k.value.elts]
    start = [k for k in zuweisungen
             if isinstance(k.value, ast.Constant) and k.value.value is None]

    assert start, "raw_mahnwache startet nicht mit None"
    assert leer, "die leere Liste für 'Daten da, niemand offen' fehlt"
    for k in leer:
        assert unter_is_us(k), \
            f"Zeile {k.lineno}: leere Mahnwache außerhalb des is_us-Zweigs – das ist 'keine Daten'"


# ── Was die Pipeline schreibt, bleibt im Runner ─────────────────────────
_REPO_PFAD = __import__("pathlib").Path(REPO)
PIPELINE_SKRIPTE = ("prefetch.py", "full_auto.py", "smart_mode.py", "coaching_mode.py",
                    "commander_mode.py", "merge_outputs.py")


def _pipeline_ausgaben():
    """Dateinamen, die die Pipeline-Skripte zum Schreiben öffnen (aus dem AST)."""
    namen = set()
    for skript in PIPELINE_SKRIPTE:
        baum = ast.parse((_REPO_PFAD / skript).read_text(encoding="utf-8"))
        for k in ast.walk(baum):
            if not (isinstance(k, ast.Call) and getattr(k.func, "id", "") == "open" and k.args):
                continue
            modus = k.args[1] if len(k.args) > 1 else next(
                (kw.value for kw in k.keywords if kw.arg == "mode"), None)
            if not (isinstance(modus, ast.Constant) and "w" in str(modus.value)):
                continue
            for c in ast.walk(k.args[0]):
                if isinstance(c, ast.Constant) and isinstance(c.value, str) and c.value.endswith(".json"):
                    namen.add(c.value)
    return namen


def test_pipeline_ausgaben_landen_nicht_im_repo():
    """Maßnahmen mit Namen gehören nicht in ein öffentliches Repo.

    dashboard_data.json und die *_output.json enthielten STRIKE_ESKALATION,
    RISIKO, recommended_action und die remove-Liste – unverschlüsselt, von
    04/2026 bis 12/2026, abrufbar unter clan-hamburg.de/dashboard_data.json.
    Gelesen hat sie niemand. Auf der Website liegt dieselbe Empfehlung nur
    verschlüsselt im Leitungsbereich (Regeln 15 und 16).
    """
    import fnmatch
    import subprocess

    ausgaben = _pipeline_ausgaben()
    assert {"dashboard_data.json", "commander_output.json", "_prefetch.json"} <= ausgaben, \
        f"die AST-Suche findet die bekannten Ausgaben nicht – sie prüft sonst nichts: {ausgaben}"

    muster = [z.strip() for z in (_REPO_PFAD / ".gitignore").read_text(encoding="utf-8").splitlines()
              if z.strip() and not z.lstrip().startswith("#")]
    for name in sorted(ausgaben):
        assert any(fnmatch.fnmatch(name, m) for m in muster), \
            f"{name} wird von der Pipeline geschrieben, steht aber nicht in .gitignore"

    try:
        versioniert = subprocess.run(["git", "ls-files"], cwd=_REPO_PFAD, capture_output=True,
                                     text=True, timeout=30, check=True).stdout.split()
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git nicht verfügbar – .gitignore ist oben geprüft")
    erwischt = sorted(set(versioniert) & ausgaben)
    assert not erwischt, f"trotz .gitignore versioniert: {erwischt}"


def test_niemand_liest_die_pipeline_ausgaben_auf_der_seite():
    """Würde eine Seite sie doch lesen, wäre das Ausblenden ein stiller Ausfall."""
    for seite in _REPO_PFAD.glob("*.html"):
        text = seite.read_text(encoding="utf-8", errors="ignore")
        for name in _pipeline_ausgaben():
            assert name not in text, f"{seite.name} lädt {name} – dann fehlt sie jetzt"


# ── Kaputte Zustandsdatei: Abbruch, nicht Nullstand ─────────────────────

def _optout(tmp_path, monkeypatch, inhalt):
    mg = _mg()
    pfad = tmp_path / "website_opt_out.json"
    pfad.write_text(inhalt, encoding="utf-8")
    monkeypatch.setattr(mg, "website_opt_out_path", pfad)
    return mg


def test_opt_out_korrekt_blendet_aus(tmp_path, monkeypatch):
    mg = _optout(tmp_path, monkeypatch,
                 '{"players": [{"tag": "#ABC", "name": "Anna", "reviewed": true}]}')
    _, tags, namen = mg.load_website_opt_outs()
    assert mg.is_player_opted_out(tag="#ABC", name="Anna", opted_out_tags=tags, opted_out_names=namen)


def test_opt_out_ohne_datei_ist_leer(tmp_path, monkeypatch):
    mg = _mg()
    monkeypatch.setattr(mg, "website_opt_out_path", tmp_path / "gibt_es_nicht.json")
    _, tags, namen = mg.load_website_opt_outs()
    assert tags == set() and namen == set()


@pytest.mark.parametrize("inhalt, warum", [
    ('{"players": [ {"tag": "#ABC", "name": "Anna", "reviewed": true} {"tag": "#DEF"} ]}',
     "Tippfehler (fehlendes Komma)"),
    ('{"players": {"anna": {"tag": "#ABC", "name": "Anna", "reviewed": true}}}',
     "players als Objekt statt Liste – vorher ohne jede Warnung ignoriert"),
    ('{"players": ["#ABC"]}', "Eintrag ist kein Objekt"),
    ('{"players": [{"reviewed": true}]}', "freigegeben, aber weder tag noch name"),
    ('[]', "falsche Form der ganzen Datei"),
    ('', "leere Datei"),
])
def test_kaputtes_opt_out_bricht_ab(tmp_path, monkeypatch, inhalt, warum):
    """Ein Tippfehler darf niemanden veröffentlichen, der sich abgemeldet hat.

    Vorher: "website_opt_out.json fehlerhaft, ignoriere Opt-Outs" – und jeder
    Abgemeldete stand wieder auf der öffentlichen Seite, dauerhaft in der
    Git-Historie. Nachgestellt mit einem einzigen fehlenden Komma.
    """
    mg = _optout(tmp_path, monkeypatch, inhalt)
    with pytest.raises(mg.ZustandsdateiDefekt):
        mg.load_website_opt_outs()


def test_unfreigegebener_eintrag_wirkt_noch_nicht(tmp_path, monkeypatch):
    """Die Freigabe-Stufe bleibt: ohne reviewed kein Ausblenden, aber auch kein Abbruch."""
    mg = _optout(tmp_path, monkeypatch, '{"players": [{"tag": "#ABC", "name": "Anna"}]}')
    _, tags, namen = mg.load_website_opt_outs()
    assert not tags and not namen


def test_zustandsdatei_fehlt_heisst_standardwert(tmp_path):
    mg = _mg()
    standard = {"players": {}}
    erg = mg.lade_zustandsdatei(tmp_path / "fehlt.json", standard)
    assert erg == standard and erg is not standard, "Standardwert muss eine Kopie sein"


@pytest.mark.parametrize("inhalt", ['{"players": {"#A": 1}', "", "[1, 2]", '"text"'])
def test_kaputte_zustandsdatei_bricht_ab(tmp_path, inhalt):
    """Vorher "fange bei 0 an" – und der Nullstand wurde zurückgeschrieben.

    Nachgestellt für strikes.json: die laufenden Verwarnungen waren gelöscht,
    und am Montag nach dem Wochenlauf startete ein zweiter Wochenlauf in
    derselben Woche, weil last_strike_week auf 0 stand.
    """
    mg = _mg()
    pfad = tmp_path / "strikes.json"
    pfad.write_text(inhalt, encoding="utf-8")
    with pytest.raises(mg.ZustandsdateiDefekt):
        mg.lade_zustandsdatei(pfad, {})


def test_member_memory_mit_unbekannter_form_bricht_ab(tmp_path, monkeypatch):
    """Vorher still ein Neuanfang: alle Mitglieder "neu", first_seen überschrieben."""
    mg = _mg()
    pfad = tmp_path / "member_memory.json"
    pfad.write_text('{"irgendwas": {}}', encoding="utf-8")
    monkeypatch.setattr(mg, "member_memory_path", pfad)
    with pytest.raises(mg.ZustandsdateiDefekt):
        mg.load_member_memory()

    pfad.write_text('{"current_players": {"#A": {}}, "ever_seen_players": {"#A": {}}}', encoding="utf-8")
    assert "#A" in mg.load_member_memory()["current_players"], "Gegenprobe: gültige Form lädt"


# Bewusst nachsichtig: ein reiner Zwischenspeicher und die Kriegstag-Ablage,
# deren Karte fehlende Tage selbst benennt (Regel 20).
_NACHSICHTIGE_LADER = {"load_war_radar_cache", "load_kriegstage", "lade_zustandsdatei"}


def test_jede_zustandsdatei_laeuft_ueber_den_strengen_lader():
    """Kein json.load mehr außerhalb von lade_zustandsdatei – außer den zwei Ausnahmen.

    Ein neuer Lader mit eigenem try/except und "fange bei 0 an" wäre
    derselbe Fehler noch einmal.
    """
    baum = ast.parse(_master_quelle())
    eltern = {}
    for k in ast.walk(baum):
        for c in ast.iter_child_nodes(k):
            eltern[c] = k
    for k in ast.walk(baum):
        if (isinstance(k, ast.Call) and getattr(k.func, "attr", "") == "load"
                and getattr(getattr(k.func, "value", None), "id", "") == "json"):
            f = k
            while f in eltern and not isinstance(f, ast.FunctionDef):
                f = eltern[f]
            name = getattr(f, "name", "<modul>")
            assert name in _NACHSICHTIGE_LADER, \
                f"json.load in {name} (Zeile {k.lineno}) – Zustandsdateien über lade_zustandsdatei laden"


def test_kein_modul_benutzt_einen_nicht_definierten_namen():
    """Das Projekt hat keinen Linter; das hier ist der Teil, der Abstürze findet.

    Anlass: /war/prognose benutzte PROGNOSE_EFF_MIN/MAX/RUECKFALL, nachdem die
    Konstanten nach config.py umgezogen waren – ohne Import. Der Endpunkt
    stürzte bei jedem Aufruf ab, und kein Test lief bis dorthin.
    """
    import builtins
    import symtable

    eingebaut = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__builtins__",
                                      "__spec__", "__package__", "__conditional_annotations__"}
    funde = []
    for pfad in sorted(_REPO_PFAD.rglob("*.py")):
        if any(t in pfad.parts for t in (".git", "tests", "venv", ".venv", "__pycache__")):
            continue
        quelle = pfad.read_text(encoding="utf-8")
        tab = symtable.symtable(quelle, str(pfad), "exec")
        modul = {s.get_name() for s in tab.get_symbols() if s.is_assigned() or s.is_imported()}

        def pruefe(t):
            for s in t.get_symbols():
                n = s.get_name()
                if (s.is_referenced() and (s.is_global() or t is tab) and not s.is_assigned()
                        and not s.is_imported() and n not in modul and n not in eingebaut):
                    funde.append(f"{pfad.relative_to(_REPO_PFAD)}: '{n}' in {t.get_name()}")
            for k in t.get_children():
                pruefe(k)
        pruefe(tab)
    assert not funde, "nicht definierte Namen:\n" + "\n".join(funde)
