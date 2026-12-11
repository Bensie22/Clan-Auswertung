"""Die Beförderungsregel – einmal, für alle Aufrufer.

Mitglied → Ältester hängt an genau zwei Bedingungen:

  1. mindestens ``PROMOTION_FAME_MIN`` Fame im **laufenden** Clankrieg,
  2. keine aktive Verwarnung.

Spenden sind absichtlich keine Hürde. Sie sind eine eigene Leistung, und wer
2.800 Fame erreicht und keine Verwarnung hat, soll nicht an 49 statt 50
Spenden scheitern. ``PROMOTION_DONATIONS_MIN`` bleibt in der config, weil die
Spenden weiter angezeigt und ausgewertet werden – nur nicht als Sperre.

Der Gesamt-Score ist hier ebenfalls kein Kriterium. Er schaut auf frühere
Kriege und taugt für die langfristige Zuverlässigkeit, nicht als zweite
Beförderungsschwelle. (Die alte Kennzahl ``PROMOTION_SCORE_MIN`` wurde im
August 2026 genau deshalb entfernt.)

Warum dieses Modul existiert: Die Regel stand vierfach im Repo, in drei
verschiedenen Fassungen. Die Website prüfte nur die Fame – ein Mitglied mit
2.800 Fame **und** einer Verwarnung bekam dort gleichzeitig "➔ BEFÖRDERN" und
eine Verwarnung angezeigt. Die API verlangte zusätzlich 50 Spenden, die
Pipeline nicht. Und keine der vier Fassungen prüfte, ob überhaupt ein Krieg
läuft: Die Fame steht nach dem Krieg weiter in ``player_stats.json`` und
rutschte am Trainingstag als aktuelle Leistung durch.
"""
from __future__ import annotations

from typing import Any, Dict

from config import PROMOTION_FAME_MIN


def ist_befoerderungsreif(fame: float, strikes: int, role: str,
                          krieg_laeuft: bool) -> bool:
    """True, wenn jetzt eine Beförderung empfohlen wird.

    ``krieg_laeuft`` ist bewusst ein Pflichtargument: Ohne laufenden Krieg gibt
    es keine Empfehlung, weil die Fame dann aus dem letzten Krieg stammt. Wer
    den Wert nicht kennt, soll zu dieser Entscheidung gezwungen werden, statt
    stillschweigend den alten Stand zu melden.
    """
    if not krieg_laeuft:
        return False
    return (
        str(role).strip().lower() in {"member", "mitglied", ""}
        and float(fame or 0) >= PROMOTION_FAME_MIN
        and int(strikes or 0) == 0
    )


def befoerderungs_details(fame: float, strikes: int, role: str,
                          krieg_laeuft: bool) -> Dict[str, Any]:
    """Dieselbe Regel, plus was noch fehlt – für API und Coaching-Texte."""
    fame = float(fame or 0)
    strikes = int(strikes or 0)
    ist_mitglied = str(role).strip().lower() in {"member", "mitglied", ""}

    fehlende_fame = max(0, round(PROMOTION_FAME_MIN - fame))
    fame_fortschritt = (min(100.0, round(fame / PROMOTION_FAME_MIN * 100, 1))
                        if PROMOTION_FAME_MIN else 100.0)

    fehlt = []
    if not krieg_laeuft:
        fehlt.append("kein laufender Clankrieg")
    if not ist_mitglied:
        fehlt.append("keine Mitglieds-Rolle")
    if fehlende_fame > 0:
        fehlt.append(f"{fehlende_fame} Fame")
    if strikes > 0:
        fehlt.append("aktive Verwarnung")

    return {
        "eligible": ist_befoerderungsreif(fame, strikes, role, krieg_laeuft),
        "krieg_laeuft": bool(krieg_laeuft),
        "fame": fame,
        "fame_required": PROMOTION_FAME_MIN,
        "missing_fame": fehlende_fame,
        "fame_progress": fame_fortschritt,
        "strikes": strikes,
        "strike_ok": strikes == 0,
        # Ohne laufenden Krieg ist der Fortschritt keine Aussage ueber die
        # Leistung, sondern ueber einen abgelaufenen Krieg - deshalb 0.
        "overall_progress": (round((fame_fortschritt + (100.0 if strikes == 0 else 0.0)) / 2, 1)
                             if krieg_laeuft else 0.0),
        "missing_items": fehlt,
    }
