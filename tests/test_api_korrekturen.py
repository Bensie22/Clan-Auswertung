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
