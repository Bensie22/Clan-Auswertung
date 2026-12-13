# Zentrale Konfiguration – alle Score-Schwellenwerte an einem Ort
# Änderungen hier wirken sich auf alle Mode-Skripte aus.

# --- Verwarnungs- & Kick-Schwellen ---
STRIKE_THRESHOLD    = 50   # Score unter diesem Wert → Verwarnung
# ACHTUNG: Das ist NICHT die Grenze, an der tatsächlich verabschiedet wird.
# Der Wochenlauf setzt ein Mitglied auf die Verabschiedungsliste, sobald es eine
# Verwarnung trägt – also ab STRIKE_THRESHOLD. KICK_THRESHOLD lag bei 40 und
# wurde nur von commander_mode.py benutzt, das damit einen anderen Personenkreis
# vorschlug als der Batch verabschiedete. Die gemeinsame Regel steht in
# app/verwarnung.py::massnahme_fuer; dieser Wert ist nur noch Anzeige.
KICK_THRESHOLD      = 40   # nur Anzeige – die Maßnahme hängt an STRIKE_THRESHOLD

# Karenzzeit nach einer Regeländerung: Bis zu diesem Tag (einschließlich) werden
# KEINE automatischen Maßnahmen ausgeführt – keine Verwarnung, keine Degradierung,
# kein Ausschluss. Die neuen Werte sind trotzdem sofort sichtbar.
#
# Warum: Die Umstellung auf SCORE_MODELL_ERFUELLUNG bewertet zehn Wochen
# Vergangenheit rückwirkend nach Regeln, die es damals nicht gab. Wer unter den
# alten Regeln sicher war, würde sonst beim ersten Wochenlauf degradiert oder
# entfernt – nicht wegen seines Verhaltens, sondern weil wir die Messlatte
# verschoben haben. Die Karenzzeit gibt allen die Chance, den neuen Wert zu sehen
# und zu reagieren.
#
# Format "JJJJ-MM-TT" (Europe/Berlin). None = keine Karenzzeit.
# Läuft von selbst ab – nach dem Stichtag greifen die Regeln wieder normal.
STRIKES_AUSGESETZT_BIS = "2026-10-20"

# --- Beförderungs-Schwelle ---
# Maßgeblich für Beförderungen ist allein PROMOTION_FAME_MIN (weiter unten).
# Die frühere zweite Kennzahl PROMOTION_SCORE_MIN (Score >= 85) wurde im August 2026
# entfernt: Website-Badge und Pipeline haben unterschiedliche Werte gemeldet, sodass
# ein Mitglied auf der Seite "➔ BEFÖRDERN" sehen konnte, ohne in der Auswertung
# Beförderungskandidat zu sein.

# --- Smart-Mode Klassifizierung ---
SMART_RISIKO_THRESHOLD = 60   # Score unter diesem Wert → RISIKO
SMART_STARK_THRESHOLD  = 80   # Score über diesem Wert  → STARK

# --- Coaching-Stufen ---
COACHING_WARN_THRESHOLD = STRIKE_THRESHOLD  # "Mehr Teilnahme notwendig"
COACHING_MID_THRESHOLD  = 70               # "Konstanz verbessern"
# Score >= COACHING_MID_THRESHOLD → "Weiter so"

# --- Deck-Qualität ---
DROPPER_THRESHOLD  = 130   # Ø Punkte pro Deck unter diesem Wert → Hinweis

# Verteilungsampel der Spieler nach Ø Punkten pro Deck. Eigene Skala, NICHT die
# des Clan-Werts (der nutzt BADGE_STARK_FAME / BADGE_STABIL_FAME): ein einzelner
# Spieler wird milder gemessen als der Clan-Schnitt. Beide Skalen standen bis
# 12/2026 als nackte Zahlen im Code und zusätzlich viermal im Seitentext.
QUALITAET_SPIELER_GUT     = 162   # 🟢 stark ab diesem Ø Punkte-Wert
QUALITAET_SPIELER_SOLIDE  = 130   # 🟡 solide ab hier, darunter 🔴 (= DROPPER_THRESHOLD)

# 🔥 Streak: So viele gewertete Kriege in Folge mit ALLEN Decks.
# Die frühere Definition "mehrere Wochen 100 % Score" war unerreichbar
# (Höchstwert über 278 Verlaufseinträge: 94,67) – siehe CLAUDE.md Regel 8.
STREAK_MIN_KRIEGE = 3

# Farbgrenzen der Deck-Quote – für die Spaltenfarbe UND die Trend-Punkte.
# Die Punkte benutzten 0.90/0.50, die Spalte 0.90/0.70: derselbe Wert, dieselbe
# Tabellenzeile, zwei Gelbgrenzen, und nur die der Spalte stand auf der Seite.
DECK_QUOTE_GUT    = 0.90   # 🟢
DECK_QUOTE_SOLIDE = 0.70   # 🟡, darunter 🔴

# Rückfall und Plausibilitätsgrenzen der Kriegsprognose (Fame pro Deck).
# Standen als nackte 160/75/250 zweimal im Code – im Batch und in
# app/routes/war.py – mit identischen Werten, aber ohne gemeinsame Quelle.
PROGNOSE_EFF_RUECKFALL = 160   # wenn kein Gegner bisher ein Deck gespielt hat
PROGNOSE_EFF_MIN       = 75    # alles verloren
PROGNOSE_EFF_MAX       = 250   # alles gewonnen

# Vorwarnbänder: wie weit über der Grenze jemand noch genannt wird.
# AUFSTIEG_BAND stand als nackte 8 im Code ("Fast im grünen Bereich").
AUFSTIEG_BAND   = 8    # Score-Punkte unter TIER_SOLIDE → "fast im grünen Bereich"
VORWARNUNG_BAND = 10   # Score-Punkte über STRIKE_THRESHOLD → "knapp über der Grenze"

MIN_PARTICIPATION  = 1     # Welpenschutz: Nur der erste Clankrieg ist geschützt

# --- Deck-Vollständigkeit (wer immer dabei ist, aber nie fertig spielt) ---
# AKTIV seit 23.08.2026. Auf False setzen, um sie abzuschalten.
# Hintergrund: Die Anwesenheit zählt pro Krieg binär – wer ein einziges Deck spielt,
# bekommt dieselben 30 Punkte wie jemand mit 16. Dadurch fällt "immer dabei, aber
# nie fertig" durch alle Netze. Diese Regel greift das gezielt auf, ohne den Score
# anzufassen.
DECK_QUOTE_REGEL_AKTIV  = True
DECK_QUOTE_MIN          = 0.85  # Quote darunter → Hinweis
# Drei Bedingungen müssen zusammenkommen, damit niemand zufällig getroffen wird:
DECK_QUOTE_MIN_KRIEGE   = 4     # erst ab so vielen gewerteten Kriegen (kleine Stichprobe)
DECK_QUOTE_MIN_FEHLEND  = 15    # und erst ab so vielen liegengelassenen Decks (Menge)

# --- Spieler-Badges ---
BADGE_STARK_SCORE  = 90    # ⭐ stark: Score-Schwelle
BADGE_STARK_FAME   = 185   # ⭐ stark: Ø Punkte-Schwelle
BADGE_STABIL_SCORE = 75    # 🛡️ stabil: Score-Schwelle
BADGE_STABIL_FAME  = 145   # 🛡️ stabil: Ø Punkte-Schwelle

# --- Tier-Grenzen ---
TIER_SEHR_STARK    = 90    # Tier: Sehr stark
TIER_SOLIDE        = 75    # Tier: Solide Basis

# --- Clan-Ampel ---
CLAN_RELIABLE_GREEN  = 85  # Zuverlässigkeit: Grün ab
CLAN_RELIABLE_YELLOW = 70  # Zuverlässigkeit: Gelb ab

# --- Beförderung ---
# Spenden-Richtwert für die Anzeige und die Coaching-Texte.
# KEINE Beförderungshürde (mehr): Spenden sind eine eigene Leistung, und wer
# die Fame erreicht und keine Verwarnung hat, soll nicht an 49 statt 50 Spenden
# scheitern. Bis 12/2026 sperrte die API hier, die Website nicht – dieselbe
# Person war in der API nicht und auf der Seite doch befoerderungsreif.
PROMOTION_DONATIONS_MIN = 50

# DIE Beförderungs-Kennzahl: Fame im laufenden Krieg.
# Die Regel selbst steht in app/promotion.py und gilt für das "➔ BEFÖRDERN"-Badge
# auf der Website, die Kandidaten der API (/coaching, /promotions) und die Pipeline
# (full_auto, commander). Zweite Bedingung dort: keine aktive Verwarnung. Und ohne
# laufenden Krieg gibt es keine Empfehlung – die Fame wäre dann die des letzten.
# Wer den Wert hier ändert, ändert ihn überall – es gibt bewusst keine zweite Schwelle mehr.
PROMOTION_FAME_MIN = 2800

# =====================================================================
# AKTIVE REGELN (freigegeben am 23.08.2026).
# Auf False setzen, um eine davon wieder abzuschalten.
# =====================================================================

# 1) Ehrlichere Skala: ein Wert statt Anwesenheit + Deck-Nutzung.
#    Erfüllung = gespielte Decks / (Kriege im Clan × 16).
#    Ein komplett verpasster Krieg zählt dadurch automatisch als 0 von 16 –
#    die Anwesenheit steckt implizit drin und muss nicht extra belohnt werden.
#    Heute schenkt die Anwesenheit 30 der 50 nötigen Punkte: Wer immer auftaucht
#    und 4 von 16 Decks spielt, landet bei 52,5 und wird nie verwarnt.
SCORE_MODELL_ERFUELLUNG   = True
SCORE_GEWICHT_ERFUELLUNG  = 80
SCORE_GEWICHT_QUALITAET   = 20

# Gewichte des alten Modells – nur wirksam, wenn SCORE_MODELL_ERFUELLUNG False ist.
# Sie standen bis 12/2026 als nackte Zahlen in der Score-Formel UND im erklärenden
# Seitentext. Von dort stammt die Angabe "50% des Scores", die im Abschnitt
# Deck-Nutzung noch monatelang nach der Umstellung zu lesen war.
SCORE_ALT_GEWICHT_DECKS        = 50
SCORE_ALT_GEWICHT_ANWESENHEIT  = 30

# 2) Konsequenzen sichtbar machen: Zahlen statt Namen.
#    Die Engagierten sehen sonst nie, dass überhaupt etwas passiert.
ZEIGE_KONSEQUENZEN_BLOCK  = True

# 3) Anerkennung für alle, die vollständig liefern (nicht nur Top 3).
ZEIGE_LEISTUNGSTRAEGER    = True
LEISTUNGSTRAEGER_QUOTE    = 0.95   # ab dieser Erfüllung gilt man als Leistungsträger

# 4) Erwartung schon beim Eintritt benennen, statt später zu korrigieren.
ZEIGE_ERWARTUNG_BEITRITT  = True
ERWARTUNG_DECKS_PRO_KRIEG = 14     # von 16

# 5) Ø Fame/Deck über ALLE abgeschlossenen Kriege statt nur der letzten 3–4.
#    Messung: Das 3-Kriege-Fenster schwankt im Schnitt um 24 Fame/Deck, bei
#    einzelnen Spielern um bis zu 39. Bei einer Badge-Grenze von 145 kippen
#    dadurch 21 von 39 Mitgliedern über die Schwelle, ohne ihr Verhalten zu
#    ändern – das ist Rauschen, keine Bewertung. Der Gesamtschnitt glättet
#    stärker (was die ursprüngliche Absicht war) und lässt sich vom Mitglied
#    im Kriegsverlauf selbst nachrechnen.
#    Der laufende Krieg bleibt in beiden Modi außen vor – er ist nicht fertig.
FAME_SCHNITT_ALLE_KRIEGE = True


# ── Laufender Krieg: EINE Quelle fuer Phase und Daten ────────────────────────
# Der laufende Krieg steht als Spalte "s_zzzcurrent_fame" im Export. Der
# Schluessel sortiert bewusst vor alle Datums-IDs (z > Ziffer), damit
# fame_columns[0] den laufenden Krieg trifft.
#
# WARUM beides hier steht: "Laeuft gerade ein Krieg?" wurde frueher aus einem
# ZWEITEN currentriverrace-Abruf abgeleitet (race_state_de == "Clankrieg").
# Zwei Abrufe derselben Ressource koennen sich widersprechen - faellt der
# Abruf fuer die Fame-Spalte aus und der fuer die Phase nicht, gilt die Fame
# des VORKRIEGS als aktuelle Leistung. Und "Clankrieg" liess das Kolosseum
# aus, obwohl dort genauso Fame gesammelt wird. Deshalb haengt die Frage
# jetzt am Vorhandensein der Live-Spalte: dieselbe Quelle, derselbe Abruf.
LIVE_RACE_ID = "zzzcurrent"
LIVE_FAME_SPALTE = f"s_{LIVE_RACE_ID}_fame"

# Supercells periodType-Werte, in denen Fame gesammelt wird.
KAMPF_PERIOD_TYPES = ("warDay", "colosseum")
# Unsere deutschen Bezeichner derselben Phasen.
KAMPFTAG_ZUSTAENDE = ("Clankrieg", "Colosseum")
# Ohne Live-Daten ist die Phase UNBEKANNT - nicht aus dem Wochentag geraten.
# Der geratene "Clankrieg" traf auf eine leere Mahnwache, und die Seite
# meldete "Alle haben gespielt", 100 % Tagesziel, obwohl niemand gespielt hatte.
KRIEGSPHASE_UNBEKANNT = "Unbekannt"

# ── Ein einziges Schwellenwert-Dict ──────────────────────────────────────────
# Stand bis 12/2026 zweimal handgepflegt: in api.py mit 16 Schlüsseln, in
# Master_Auswertung_GitHub.py mit 12. Der Batch kannte KICK_THRESHOLD und die
# SMART_*-Werte nicht, /config exportierte nur die API-Kopie, und wer einen Wert
# ergänzte, musste an zwei Stellen daran denken. Beide importieren jetzt dieses
# Dict. Der Zweck von /config ist genau das: keine Drift zwischen Frontend,
# KI-Konfiguration und Backend.
APP_CONFIG = {
    "STRIKE_THRESHOLD":        STRIKE_THRESHOLD,
    "KICK_THRESHOLD":          KICK_THRESHOLD,
    "PROMOTION_FAME_MIN":      PROMOTION_FAME_MIN,
    "PROMOTION_DONATIONS_MIN": PROMOTION_DONATIONS_MIN,
    "DROPPER_THRESHOLD":       DROPPER_THRESHOLD,
    "MIN_PARTICIPATION":       MIN_PARTICIPATION,
    "BADGE_STARK_SCORE":       BADGE_STARK_SCORE,
    "BADGE_STARK_FAME":        BADGE_STARK_FAME,
    "BADGE_STABIL_SCORE":      BADGE_STABIL_SCORE,
    "BADGE_STABIL_FAME":       BADGE_STABIL_FAME,
    "TIER_SEHR_STARK":         TIER_SEHR_STARK,
    "TIER_SOLIDE":             TIER_SOLIDE,
    "CLAN_RELIABLE_GREEN":     CLAN_RELIABLE_GREEN,
    "CLAN_RELIABLE_YELLOW":    CLAN_RELIABLE_YELLOW,
    "SMART_RISIKO_THRESHOLD":  SMART_RISIKO_THRESHOLD,
    "SMART_STARK_THRESHOLD":   SMART_STARK_THRESHOLD,
    "COACHING_MID_THRESHOLD":  COACHING_MID_THRESHOLD,
    "QUALITAET_SPIELER_GUT":    QUALITAET_SPIELER_GUT,
    "QUALITAET_SPIELER_SOLIDE": QUALITAET_SPIELER_SOLIDE,
    "STREAK_MIN_KRIEGE":        STREAK_MIN_KRIEGE,
    "DECK_QUOTE_GUT":           DECK_QUOTE_GUT,
    "DECK_QUOTE_SOLIDE":        DECK_QUOTE_SOLIDE,
    "PROGNOSE_EFF_RUECKFALL":   PROGNOSE_EFF_RUECKFALL,
    "PROGNOSE_EFF_MIN":         PROGNOSE_EFF_MIN,
    "PROGNOSE_EFF_MAX":         PROGNOSE_EFF_MAX,
    "AUFSTIEG_BAND":            AUFSTIEG_BAND,
    "VORWARNUNG_BAND":          VORWARNUNG_BAND,
    "SCORE_GEWICHT_ERFUELLUNG": SCORE_GEWICHT_ERFUELLUNG,
    "SCORE_GEWICHT_QUALITAET":  SCORE_GEWICHT_QUALITAET,
    "STRIKES_AUSGESETZT_BIS":   STRIKES_AUSGESETZT_BIS,
}
