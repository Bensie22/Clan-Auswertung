import json
import sys
from config import STRIKE_THRESHOLD, PROMOTION_FAME_MIN
from app.promotion import ist_befoerderungsreif

PRIORITY = {
    "OK": 1,
    "TOP": 2,
    "STRIKE": 4,
    "KEINE_TEILNAHME": 4,
    "STRIKE_ESKALATION": 5,
}

def classify_player(p, krieg_laeuft: bool):
    # Verwarnungen haengen weiter am Wochen-Score, "TOP" (Beförderung) dagegen am Fame
    # des laufenden Krieges – das ist seit 08/2026 die einzige Beförderungs-Kennzahl.
    score = p.get("score", 0)
    fame = p.get("fame", 0)
    strikes = p.get("strikes", 0)
    role = p.get("role", "")

    if score == 0:
        return "KEINE_TEILNAHME", PRIORITY["KEINE_TEILNAHME"]

    if score < STRIKE_THRESHOLD:
        if strikes >= 1:
            return "STRIKE_ESKALATION", PRIORITY["STRIKE_ESKALATION"]
        return "STRIKE", PRIORITY["STRIKE"]

    # Regel steht in app/promotion.py. Ohne laufenden Krieg keine Empfehlung:
    # die Fame im Datensatz stammt dann aus dem vergangenen Krieg.
    if ist_befoerderungsreif(fame, strikes, role, krieg_laeuft):
        return "TOP", PRIORITY["TOP"]

    return "OK", PRIORITY["OK"]

def run():
    try:
        with open("_prefetch.json", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"[ERROR] _prefetch.json nicht lesbar: {e}")
        sys.exit(1)

    warnings   = data.get("warnings", {})
    promotions = data.get("promotions", {})
    # Fehlt der Schluessel (alter Prefetch-Stand), gilt "kein Krieg": dann gibt
    # es keine Beförderungsempfehlung, statt einer auf abgelaufenen Zahlen.
    krieg_laeuft = bool(data.get("krieg_laeuft", False))
    events = []

    for p in warnings.get("players", []):
        scenario, priority = classify_player(p, krieg_laeuft)
        events.append({
            "name": p["name"],
            "scenario": scenario,
            "priority": priority
        })

    for p in promotions.get("players", []):
        events.append({
            "name": p["name"],
            "scenario": "TOP",
            "priority": PRIORITY["TOP"]
        })

    events = sorted(events, key=lambda x: x["priority"], reverse=True)

    with open("full_auto_output.json", "w", encoding="utf-8") as f:
        json.dump(events, f, indent=2, ensure_ascii=False)

    print("FULL AUTO DONE")

if __name__ == "__main__":
    run()
