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
