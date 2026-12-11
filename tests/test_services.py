"""Unit-Tests für die Score- und Badge-Logik in services.py."""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


def test_build_promotion_status_eligible():
    player = {"fame": 3000, "score": 90, "donations": 60, "strikes": 0, "role": "member"}
    result = build_promotion_status(player)
    assert result["eligible"] is True


def test_build_promotion_status_zu_wenig_fame():
    player = {"fame": 1000, "score": 90, "donations": 60, "strikes": 0, "role": "member"}
    result = build_promotion_status(player)
    assert result["eligible"] is False
    assert any("Fame" in m for m in result["missing"])


def test_build_promotion_status_hoher_score_reicht_nicht():
    """Ein guter Wochen-Score allein befördert nicht – nur Fame zählt."""
    player = {"fame": 0, "score": 100, "donations": 999, "strikes": 0, "role": "member"}
    assert build_promotion_status(player)["eligible"] is False


def test_build_promotion_status_mit_strikes():
    player = {"fame": 3000, "score": 90, "donations": 60, "strikes": 1, "role": "member"}
    result = build_promotion_status(player)
    assert result["eligible"] is False
    assert any("Strike" in m for m in result["missing"])
