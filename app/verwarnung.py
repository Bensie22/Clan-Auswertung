"""Die Verwarnungsregel und die Karenzzeit – einmal, für alle Aufrufer.

Bis 12/2026 entschied der Batch über Verwarnungen nach vier Bedingungen, die
API-Kandidatenliste dagegen nach einer einzigen (`score < STRIKE_THRESHOLD`).
Folge, nachgestellt: Spieler im Urlaub, Neulinge im Welpenschutz und
Rückkehrer ohne wertbaren Krieg standen in der API-Verwarnungsliste, obwohl
die Regeln sie ausdrücklich schützen. Und weil die API die Karenzzeit nicht
kannte, meldete sie auch während der ganzen Karenzzeit Verwarnungen.

Die Liste bleibt nicht in der API: sie geht über `_prefetch.json` in
`full_auto.py` und wird dort zu STRIKE / STRIKE_ESKALATION.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import config
from config import (MIN_PARTICIPATION, SCORE_GEWICHT_ERFUELLUNG,
                    SCORE_GEWICHT_QUALITAET, SCORE_MODELL_ERFUELLUNG,
                    STRIKE_THRESHOLD, VORWARNUNG_BAND)


def karenzzeit_aktiv(heute=None) -> tuple[bool, str]:
    """Laeuft gerade eine Karenzzeit, in der keine Massnahmen ausgefuehrt werden?

    Gibt (aktiv, Stichtag als TT.MM.JJJJ) zurueck. Nach einer Regelaenderung
    wird die neue Bewertung sofort angezeigt, aber niemand wird automatisch
    degradiert oder entfernt – sonst trifft es Leute fuer Verhalten, das unter
    den alten Regeln in Ordnung war. Laeuft von selbst ab.
    """
    # Bewusst config.X und nicht der importierte Name: so gibt es genau EINEN
    # Ort, an dem der Stichtag steht und an dem Tests ihn setzen. Als die
    # Funktion hierher zog, patchten die Tests noch den Batch – und der Batch
    # selbst braucht die Konstante seitdem nicht mehr.
    bis = config.STRIKES_AUSGESETZT_BIS
    if not bis:
        return False, ""
    try:
        stichtag = datetime.strptime(bis, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        print(f"⚠️ STRIKES_AUSGESETZT_BIS ist kein Datum (JJJJ-MM-TT): {bis!r} "
              f"– Karenzzeit wird ignoriert.")
        return False, ""
    if heute is None:
        heute = datetime.now(ZoneInfo("Europe/Berlin")).date()
    return heute <= stichtag, stichtag.strftime("%d.%m.%Y")


def verwarnungs_gruende(score: float, is_urlaub: bool, score_bewertbar: bool,
                        wars_in_window: int, strikes: int) -> List[str]:
    """Nennt die Gruende fuer eine Verwarnung – leere Liste heisst: keine.

    Die Reihenfolge der Pruefungen entspricht der im Batch: zuerst die
    Schutzregeln, dann der Score.
    """
    aktiv, bis = karenzzeit_aktiv()
    if aktiv:
        return []                      # Karenzzeit: Bewertung ja, Massnahme nein
    if is_urlaub:
        return []                      # abgemeldet, zaehlt nicht in die Clanwerte
    if not score_bewertbar:
        return []                      # kein wertbarer Krieg, der Score ist Artefakt
    if wars_in_window <= MIN_PARTICIPATION:
        return []                      # Welpenschutz

    gruende: List[str] = []
    if score < STRIKE_THRESHOLD:
        gruende.append(f"Score unter {STRIKE_THRESHOLD}")
    if int(strikes or 0) >= 1:
        gruende.append("interner Hinweis vorhanden")
    return gruende


def ist_verwarnbar(score: float, is_urlaub: bool, score_bewertbar: bool,
                   wars_in_window: int, strikes: int = 0) -> bool:
    return bool(verwarnungs_gruende(score, is_urlaub, score_bewertbar,
                                    wars_in_window, strikes))


# Rangstufen, die statt einer Verabschiedung eine Degradierung bekommen –
# die "zweite Chance" aus dem Regelwerk. Ein Mitglied hat diese Stufe nicht.
RAENGE_MIT_DEGRADIERUNG = {"leader", "coleader", "elder", "anführer", "vize", "ältester"}

# Nur diese Rollen fuehren zu einer Verabschiedung. Ein unbekannter oder leerer
# Rollenwert bekommt KEINE Massnahme: der alte Batch-Code reagierte auf
# raw_role == "member" und liess alles andere stillschweigend liegen, und ein
# Rauswurf wegen eines Datenfehlers waere die teuerste Art, das zu "verbessern".
RAENGE_MIT_RAUSWURF = {"member", "mitglied"}


def massnahme_fuer(role: str, score: float, strikes: int, is_urlaub: bool,
                   score_bewertbar: bool, wars_in_window: int) -> Optional[str]:
    """Welche Massnahme steht an? None / "degradierung" / "rauswurf".

    Das ist die Regel, die `Master_Auswertung_GitHub.py` im Wochenlauf
    ausfuehrt – und die bis 12/2026 in `commander_mode.py` eine andere war:
    dort entschied `score < KICK_THRESHOLD` (40) ohne jede Schutzregel. Beide
    Richtungen waren falsch. Nachgestellt empfahl commander_mode den
    Rauswurf fuer einen Urlauber (Score 12), einen Neuling im Welpenschutz
    (20) und einen Rueckkehrer ohne wertbaren Krieg (8) – und NICHT fuer das
    Mitglied mit Score 45, das der Batch tatsaechlich verabschiedet.

    Die Grenze ist STRIKE_THRESHOLD, nicht KICK_THRESHOLD: wer eine
    Verwarnung traegt, steht auf der Liste. Ob die Verabschiedung erst bei
    einem niedrigeren Score greifen soll, ist eine Regelfrage fuer die
    Clanleitung – sie waere hier eine Zeile, nicht an drei Orten.
    """
    if not verwarnungs_gruende(score, is_urlaub, score_bewertbar,
                               wars_in_window, strikes):
        return None
    _rolle = str(role).strip().lower()
    if _rolle in RAENGE_MIT_DEGRADIERUNG:
        return "degradierung"
    if _rolle in RAENGE_MIT_RAUSWURF:
        return "rauswurf"
    return None


def ist_rauswurf_kandidat(role: str, score: float, strikes: int, is_urlaub: bool,
                          score_bewertbar: bool, wars_in_window: int) -> bool:
    return massnahme_fuer(role, score, strikes, is_urlaub,
                          score_bewertbar, wars_in_window) == "rauswurf"


def folge_fuer_rang(role: str) -> Optional[str]:
    """Welche Folge haette eine Verwarnung fuer diesen Rang – ohne Schutzpruefung.

    Getrennt von massnahme_fuer, damit die Leitung auch bei einem geschuetzten
    Spieler sieht, worauf es hinauslaufen WUERDE ("waere ein Rauswurf, ist aber
    im Urlaub abgemeldet"). Das ist der Punkt einer Empfehlung: nicht nur wer
    jetzt dran ist, sondern wohin es laeuft.
    """
    _rolle = str(role).strip().lower()
    if _rolle in RAENGE_MIT_DEGRADIERUNG:
        return "degradierung"
    if _rolle in RAENGE_MIT_RAUSWURF:
        return "rauswurf"
    return None


def decks_bis_zur_grenze(decks: int, moeglich: int, qualitaet: float) -> Optional[int]:
    """Wie viele Decks fehlen bis STRIKE_THRESHOLD? None = nicht berechenbar.

    Das Gegenstueck zu `missing_fame` auf der Befoerderungsseite: eine Zahl,
    die man dem Spieler sagen kann. Rueckwaerts durch dasselbe Score-Modell
    gerechnet, damit Empfehlung und Bewertung nicht auseinanderlaufen.

    Nur fuer das Erfuellungsmodell. Beim alten Modell gaebe es keine ehrliche
    Antwort, also kommt None statt einer plausibel aussehenden Zahl.
    """
    if not SCORE_MODELL_ERFUELLUNG or moeglich <= 0:
        return None
    rest = STRIKE_THRESHOLD - SCORE_GEWICHT_QUALITAET * max(0.0, min(1.0, qualitaet))
    if rest <= 0:
        return 0                      # Qualitaet allein traegt schon ueber die Grenze
    noetige_quote = rest / SCORE_GEWICHT_ERFUELLUNG
    if noetige_quote > 1:
        return None                   # mit diesen Gewichten nicht erreichbar
    noetige_decks = math.ceil(noetige_quote * moeglich)
    return max(0, noetige_decks - int(decks or 0))


def massnahmen_details(role: str, score: float, strikes: int, is_urlaub: bool,
                       score_bewertbar: bool, wars_in_window: int,
                       decks: int = 0, moeglich: int = 0,
                       qualitaet: float = 0.0) -> Dict[str, Any]:
    """Alles, was die Leitung ueber eine anstehende Massnahme wissen muss.

    Spiegelbild zu `app/promotion.py::befoerderungs_details`. Es gab bisher
    nur die positive Richtung als Empfehlung: das Abzeichen "➔ BEFÖRDERN" und
    "Fast im grünen Bereich". Auf der anderen Seite entstand ein Text erst,
    nachdem der Wochenlauf die Massnahme schon gebucht hatte – wer darauf
    zulief, stand nirgends.

    `geschuetzt_durch` ist bewusst Teil der Antwort: eine Empfehlung, die
    jemanden weglaesst, ohne den Grund zu nennen, sieht wie ein Fehler aus.
    """
    aktiv, bis = karenzzeit_aktiv()
    geschuetzt: List[str] = []
    if aktiv:
        geschuetzt.append(f"Karenzzeit bis {bis}")
    if is_urlaub:
        geschuetzt.append("Urlaub (abgemeldet)")
    if not score_bewertbar:
        geschuetzt.append("kein wertbarer Krieg")
    if wars_in_window <= MIN_PARTICIPATION:
        geschuetzt.append("Welpenschutz")

    massnahme = massnahme_fuer(role, score, strikes, is_urlaub,
                               score_bewertbar, wars_in_window)
    abstand = round(float(score) - STRIKE_THRESHOLD, 2)
    return {
        "massnahme": massnahme,
        "faellig": massnahme is not None,
        # Worauf es hinauslaufen wuerde – auch wenn gerade ein Schutz greift.
        "folge_bei_massnahme": folge_fuer_rang(role),
        "gruende": verwarnungs_gruende(score, is_urlaub, score_bewertbar,
                                       wars_in_window, strikes),
        "geschuetzt_durch": geschuetzt,
        "score": round(float(score), 2),
        "strikes": int(strikes or 0),
        "grenze": STRIKE_THRESHOLD,
        "abstand_zur_grenze": abstand,
        # Knapp drueber und nicht geschuetzt: ansprechen, bevor es greift.
        "vorwarnung": (not geschuetzt and massnahme is None
                       and 0 <= abstand <= VORWARNUNG_BAND),
        "fehlende_decks": decks_bis_zur_grenze(decks, moeglich, qualitaet),
    }
