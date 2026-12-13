"""Prüft die gemeldeten Rechenfehler in der FastAPI-Schicht.

Hier wird nicht der Quelltext gelesen, sondern die Route wirklich aufgerufen –
mit untergeschobenen Daten statt echter Supercell-Antworten. Ein Test, der nur
nach Zeichenketten sucht, hätte den ZeroDivisionError nie gesehen.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.routes import war as war_routes
from app.routes import player as player_routes
from app import services


# ── Kriegsverlauf: Division durch null ─────────────────────────────────────


def test_kriegsverlauf_ohne_eigene_platzierung_stuerzt_nicht_ab(monkeypatch):
    """Rennen vorhanden, aber HAMBURG in keinem: history ist voll, Plätze fehlen.

    Der Schutz prüfte `if history` und teilte dann durch die Zahl der Einträge
    MIT Platz – die hier 0 ist. Das war ein ZeroDivisionError, kein leeres
    Ergebnis.
    """
    fremde_rennen = [
        {"seasonId": 1, "sectionIndex": 0, "createdDate": "20261201T000000.000Z",
         "standings": [{"clan": {"tag": "#FREMD1", "participants": [], "fame": 100}}]},
        {"seasonId": 1, "sectionIndex": 1, "createdDate": "20261208T000000.000Z",
         "standings": [{"clan": {"tag": "#FREMD2", "participants": [], "fame": 200}}]},
    ]
    monkeypatch.setattr(war_routes, "fetch_riverracelog", lambda: fremde_rennen)

    antwort = war_routes.war_history()
    assert antwort["total_races"] == 2
    assert antwort["avg_rank"] is None, "ohne eigene Platzierung gibt es keinen Schnitt"


def test_kriegsverlauf_mittelt_nur_vorhandene_plaetze(monkeypatch):
    """Teils mit, teils ohne Platz: gemittelt wird über die vorhandenen."""
    rennen = [
        {"seasonId": 1, "sectionIndex": 0, "createdDate": "20261201T000000.000Z",
         "standings": [{"clan": {"tag": war_routes.CLAN_TAG_RAW, "participants": [], "fame": 100}}]},
        {"seasonId": 1, "sectionIndex": 1, "createdDate": "20261208T000000.000Z",
         "standings": [{"clan": {"tag": "#FREMD", "participants": [], "fame": 50}},
                       {"clan": {"tag": war_routes.CLAN_TAG_RAW, "participants": [], "fame": 40}}]},
    ]
    monkeypatch.setattr(war_routes, "fetch_riverracelog", lambda: rennen)

    antwort = war_routes.war_history()
    assert antwort["avg_rank"] == 1.5, f"erwartet (1+2)/2, bekommen {antwort['avg_rank']}"


# ── Kampfstatistik: Remis ist keine Niederlage ─────────────────────────────


def _kampf(eigene_kronen, gegner_kronen):
    return {
        "type": "riverRacePvP",
        "battleTime": "20261208T120000.000Z",
        "team": [{"crowns": eigene_kronen, "cards": [{"name": "Ritter"}]}],
        "opponent": [{"crowns": gegner_kronen, "name": "Gegner", "tag": "#X", "cards": []}],
    }


def test_remis_wird_nicht_als_niederlage_gezaehlt(monkeypatch):
    """1 Sieg, 1 Niederlage, 1 Remis – nicht 1 Sieg und 2 Niederlagen."""
    tag = "#TESTTAG"
    monkeypatch.setattr(player_routes, "build_players_enriched",
                        lambda: {tag: {"name": "Testspieler"}})
    monkeypatch.setattr(player_routes, "cr_api_get",
                        lambda pfad: [_kampf(3, 1), _kampf(0, 2), _kampf(1, 1)])

    antwort = player_routes.player_battlelog(tag)
    ergebnisse = [b["result"] for b in antwort["battles"]]
    assert ergebnisse.count("draw") == 1, "das Remis fehlt in den Kampfzeilen"
    assert antwort["wins"] == 1
    assert antwort["losses"] == 1, (
        f"{antwort['losses']} Niederlagen – das Remis wurde mitgezählt"
    )
    assert antwort["draws"] == 1
    assert antwort["wins"] + antwort["losses"] + antwort["draws"] == antwort["total_battles"]


# ── Eine Score-Ampel für die ganze API ─────────────────────────────────────


def test_score_ampel_ist_in_beiden_endpunkten_gleich(monkeypatch):
    """Score 75–79 war im Trend grün und im Verlauf gelb.

    compute_trend nahm TIER_SOLIDE (75), der Verlaufs-Endpunkt eine fest
    verdrahtete 80 – das ist SMART_STARK_THRESHOLD, kein Tier-Wert. Dieselbe
    Woche desselben Spielers, zwei Farben, in derselben API.
    """
    from app.services import compute_trend, score_ampel

    tag = "#AMP"
    eintraege = [{"date": "2026-12-01", "score": s, "trophies": 9000}
                 for s in (95, 80, 78, 75, 60, 40)]
    monkeypatch.setattr(player_routes, "build_players_enriched",
                        lambda: {tag: {"name": "Ampel"}})
    # Die Historie ist nach normalisiertem Namen geschluesselt, nicht nach Tag.
    monkeypatch.setattr(player_routes, "score_history_by_player",
                        lambda: {player_routes.normalize_name("Ampel"): eintraege})
    # Ohne riverracelog faellt der Endpunkt auf die CSV zurueck - genau der
    # Pfad, in dem die Ampel gerechnet wird.
    monkeypatch.setattr(player_routes, "fetch_riverracelog", lambda: None)

    antwort = player_routes.player_warlog(tag)
    aus_verlauf = {w["score"]: w["trend_symbol"] for w in antwort["wars"]}
    for s in (95, 80, 78, 75, 60, 40):
        assert aus_verlauf[s] == score_ampel(s), (
            f"Score {s}: Verlauf {aus_verlauf[s]}, score_ampel {score_ampel(s)}"
        )
    # Und der Trend benutzt dieselbe Funktion.
    assert compute_trend([78]) == score_ampel(78) == "🟢"


# ── Verwarnungen: die API wendet die Schutzregeln an ───────────────────────


def _spieler(name, **felder):
    basis = {"name": name, "role": "member", "score": 10.0, "strikes": 0,
             "donations": 0, "donations_received": 0, "trophies": 9000,
             "fame": 0, "wars_in_window": 6, "is_urlaub": False,
             "score_bewertbar": True}
    basis.update(felder)
    return basis


def test_verwarnungsliste_achtet_auf_die_schutzregeln(monkeypatch):
    """Urlaub, Welpenschutz und fehlende Bewertbarkeit schützen auch in der API.

    Vorher prüfte build_warning_candidates nur `score < STRIKE_THRESHOLD`.
    Nachgestellt standen damit ein Urlauber, ein Welpenschutz-Neuling und ein
    Rückkehrer ohne wertbaren Krieg in der Liste – und die geht über
    _prefetch.json in full_auto.py und wird dort zu STRIKE.
    """
    spieler = {
        "#URL": _spieler("ImUrlaub", is_urlaub=True),
        "#NEU": _spieler("Neuling", wars_in_window=1),
        "#RUE": _spieler("Rueckkehrer", score_bewertbar=False),
        "#ECH": _spieler("Echt schwach", score=30.0),
    }
    monkeypatch.setattr(services, "build_players_enriched", lambda: spieler)

    namen = {k["name"] for k in services.build_warning_candidates()}
    assert namen == {"Echt schwach"}, f"unerwartete Liste: {namen}"


def test_verwarnungsliste_schweigt_in_der_karenzzeit(monkeypatch):
    """Während der Karenzzeit gibt es Bewertung, aber keine Maßnahme.

    Die API kannte die Karenzzeit nicht. Sie lief bis 20.10.2026 – in der
    ganzen Zeit meldete die API Verwarnungen, die der Batch nicht ausführte.
    """
    import config

    monkeypatch.setattr(services, "build_players_enriched",
                        lambda: {"#ECH": _spieler("Echt schwach", score=30.0)})
    monkeypatch.setattr(config, "STRIKES_AUSGESETZT_BIS", "2099-12-31")
    assert services.build_warning_candidates() == []

    monkeypatch.setattr(config, "STRIKES_AUSGESETZT_BIS", None)
    assert len(services.build_warning_candidates()) == 1, \
        "ohne Karenzzeit muss die Verwarnung erscheinen – sonst prüft der Test nichts"


def test_schutzfelder_kommen_aus_der_zustandsdatei():
    """is_urlaub und score_bewertbar müssen durchgereicht werden.

    Sonst greifen in build_warning_candidates immer die Vorgabewerte
    (False / True) und die Schutzregeln feuern in Produktion nie.
    """
    import ast
    import inspect

    quelle = inspect.getsource(services.build_players_enriched)
    for feld in ("is_urlaub", "score_bewertbar"):
        assert f'"{feld}": stat_entry.get("{feld}"' in quelle, \
            f"{feld} wird nicht aus player_stats.json gelesen"


# ── Prognose erfindet keine Effizienz ──────────────────────────────────────


def test_prognose_ohne_gespielte_decks_erfindet_keine_zahl(monkeypatch):
    """Vorher fiel avg_fame_per_deck auf 150 zurück und projizierte damit.

    Das Ergebnis sah nach Rechnung aus, war aber eine erfundene Zahl – wie der
    "periodPoints or sum(fame)"-Rückfall. Am Kriegstag-Morgen, bevor jemand
    gespielt hat, stand dort eine Hochrechnung ohne jede Datengrundlage.
    """
    from app.routes import war as war_routes

    teilnehmer = [{"tag": "#A", "name": "A", "decksUsedToday": 0, "fame": 0},
                  {"tag": "#B", "name": "B", "decksUsedToday": 0, "fame": 0}]
    rennen = {
        "state": "warDay",
        "clan": {"tag": war_routes.CLAN_TAG_RAW, "fame": 0, "participants": teilnehmer},
        "clans": [{"tag": war_routes.CLAN_TAG_RAW, "name": "HAMBURG", "fame": 0,
                   "participants": teilnehmer},
                  {"tag": "#X", "name": "Gegner", "fame": 4000, "participants": []}],
    }
    monkeypatch.setattr(war_routes, "fetch_currentriverrace", lambda: rennen)

    prognose = war_routes.war_status()["prognose"]
    assert prognose["moeglich"] is False
    assert prognose["avg_fame_per_deck"] is None, \
        f"erfundene Effizienz: {prognose['avg_fame_per_deck']}"
    assert prognose["projected_fame"] is None
    assert "keine Prognose" in prognose["verdict"]

    # Gegenprobe im selben Test: mit gespielten Decks rechnet sie wieder.
    teilnehmer[0]["decksUsedToday"] = 4
    rennen["clans"][0]["fame"] = rennen["clan"]["fame"] = 800
    prognose = war_routes.war_status()["prognose"]
    assert prognose["moeglich"] is True
    assert prognose["avg_fame_per_deck"] == 200


def test_prognose_endpunkt_laeuft(monkeypatch):
    """/war/prognose endete vom 11.12. an in einem NameError.

    Die Grenzen PROGNOSE_EFF_* zogen nach config.py um, der Import hier nicht.
    Getestet war nur /war/status – deshalb fiel es niemandem auf.
    """
    from app.routes import war as war_routes

    def clan(tag, name, medaillen, decks, mitglieder=50):
        teilnehmer, rest = [], decks
        for i in range(mitglieder):
            d = min(4, rest)
            rest -= d
            teilnehmer.append({"tag": f"{tag}{i}", "name": f"S{i}", "fame": 0,
                               "decksUsedToday": d, "decksUsed": d})
        return {"tag": tag, "name": name, "periodPoints": medaillen, "clanScore": 3000,
                "participants": teilnehmer}

    rennen = {"state": "full", "periodType": "warDay",
              "clans": [clan(war_routes.CLAN_TAG_RAW, "HAMBURG", 25000, 150),
                        clan("#X", "Gegner", 12000, 120)]}
    monkeypatch.setattr(war_routes, "cr_api_get", lambda pfad: rennen)

    erg = war_routes.war_prognose()
    assert erg.get("fazit"), erg
    # Worst Case: wir am unteren, der Gegner am oberen Rand – 28.750 gegen 32.000.
    assert "Worst Case Platz 2" in erg["fazit"], erg["fazit"]
