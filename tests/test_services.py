"""Unit-Tests für die Score- und Badge-Logik in services.py."""
import sys
import os

import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import services
from app.services import compute_trend, get_focus_badge, build_promotion_status


def test_compute_trend_alle_gruen():
    scores = [80, 85, 90, 80, 75, 80]
    assert compute_trend(scores) == "🟢🟢🟢🟢🟢🟢"


def test_compute_trend_gemischt():
    scores = [90, 60, 40]
    result = compute_trend(scores)
    assert "🟢" in result
    assert "🟡" in result
    assert "🔴" in result


def test_compute_trend_max_6_eintraege():
    scores = [90, 90, 90, 90, 90, 90, 90, 90]
    assert len(compute_trend(scores)) == len("🟢") * 6


def test_streak_kommt_aus_der_zustandsdatei_statt_aus_den_scores():
    """Der Streak wird nicht mehr in der API gerechnet, sondern gelesen.

    compute_streak() zaehlte Wochen mit Score >= 100. Erreicht hat das nie
    jemand: Hoechstwert ueber 278 Eintraege der Score-Historie ist 94,67, fuer
    100 braeuchte es 225 Fame/Deck. Die API meldete also fuer jeden 0, waehrend
    auf der Website 33 Spieler das Abzeichen trugen - gleicher Name, andere
    Kennzahl. Definiert wird der Streak jetzt einmal im Batch.
    """
    import app.services as services
    assert not hasattr(services, "compute_streak"), \
        "compute_streak ist zurueck - damit gibt es wieder zwei Definitionen"

    REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    quelle = open(os.path.join(REPO, "app", "services.py"), encoding="utf-8").read()
    assert '"streak": stat_entry.get("streak", 0)' in quelle, \
        "build_players_enriched reicht den exportierten Streak nicht durch"

    for datei in ("analytics.py", "player.py"):
        pfad = os.path.join(REPO, "app", "routes", datei)
        inhalt = open(pfad, encoding="utf-8").read()
        assert "compute_streak" not in inhalt, f"{datei} rechnet den Streak wieder selbst"


def test_get_focus_badge_newcomer():
    result = get_focus_badge(score=95, fame_per_deck=200, participation_count=1)
    assert result["label"] == "NEWCOMER"


def test_get_focus_badge_stark():
    result = get_focus_badge(score=95, fame_per_deck=200, participation_count=5)
    assert result["label"] == "STARK"


def test_get_focus_badge_stabil():
    result = get_focus_badge(score=80, fame_per_deck=150, participation_count=5)
    assert result["label"] == "STABIL"


def test_get_focus_badge_dropper():
    result = get_focus_badge(score=60, fame_per_deck=100, participation_count=5)
    assert result["label"] == "DROPPER"


# Seit 08/2026 haengt die Beförderung am Fame des laufenden Krieges
# (config.PROMOTION_FAME_MIN), nicht mehr am Wochen-Score. Website-Badge, API und
# Pipeline nutzen dieselbe Kennzahl – vorher meldeten sie Unterschiedliches.


@pytest.fixture
def krieg_laeuft(monkeypatch):
    """Tut so, als liefe ein Clankrieg.

    Seit 12/2026 ist das Teil der Beförderungsregel: Ohne laufenden Krieg
    stammt `fame` aus dem vergangenen Krieg und ist keine aktuelle Leistung.
    Den Zustand liest die API aus clan_kennzahlen.json, die der Batch schreibt.
    """
    monkeypatch.setattr(services, "krieg_laeuft_jetzt", lambda: True)


def test_build_promotion_status_eligible(krieg_laeuft):
    player = {"fame": 3000, "score": 90, "donations": 60, "strikes": 0, "role": "member"}
    result = build_promotion_status(player)
    assert result["eligible"] is True


def test_spenden_sind_keine_befoerderungshuerde(krieg_laeuft):
    """49 statt 50 Spenden darf eine Beförderung nicht verhindern.

    Spenden sind eine eigene Leistung. Vorher sperrte die API hier, die
    Website nicht – dieselbe Person war in der API nicht und auf der Seite
    doch befoerderungsreif.
    """
    knapp = {"fame": 3000, "score": 90, "donations": 49, "strikes": 0, "role": "member"}
    assert build_promotion_status(knapp)["eligible"] is True, \
        "Spenden sperren die Beförderung wieder"
    assert build_promotion_status({**knapp, "donations": 0})["eligible"] is True
    assert not any("Spenden" in m for m in build_promotion_status(knapp)["missing"]), \
        "Spenden werden wieder als Beförderungsgrund genannt, obwohl sie nicht sperren"


def test_keine_befoerderung_ohne_laufenden_krieg(monkeypatch):
    """Zwischen den Kriegen darf die alte Fame nicht als Leistung durchrutschen."""
    monkeypatch.setattr(services, "krieg_laeuft_jetzt", lambda: False)
    player = {"fame": 3000, "score": 90, "donations": 60, "strikes": 0, "role": "member"}
    ergebnis = build_promotion_status(player)
    assert ergebnis["eligible"] is False
    assert ergebnis["overall_progress_pct"] == 0.0, \
        "ohne Krieg ist der Fortschritt eine Aussage über einen abgelaufenen Krieg"
    assert any("krieg" in m.lower() for m in ergebnis["missing"]), \
        f"der Grund steht nicht in der Antwort: {ergebnis['missing']}"


def test_build_promotion_status_zu_wenig_fame():
    player = {"fame": 1000, "score": 90, "donations": 60, "strikes": 0, "role": "member"}
    result = build_promotion_status(player)
    assert result["eligible"] is False
    assert any("Fame" in m for m in result["missing"])


def test_build_promotion_status_hoher_score_reicht_nicht():
    """Ein guter Wochen-Score allein befördert nicht – nur Fame zählt."""
    player = {"fame": 0, "score": 100, "donations": 999, "strikes": 0, "role": "member"}
    assert build_promotion_status(player)["eligible"] is False


def test_build_promotion_status_mit_strikes(krieg_laeuft):
    player = {"fame": 3000, "score": 90, "donations": 60, "strikes": 1, "role": "member"}
    result = build_promotion_status(player)
    assert result["eligible"] is False
    assert any("Strike" in m for m in result["missing"])


# ── Die Beförderungsregel steht nur einmal ─────────────────────────────────


def test_befoerderungsregel_ist_fuer_alle_dieselbe():
    """Website, API und Pipeline müssen dieselbe Funktion benutzen.

    Die Regel stand vierfach im Repo, in drei Fassungen: Die Website prüfte nur
    die Fame (ein Mitglied mit Verwarnung bekam gleichzeitig "BEFÖRDERN" und
    eine Verwarnung angezeigt), die API verlangte zusätzlich 50 Spenden, die
    Pipeline nicht.
    """
    import glob
    REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    eigene = []
    for pfad in glob.glob(os.path.join(REPO, "**", "*.py"), recursive=True):
        if os.sep + "tests" + os.sep in pfad or "promotion.py" in pfad or "config.py" in pfad:
            continue
        with open(pfad, encoding="utf-8") as f:
            for nr, zeile in enumerate(f, 1):
                if "PROMOTION_FAME_MIN" in zeile and ">=" in zeile and "assert" not in zeile:
                    eigene.append(f"{os.path.basename(pfad)}:{nr}")
    assert not eigene, (
        f"Eigene Fame-Schwelle statt ist_befoerderungsreif(): {eigene}"
    )


def test_kandidatenliste_sperrt_nicht_an_spenden(monkeypatch):
    """build_promotion_candidates darf an 0 Spenden nicht scheitern."""
    spieler = {
        "#SPAR": {"name": "Sparfuchs", "role": "member", "fame": 3000,
                  "donations": 0, "strikes": 0, "score": 90, "trend": "",
                  "participation_count": 5, "fame_per_deck": 180,
                  "donations_received": 0, "trophies": 9000},
        "#WARN": {"name": "Verwarnt", "role": "member", "fame": 3000,
                  "donations": 500, "strikes": 1, "score": 90, "trend": "",
                  "participation_count": 5, "fame_per_deck": 180,
                  "donations_received": 0, "trophies": 9000},
    }
    monkeypatch.setattr(services, "build_players_enriched", lambda: spieler)
    monkeypatch.setattr(services, "krieg_laeuft_jetzt", lambda: True)

    namen = {k["name"] for k in services.build_promotion_candidates()}
    assert "Sparfuchs" in namen, "0 Spenden sperren die Beförderung wieder"
    assert "Verwarnt" not in namen, "eine aktive Verwarnung muss blockieren"


def test_kandidatenliste_ist_zwischen_den_kriegen_leer(monkeypatch):
    """Ohne laufenden Krieg keine Kandidaten – die Fame ist dann die alte."""
    spieler = {"#A": {"name": "Top", "role": "member", "fame": 5000, "donations": 500,
                      "strikes": 0, "score": 95, "trend": "",
                      "participation_count": 6, "fame_per_deck": 200,
                      "donations_received": 0, "trophies": 9000}}
    monkeypatch.setattr(services, "build_players_enriched", lambda: spieler)
    monkeypatch.setattr(services, "krieg_laeuft_jetzt", lambda: False)
    assert services.build_promotion_candidates() == []


# ── Eine Maßnahmenregel für Batch, API und Pipeline ────────────────────────


def test_rauswurfregel_schuetzt_dieselben_leute_wie_die_website():
    """commander_mode empfahl den Rauswurf genau der geschützten Spieler.

    Nachgestellt mit einem echten Lauf: Urlauber (Score 12), Welpenschutz-
    Neuling (20) und Rückkehrer ohne wertbaren Krieg (8) standen in
    decisions["remove"] – und das Mitglied mit Score 45, das der Wochenlauf
    tatsächlich verabschiedet, stand nicht drin. Beide Richtungen falsch.
    """
    from app.verwarnung import massnahme_fuer

    assert massnahme_fuer("member", 12.0, 0, True, True, 6) is None, "Urlaub"
    assert massnahme_fuer("member", 20.0, 0, False, True, 1) is None, "Welpenschutz"
    assert massnahme_fuer("member", 8.0, 0, False, False, 4) is None, "nicht bewertbar"
    assert massnahme_fuer("member", 45.0, 1, False, True, 8) == "rauswurf"
    assert massnahme_fuer("member", 80.0, 0, False, True, 8) is None


def test_rang_entscheidet_ueber_degradierung_statt_rauswurf():
    """Die "zweite Chance" gilt für Ältester und höher, nicht für Mitglieder."""
    from app.verwarnung import massnahme_fuer

    for rang in ("elder", "coleader", "leader"):
        assert massnahme_fuer(rang, 30.0, 1, False, True, 6) == "degradierung", rang
    assert massnahme_fuer("member", 30.0, 1, False, True, 6) == "rauswurf"


def test_unbekannte_rolle_fuehrt_zu_keiner_massnahme():
    """Ein Datenfehler darf niemanden aus dem Clan werfen.

    Der alte Batch-Code reagierte auf raw_role == "member" und liess alles
    andere liegen. Eine Regel, die im Zweifel "rauswurf" sagt, wäre die
    teuerste mögliche Auslegung eines leeren Feldes.
    """
    from app.verwarnung import massnahme_fuer

    for rolle in ("", None, "vizeanfuehrer", "unknown"):
        assert massnahme_fuer(rolle, 10.0, 3, False, True, 9) is None, repr(rolle)


def test_kickgrenze_steht_nur_an_einer_stelle():
    """KICK_THRESHOLD darf nicht wieder zu einer zweiten Maßnahmengrenze werden.

    Der Batch verabschiedete ab STRIKE_THRESHOLD (50), commander_mode ab
    KICK_THRESHOLD (40), und die config nannte 40 als Kick-Grenze. Ein
    Mitglied mit Score 45 bekam damit einen Verabschiedungstext, ohne in der
    Rauswurf-Empfehlung der Pipeline zu stehen.
    """
    import ast
    import pathlib

    # Ueber den Syntaxbaum, nicht ueber den Text: sonst schlaegt der Test an
    # den Kommentaren an, die erklaeren, warum die Grenze weg ist.
    wurzel = pathlib.Path(__file__).resolve().parent.parent
    treffer = []
    for pfad in list(wurzel.glob("*.py")) + list((wurzel / "app").rglob("*.py")):
        baum = ast.parse(pfad.read_text(encoding="utf-8"))
        for knoten in ast.walk(baum):
            if not isinstance(knoten, ast.Compare):
                continue
            namen = {n.id for n in ast.walk(knoten) if isinstance(n, ast.Name)}
            if "KICK_THRESHOLD" in namen:
                treffer.append(f"{pfad.name}:{knoten.lineno}")
    assert not treffer, (
        "KICK_THRESHOLD wird wieder als Grenze verglichen: " + ", ".join(treffer)
        + " – die Massnahme haengt an STRIKE_THRESHOLD, siehe app/verwarnung.py"
    )


def test_app_config_ist_eine_einzige_quelle():
    """api.py und der Batch hatten je ein eigenes, handgepflegtes Dict.

    Der Batch kannte 12 der 16 Schlüssel, /config exportierte nur die
    API-Kopie, und ein neuer Wert musste an zwei Stellen eingetragen werden.
    """
    import api
    import config
    import Master_Auswertung_GitHub as batch

    assert api.APP_CONFIG is config.APP_CONFIG
    assert batch.APP_CONFIG is config.APP_CONFIG
    # Die Werte, die der Batch zur Laufzeit nachschlägt, müssen vorhanden sein.
    for schluessel in ("STRIKE_THRESHOLD", "MIN_PARTICIPATION", "BADGE_STARK_FAME",
                       "QUALITAET_SPIELER_GUT", "DECK_QUOTE_GUT", "STREAK_MIN_KRIEGE"):
        assert schluessel in config.APP_CONFIG, schluessel


def test_batch_normalisiert_tags_wie_die_api():
    """Der Batch hatte einen eigenen Normalisierer ohne "#" und ohne %23.

    Er funktionierte nur, weil die CSV-Tags das "#" mitbringen. Ein Tag ohne
    hätte eine Verwarnung unter einem Schlüssel abgelegt, den die API nie
    findet.
    """
    import Master_Auswertung_GitHub as batch
    from app.utils import normalize_tag

    for roh in ("#abc", "abc", "%23ABC", " #AbC ", "", None):
        assert batch.normalize_player_tag(roh) == normalize_tag(roh), repr(roh)


def test_vorwarnung_nur_knapp_ueber_der_grenze():
    """Das Gegenstück zu "Fast im grünen Bereich" – nach unten.

    Wer knapp über der Grenze liegt, soll angesprochen werden, bevor die
    Maßnahme greift. Weiter oben wäre es Alarmismus, darunter ist es keine
    Vorwarnung mehr, sondern die Maßnahme selbst.
    """
    from app.verwarnung import massnahmen_details
    from config import STRIKE_THRESHOLD, VORWARNUNG_BAND

    def _vorwarnung(score, **kw):
        basis = dict(role="member", strikes=0, is_urlaub=False,
                     score_bewertbar=True, wars_in_window=8)
        basis.update(kw)
        return massnahmen_details(score=score, **basis)["vorwarnung"]

    assert _vorwarnung(STRIKE_THRESHOLD) is True, "genau auf der Grenze"
    assert _vorwarnung(STRIKE_THRESHOLD + VORWARNUNG_BAND) is True, "Rand des Bands"
    assert _vorwarnung(STRIKE_THRESHOLD + VORWARNUNG_BAND + 0.1) is False, "darüber"
    assert _vorwarnung(STRIKE_THRESHOLD - 0.1) is False, "darunter ist die Maßnahme"
    # Ein Strike macht daraus die Maßnahme, nicht die Vorwarnung.
    assert _vorwarnung(STRIKE_THRESHOLD + 2, strikes=1) is False
    # Geschützte bekommen keine Vorwarnung – sie stehen im eigenen Abschnitt.
    assert _vorwarnung(STRIKE_THRESHOLD + 2, is_urlaub=True) is False
    assert _vorwarnung(STRIKE_THRESHOLD + 2, wars_in_window=1) is False


def test_geschuetzte_nennen_ihren_grund_und_die_folge():
    """Eine Empfehlung, die jemanden weglässt, muss sagen warum.

    Sonst sieht das Fehlen in der Liste wie ein Fehler aus. Und die Leitung
    soll sehen, worauf es hinauslaufen WÜRDE – "wäre eine Verabschiedung,
    ist aber im Urlaub abgemeldet".
    """
    from app.verwarnung import massnahmen_details

    d = massnahmen_details(role="member", score=12.0, strikes=0, is_urlaub=True,
                           score_bewertbar=True, wars_in_window=6)
    assert d["massnahme"] is None
    assert d["folge_bei_massnahme"] == "rauswurf"
    assert any("Urlaub" in g for g in d["geschuetzt_durch"])

    d = massnahmen_details(role="elder", score=8.0, strikes=0, is_urlaub=False,
                           score_bewertbar=False, wars_in_window=4)
    assert d["folge_bei_massnahme"] == "degradierung"
    assert any("wertbarer Krieg" in g for g in d["geschuetzt_durch"]), \
        f"Schutzgrund nicht genannt: {d['geschuetzt_durch']}"


def test_fehlende_decks_sind_minimal_und_ausreichend():
    """Die Zahl muss genau reichen – eine weniger darf nicht genügen.

    Rückwärts durch dasselbe Score-Modell gerechnet, damit Empfehlung und
    Bewertung nicht auseinanderlaufen.
    """
    from app.verwarnung import decks_bis_zur_grenze
    from config import (SCORE_GEWICHT_ERFUELLUNG, SCORE_GEWICHT_QUALITAET,
                        STRIKE_THRESHOLD)

    def _score(decks, moeglich, qualitaet):
        return (SCORE_GEWICHT_ERFUELLUNG * (decks / moeglich)
                + SCORE_GEWICHT_QUALITAET * qualitaet)

    for decks, moeglich, qual in [(40, 128, 0.7), (0, 16, 0.0), (57, 128, 0.7),
                                  (40, 128, 0.2), (10, 160, 0.5)]:
        fehlen = decks_bis_zur_grenze(decks, moeglich, qual)
        assert fehlen is not None
        assert _score(decks + fehlen, moeglich, qual) >= STRIKE_THRESHOLD - 1e-9, \
            f"{decks}/{moeglich} + {fehlen} reicht nicht"
        if fehlen > 0:
            assert _score(decks + fehlen - 1, moeglich, qual) < STRIKE_THRESHOLD, \
                f"{decks}/{moeglich}: {fehlen} ist nicht minimal"
    # Wer schon drüber ist, braucht keine.
    assert decks_bis_zur_grenze(96, 128, 0.7) == 0
    # Ohne mögliche Decks gibt es keine ehrliche Antwort.
    assert decks_bis_zur_grenze(0, 0, 0.5) is None
