import threading
import time
from typing import Any, Dict, List

from app.utils import normalize_name
from app.promotion import ist_befoerderungsreif, befoerderungs_details
from app.verwarnung import verwarnungs_gruende, massnahmen_details
from app.data import (
    load_current_players, load_donations_map, latest_score_map,
    load_player_stats, strikes_for_player,
    load_clan_kennzahlen,
)
from config import (
    STRIKE_THRESHOLD, PROMOTION_FAME_MIN,
    DROPPER_THRESHOLD, MIN_PARTICIPATION,
    BADGE_STARK_SCORE, BADGE_STARK_FAME,
    BADGE_STABIL_SCORE, BADGE_STABIL_FAME,
    TIER_SOLIDE, PROMOTION_DONATIONS_MIN,
)

_players_cache: Dict[str, Any] = {}
_players_cache_ts: float = 0.0
_CACHE_TTL = 30.0
_players_cache_lock = threading.Lock()


def score_ampel(score: float) -> str:
    """Die Score-Ampel – eine Definition fuer die ganze API.

    Es gab drei: compute_trend nahm TIER_SOLIDE (75), der Verlaufs-Endpunkt in
    app/routes/player.py eine fest verdrahtete 80 (das ist
    SMART_STARK_THRESHOLD, kein Tier-Wert). Score 75–79 war damit im Trend
    gruen und im Verlauf gelb – dieselbe Woche desselben Spielers, zwei Farben.

    Die Trend-Punkte auf der WEBSITE messen bewusst etwas anderes: dort steht
    je Krieg die Deck-Quote (gruen ab 90 % gespielt), nicht der Score. Gleiches
    Symbol, anderer Gegenstand – auf der Seite im Legenden-Block erklaert.
    """
    if score >= TIER_SOLIDE:
        return "🟢"
    if score >= STRIKE_THRESHOLD:
        return "🟡"
    return "🔴"


def compute_trend(scores: List[float]) -> str:
    return "".join(score_ampel(s) for s in scores[-6:])


# compute_streak() ist entfallen. Sie zaehlte Wochen mit Score >= 100 – das hat
# nie jemand erreicht (Hoechstwert ueber 278 Eintraege der Score-Historie: 94,67;
# fuer 100 braeuchte es 225 Fame/Deck). Die API meldete deshalb fuer alle 0,
# waehrend auf der Website 33 Spieler das 🔥-Abzeichen trugen – gleicher Name,
# andere Kennzahl. Den Streak definiert jetzt Master_Auswertung_GitHub.py
# (alle 16 Decks in jedem gewerteten Krieg, mind. 3) und exportiert ihn nach
# player_stats.json; hier wird er nur noch gelesen.


def get_focus_badge(score: float, fame_per_deck: float, participation_count: int) -> Dict[str, str]:
    if participation_count <= MIN_PARTICIPATION:
        return {
            "badge": "🌱 neu dabei",
            "label": "NEWCOMER",
            "description": "Noch im Welpenschutz – gilt nur für den ersten Clankrieg",
        }
    if score >= BADGE_STARK_SCORE and fame_per_deck >= BADGE_STARK_FAME:
        return {
            "badge": "⭐ stark",
            "label": "STARK",
            "description": "Sehr starke Leistung in Krieg und Deck-Qualität",
        }
    if score >= BADGE_STABIL_SCORE and fame_per_deck >= BADGE_STABIL_FAME:
        return {
            "badge": "🛡️ stabil",
            "label": "STABIL",
            "description": "Solider und verlässlicher Mitspieler",
        }
    if fame_per_deck < DROPPER_THRESHOLD and participation_count > MIN_PARTICIPATION:
        return {
            "badge": "⚠️ ausbaufähig",
            "label": "DROPPER",
            "description": "Niedrige Punkte pro Deck – Deck-Qualität verbessern",
        }
    return {
        "badge": "👀 auffällig",
        "label": "WATCH",
        "description": "Im Auge behalten",
    }


def krieg_laeuft_jetzt() -> bool:
    """Laeuft gerade ein Clankrieg? Antwort kommt aus dem Batch-Lauf.

    Die API hat keinen eigenen Zugriff auf den Kriegszustand, und `fame` in
    player_stats.json stammt immer aus dem letzten Lauf. Ohne diese Pruefung
    galt die Fame des vergangenen Krieges am Trainingstag als aktuelle
    Leistung. Fehlt die Angabe, lautet die Antwort False: keine Empfehlung
    ist besser als eine auf abgelaufenen Zahlen.
    """
    return bool(load_clan_kennzahlen().get("krieg_laeuft", False))


def build_massnahmen_status(p: Dict[str, Any]) -> Dict[str, Any]:
    """Gegenstueck zu build_promotion_status: wohin laeuft es fuer diesen Spieler?

    Die Regel steht in app/verwarnung.py, damit Empfehlung und Wochenlauf nicht
    auseinanderlaufen. Bis 12/2026 gab es nur die positive Richtung als
    Empfehlung; auf dieser Seite entstand ein Text erst, nachdem die Massnahme
    schon gebucht war.

    `fehlende_decks` bleibt None, wenn die Deckzahlen nicht vorliegen - die
    API liest sie aus player_stats.json, wo sie erst seit 12/2026 stehen.
    """
    deck_quote = p.get("deck_quote") or {}
    return massnahmen_details(
        role=p.get("role", "member"),
        score=p.get("score", 0),
        strikes=p.get("strikes", 0),
        is_urlaub=p.get("is_urlaub", False),
        score_bewertbar=p.get("score_bewertbar", True),
        wars_in_window=p.get("wars_in_window", 0),
        decks=deck_quote.get("decks", 0),
        moeglich=deck_quote.get("moeglich", 0),
        qualitaet=p.get("qualitaet", 0.0),
    )


def build_promotion_status(p: Dict[str, Any]) -> Dict[str, Any]:
    # Die Regel selbst steht in app/promotion.py - einmal fuer Website, API und
    # Pipeline. Vorher verlangte diese Funktion zusaetzlich 50 Spenden, die
    # Website dagegen nur die Fame: dieselbe Person war hier nicht und dort doch
    # befoerderungsreif.
    score = p.get("score", 0)
    fame = p.get("fame", 0)
    donations = p.get("donations", 0)
    strikes = p.get("strikes", 0)
    role = normalize_name(p.get("role", "member"))

    details = befoerderungs_details(fame, strikes, role, krieg_laeuft_jetzt())
    missing_fame = details["missing_fame"]
    # Spenden sind keine Huerde mehr, werden aber weiter ausgewiesen.
    missing_donations = max(0, PROMOTION_DONATIONS_MIN - donations)

    eligible = details["eligible"]
    fame_progress = details["fame_progress"]
    donation_progress = min(100.0, round(donations / PROMOTION_DONATIONS_MIN * 100, 1)) if PROMOTION_DONATIONS_MIN else 100.0
    strike_ok = details["strike_ok"]
    overall_progress = details["overall_progress"]

    # "missing" nennt nur, was die Beförderung wirklich blockiert. Die Spenden
    # standen hier, als sie noch eine Hürde waren – sie weiter aufzuführen
    # hieße, einen Grund zu nennen, der keiner mehr ist. Sie bleiben als
    # eigenes Feld (donations / donation_progress_pct) in der Antwort.
    missing_items = []
    if not details["krieg_laeuft"]:
        missing_items.append("kein laufender Clankrieg")
    if missing_fame > 0:
        missing_items.append(f"{missing_fame} Fame fehlen")
    if strikes > 0:
        missing_items.append(f"{strikes} Strike(s) vorhanden")

    return {
        "eligible": eligible,
        "current_role": p.get("role", "member"),
        "score": score,
        "fame": fame,
        "fame_progress_pct": fame_progress,
        # Alter Feldname bleibt erhalten, damit bestehende Frontend-/KI-Aufrufe
        # nicht ins Leere greifen – er trägt jetzt den Fame-Fortschritt.
        "score_progress_pct": fame_progress,
        "donations": donations,
        "donation_progress_pct": donation_progress,
        "strikes": strikes,
        "strike_free": strike_ok,
        "overall_progress_pct": overall_progress,
        "missing": missing_items,
        "summary": (
            "Bereit für Beförderung zu Elder! 🎉"
            if eligible
            else ("Fehlt: " + "; ".join(missing_items) if missing_items else "Bereits befördert oder nicht geeignet")
        ),
    }


def calculate_teamplay_score_from_stats(players: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(players)
    if total == 0:
        return {"score": 0, "donors": 0, "leecher": 0, "sleeper": 0, "signal": "unbekannt", "total_players": 0}

    donors = sum(1 for p in players if p.get("donations", 0) > 0)
    leecher = sum(
        1 for p in players
        if p.get("donations", 0) == 0
        and p.get("donations_received", 0) > 0
        and p.get("participation_count", 0) > MIN_PARTICIPATION
    )
    sleeper = sum(1 for p in players if p.get("donations", 0) == 0 and p.get("donations_received", 0) == 0)

    donor_share = (donors / total) * 100
    leecher_share = (leecher / total) * 100
    sleeper_share = (sleeper / total) * 100

    score = round(max(0, min(100, donor_share - (leecher_share * 0.7) - (sleeper_share * 0.3))))
    signal = "sehr gut 🟢" if score >= 60 else "okay 🟡" if score >= 35 else "kritisch 🔴"

    return {
        "score": score,
        "signal": signal,
        "donors": donors,
        "leecher": leecher,
        "sleeper": sleeper,
        "total_players": total,
        "donor_share_pct": round(donor_share, 1),
        "leecher_share_pct": round(leecher_share, 1),
        "sleeper_share_pct": round(sleeper_share, 1),
    }


def build_players_enriched() -> Dict[str, Dict[str, Any]]:
    global _players_cache, _players_cache_ts
    with _players_cache_lock:
        if _players_cache and (time.monotonic() - _players_cache_ts) < _CACHE_TTL:
            return _players_cache

        members = load_current_players()
        donations = load_donations_map()
        scores = latest_score_map()
        stats = load_player_stats()
        enriched: Dict[str, Dict[str, Any]] = {}
        for tag, base in members.items():
            score_entry = scores.get(normalize_name(base.get("name"))) or {}
            donation_entry = donations.get(tag, {"donations": 0, "received": 0})
            stat_entry = stats.get(tag, {})
            enriched[tag] = {
                **base,
                "donations": stat_entry.get("donations", donation_entry.get("donations", 0)),
                "donations_received": stat_entry.get("donations_received", donation_entry.get("received", 0)),
                "score": stat_entry.get("score", score_entry.get("score", 0.0)),
                "trophies": stat_entry.get("trophies", score_entry.get("trophies", 0)),
                "score_date": score_entry.get("date"),
                "strikes": strikes_for_player(tag, base.get("name", "")),
                # Fame im laufenden Krieg – Grundlage der Beförderung (PROMOTION_FAME_MIN).
                "fame": stat_entry.get("fame", 0),
                "fame_per_deck": stat_entry.get("fame_per_deck", 0),
                "war_points_total": stat_entry.get("war_points_total", 0),
                "wars_with_participation": stat_entry.get("participation_count", 0),
                "wars_in_history_window": stat_entry.get("wars_in_window", 0),
                "participation_count": stat_entry.get("participation_count", 0),
                "total_decks": stat_entry.get("total_decks", 0),
                "wars_in_window": stat_entry.get("wars_in_window", 0),
                # Vom Batch berechnet, siehe Hinweis bei compute_streak oben.
                "streak": stat_entry.get("streak", 0),
                # Schutzregeln. Ohne diese beiden Felder greifen in
                # build_warning_candidates immer die Vorgabewerte, und die
                # Liste meldet wieder Urlauber und Spieler ohne wertbaren Krieg.
                "is_urlaub": stat_entry.get("is_urlaub", False),
                "score_bewertbar": stat_entry.get("score_bewertbar", True),
                # Fuer decks_bis_zur_grenze in build_massnahmen_status.
                "deck_quote": stat_entry.get("deck_quote") or {},
                "qualitaet": stat_entry.get("qualitaet", 0.0),
            }
        _players_cache = enriched
        _players_cache_ts = time.monotonic()
        return enriched


def build_warning_candidates() -> List[Dict[str, Any]]:
    players = build_players_enriched()
    out: List[Dict[str, Any]] = []
    for tag, p in players.items():
        # Gemeinsame Regel, siehe app/verwarnung.py. Vorher prueffte diese
        # Funktion nur den Score und meldete damit Urlauber,
        # Welpenschutz-Neulinge und Rueckkehrer ohne wertbaren Krieg – und
        # das auch mitten in der Karenzzeit. Die Website verwarnt keinen davon.
        reasons = verwarnungs_gruende(
            score=p["score"],
            is_urlaub=p.get("is_urlaub", False),
            score_bewertbar=p.get("score_bewertbar", True),
            wars_in_window=p.get("wars_in_window", 0),
            strikes=p["strikes"],
        )
        if reasons:
            _details = build_massnahmen_status(p)
            out.append({
                "name": p["name"],
                "tag": tag,
                "role": p["role"],
                "score": p["score"],
                "donations": p["donations"],
                "donations_received": p["donations_received"],
                "trophies": p["trophies"],
                "strikes": p["strikes"],
                "fame": p.get("fame", 0),
                "reason": "; ".join(reasons),
                # Welche Massnahme es waere und was bis zur Grenze fehlt -
                # dasselbe, was die Leitungskarte im Bericht zeigt.
                "massnahme": _details["massnahme"],
                "fehlende_decks": _details["fehlende_decks"],
                "abstand_zur_grenze": _details["abstand_zur_grenze"],
                "recommended_action": "warning",
            })
    return sorted(out, key=lambda x: (x["score"], -x["strikes"], x["donations"]))


def build_promotion_candidates() -> List[Dict[str, Any]]:
    players = build_players_enriched()
    _krieg = krieg_laeuft_jetzt()
    out: List[Dict[str, Any]] = []
    for tag, p in players.items():
        role = normalize_name(p.get("role", "member"))
        if role not in {"member", "mitglied", ""}:
            continue
        # Gemeinsame Regel, siehe app/promotion.py. Spenden sperren nicht mehr.
        if not ist_befoerderungsreif(p.get("fame", 0), p["strikes"], role, _krieg):
            continue
        out.append({
            "name": p["name"],
            "tag": tag,
            "current_role": p.get("role", "member"),
            "score": p["score"],
            "fame": p.get("fame", 0),
            "donations": p["donations"],
            "donations_received": p["donations_received"],
            "trophies": p["trophies"],
            "recommended_action": "promote_to_elder",
        })
    return sorted(out, key=lambda x: (-x["score"], -x["donations"], -x["trophies"]))
