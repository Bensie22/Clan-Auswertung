import json
import sys
from config import STRIKE_THRESHOLD, PROMOTION_FAME_MIN
from app.verwarnung import ist_rauswurf_kandidat
from app.promotion import ist_befoerderungsreif


def build_remove_entry(player: dict) -> dict:
    return {
        "name": player.get("name"),
        "player_tag": player.get("tag"),
        "role": player.get("role"),
        "score": player.get("score", 0),
        "strikes": player.get("strikes", 0),
        "donations": player.get("donations", 0),
        "participation_count": player.get("participation_count", 0),
        "trend": player.get("trend", ""),
        "reason": f"Score unter {STRIKE_THRESHOLD}",
        "recommended_action": "kick_review"
    }


def build_core_entry(player: dict) -> dict:
    return {
        "name": player.get("name"),
        "player_tag": player.get("tag"),
        "role": player.get("role"),
        "score": player.get("score", 0),
        "fame": player.get("fame", 0),
        "strikes": player.get("strikes", 0),
        "donations": player.get("donations", 0),
        "participation_count": player.get("participation_count", 0),
        "trend": player.get("trend", ""),
        "reason": f"Fame über {PROMOTION_FAME_MIN}",
        "recommended_action": "promote_review"
    }


def is_promotable(player: dict, krieg_laeuft: bool) -> bool:
    # Regel steht in app/promotion.py - einmal fuer Website, API und Pipeline.
    return ist_befoerderungsreif(
        player.get("fame", 0), player.get("strikes", 0),
        player.get("role", ""), krieg_laeuft)


def run():
    try:
        with open("_prefetch.json", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"[ERROR] _prefetch.json nicht lesbar: {e}")
        sys.exit(1)

    players = data.get("leaderboard", {}).get("players", [])
    # Fehlt der Schluessel (alter Prefetch-Stand), gilt "kein Krieg": dann gibt
    # es keine Beförderungsempfehlung, statt einer auf abgelaufenen Zahlen.
    krieg_laeuft = bool(data.get("krieg_laeuft", False))

    decisions = {
        "generated_from": "_prefetch.json",
        "remove": [],
        "core": []
    }

    for player in players:
        score = float(player.get("score", 0) or 0)

        # Gemeinsame Regel, siehe app/verwarnung.py. Vorher stand hier
        # score < KICK_THRESHOLD ohne jede Schutzregel: der Rauswurf wurde
        # genau fuer Urlauber, Welpenschutz-Neulinge und Rueckkehrer ohne
        # wertbaren Krieg empfohlen - und nicht fuer die Mitglieder, die der
        # Wochenlauf tatsaechlich verabschiedet.
        if ist_rauswurf_kandidat(
            role=player.get("role", ""),
            score=score,
            strikes=int(player.get("strikes", 0) or 0),
            is_urlaub=bool(player.get("is_urlaub", False)),
            score_bewertbar=bool(player.get("score_bewertbar", True)),
            wars_in_window=int(player.get("wars_in_window", 0) or 0),
        ):
            decisions["remove"].append(build_remove_entry(player))
        elif is_promotable(player, krieg_laeuft):
            decisions["core"].append(build_core_entry(player))

    decisions["remove"].sort(key=lambda p: (p["score"], -p["strikes"]))
    decisions["core"].sort(key=lambda p: (-p["fame"], p["strikes"], -p["donations"]))

    with open("commander_output.json", "w", encoding="utf-8") as f:
        json.dump(decisions, f, indent=2, ensure_ascii=False)

    print("COMMANDER DONE")


if __name__ == "__main__":
    run()
