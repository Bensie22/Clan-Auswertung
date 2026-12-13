import os
import glob
import heapq
import shutil
import requests
import csv
import base64
import hashlib
import json
import sys
import time
import traceback
import html
import copy
import math
import unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import List, Tuple
from pathlib import Path
import pandas as pd
from email.message import EmailMessage
import smtplib

# === 1. Konfiguration & Pfade ===

from app.promotion import ist_befoerderungsreif
from app.utils import normalize_tag
from app.verwarnung import (karenzzeit_aktiv, verwarnungs_gruende,
                            massnahme_fuer, massnahmen_details)
from config import (
    APP_CONFIG,
    STRIKE_THRESHOLD, DROPPER_THRESHOLD, MIN_PARTICIPATION,
    BADGE_STARK_SCORE, BADGE_STARK_FAME,
    BADGE_STABIL_SCORE, BADGE_STABIL_FAME,
    TIER_SEHR_STARK, TIER_SOLIDE,
    CLAN_RELIABLE_GREEN, CLAN_RELIABLE_YELLOW,
    PROMOTION_FAME_MIN,
    DECK_QUOTE_REGEL_AKTIV, DECK_QUOTE_MIN,
    DECK_QUOTE_MIN_KRIEGE, DECK_QUOTE_MIN_FEHLEND,
    SCORE_MODELL_ERFUELLUNG, SCORE_GEWICHT_ERFUELLUNG, SCORE_GEWICHT_QUALITAET,
    SCORE_ALT_GEWICHT_DECKS, SCORE_ALT_GEWICHT_ANWESENHEIT,
    ZEIGE_KONSEQUENZEN_BLOCK, ZEIGE_LEISTUNGSTRAEGER, LEISTUNGSTRAEGER_QUOTE,
    ZEIGE_ERWARTUNG_BEITRITT, ERWARTUNG_DECKS_PRO_KRIEG,
    FAME_SCHNITT_ALLE_KRIEGE,
    QUALITAET_SPIELER_GUT, QUALITAET_SPIELER_SOLIDE, STREAK_MIN_KRIEGE,
    DECK_QUOTE_GUT, DECK_QUOTE_SOLIDE,
    PROGNOSE_EFF_RUECKFALL, PROGNOSE_EFF_MIN, PROGNOSE_EFF_MAX,
    AUFSTIEG_BAND,
    LIVE_RACE_ID, LIVE_FAME_SPALTE, KAMPF_PERIOD_TYPES, KAMPFTAG_ZUSTAENDE, KRIEGSPHASE_UNBEKANNT,
)

# APP_CONFIG kommt aus config.py - siehe dort, warum es nicht mehr
# zweimal handgepflegt wird (der Batch kannte 12 der 16 Schluessel).

CHAT_COLORS = ["#38bdf8", "#a855f7", "#ef4444", "#f97316", "#10b981", "#fbbf24", "#6366f1", "#ec4899"]
MAHNWACHE_COLORS = ["#7dd3fc", "#fdba74"]

JOIN_EVENT_TTL_HOURS = 24

DECK_LOOKBACK_DAYS = 30
DECK_META_MIN_MATCHES = 5
DECK_SOLID_MIN_MATCHES = 4
DECK_BEGINNER_MIN_MATCHES = 3

# API Settings (Token & E-Mails kommen sicher aus den Secrets!)
API_TOKEN = os.environ.get("SUPERCELL_API_TOKEN")
# Passwort fuer den verschluesselten Leitungs-Bereich in index.html.
# Fehlt es, wird der Bereich gar nicht erst erzeugt (nie im Klartext!).
ADMIN_PASSPHRASE = os.environ.get("ADMIN_PASSPHRASE", "")
CLAN_TAG = "%23Y9YQC8UG"
# Derselbe Tag unkodiert. Stand bisher als Literal "#Y9YQC8UG" mitten in
# der Warlog-Verarbeitung - zwei Schreibweisen derselben Konstante.
CLAN_TAG_RAW = "#Y9YQC8UG"
CLAN_NAME = "HAMBURG"
CLAN_URL = "clan-hamburg.de"
BASE_URL = "https://proxy.royaleapi.dev/v1"

# Cloud-taugliche Pfade (relativ zur Skript-Datei)
BASE_DIR = Path(__file__).parent.resolve()
upload_folder = BASE_DIR / "uploads"
archiv_folder = upload_folder / "archiv"
output_folder = BASE_DIR / "output"
score_history_path = BASE_DIR / "score_history.csv"
records_path = BASE_DIR / "records.json"
strikes_path = BASE_DIR / "strikes.json"
top_decks_path = BASE_DIR / "top_decks.json"
player_war_decks_path = BASE_DIR / "player_war_decks.json"
war_radar_cache_path  = BASE_DIR / "war_radar_cache.json"
kriegstage_path       = BASE_DIR / "kriegstage.json"
donations_memory_path = BASE_DIR / "donations_memory.json"
member_memory_path = BASE_DIR / "member_memory.json"
urlaub_path = BASE_DIR / "urlaub.txt"
kicked_players_path = BASE_DIR / "kicked_players.json"
HEADER_IMAGE_PATH = BASE_DIR / "clash_pix.jpg"
website_opt_out_path = BASE_DIR / "website_opt_out.json"


def load_war_radar_cache() -> dict:
    """Lädt den gespeicherten periodPoints-Stand pro Clan (für Delta-Berechnung)."""
    if war_radar_cache_path.exists():
        try:
            with open(war_radar_cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_war_radar_cache(cache: dict):
    """Speichert den aktuellen periodPoints-Stand pro Clan."""
    try:
        with open(war_radar_cache_path, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ war_radar_cache konnte nicht gespeichert werden: {e}")


def kriegstag_schluessel(now_utc: datetime | None = None) -> str:
    """Der Kriegstag, zu dem dieser Moment gehoert – als ISO-Datum.

    Ein Kriegstag laeuft von 10:00 UTC bis 10:00 UTC am Folgetag; das ist
    dieselbe Grenze, die is_clan_war_period() benutzt. Ein Datum nach
    Mitternacht UTC wuerde einen laufenden Kriegstag in zwei Haelften
    schneiden: zwischen 00:00 und 10:00 UTC hat sich das Kalenderdatum
    schon gedreht, der Kriegstag aber nicht. Die gespeicherten Decks
    stuenden dann auf zwei Zeilen und die Summe "von wie vielen moeglich"
    waere doppelt so gross wie die Wirklichkeit.
    """
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    return (now_utc - timedelta(hours=10)).strftime("%Y-%m-%d")


def rennen_schluessel(kriegstag: str) -> str:
    """Der Donnerstag, an dem das Rennen dieses Kriegstags begonnen hat.

    Kriegstage sind Do/Fr/Sa/So (jeweils ab 10:00 UTC). Ueber den Donnerstag
    als Schluessel erkennt der Lauf ein neues Rennen und faengt die Zaehlung
    von vorn an, statt zwei Rennen zu vermischen.
    """
    d = datetime.strptime(kriegstag, "%Y-%m-%d").date()
    return (d - timedelta(days=(d.weekday() - 3) % 7)).strftime("%Y-%m-%d")


def tages_medaillen(period_type: str, medals: int, cache_entry: dict,
                    kriegstag: str) -> tuple:
    """Medaillen DIESES Kriegstags + der fortzuschreibende Cache-Eintrag.

    Die Effizienz-Spalte im Radar ist "Medaillen pro Deck heute", geteilt
    durch decksUsedToday. Zaehler und Nenner muessen denselben Zeitraum
    haben, sonst steht dort eine Zahl ohne Bedeutung.

    Zwei Faelle, und frueher behandelte der Code beide falsch:

    * Reguraerer Krieg: periodPoints IST schon der Tageswert (Reset um
      10:00 UTC). Es gibt nichts abzuziehen. Abgezogen wurde trotzdem -
      eine Tagesbasis, die um MITTERNACHT UTC gesetzt wurde. Nach dem
      Reset um 10:00 war periodPoints kleiner als diese Basis, max(0, ...)
      lieferte 0, und die Spalte stand fast den ganzen Kriegstag auf null.
      Gemessen am 13.12.2026: 4 von 5 Clans auf 0, richtig waeren 152 bis
      174 Medaillen pro Deck gewesen.
    * Kolosseum: periodPoints ist immer 0, medals ist die Fame seit
      Kolosseumsstart. Dort WIRD eine Tagesbasis gebraucht - sonst waechst
      der Zaehler ueber die Tage, waehrend der Nenner taeglich zurueck-
      setzt. Beim ersten Lauf eines Kriegstags ist die Tagesleistung noch
      unbekannt; dann None statt einer erfundenen Null.

    Rueckgabe: (medals_heute | None, cache_eintrag)
    """
    if period_type == "colosseum":
        if cache_entry.get("date") != kriegstag:
            return None, {"date": kriegstag, "baseline": medals}
        return max(0, medals - cache_entry.get("baseline", medals)), cache_entry
    return medals, {"date": kriegstag, "baseline": 0}


def kriegstag_nummer(kriegstag: str) -> int:
    """Der wievielte Kriegstag des Rennens das ist – 1 bis 4.

    len(tage) waere die Zahl der GESPEICHERTEN Tage, nicht die des Rennens.
    Am 13.12.2026 stand deshalb "Kriegstag 1 bis 1" auf der Seite, obwohl
    das Rennen am 10.12. begonnen hatte und Sonntag der vierte Kriegstag
    war. Eine Beschriftung, die den falschen Tag nennt, ist schlimmer als
    gar keine: sie sieht richtig aus.
    """
    d = datetime.strptime(kriegstag, "%Y-%m-%d").date()
    return (d.weekday() - 3) % 7 + 1


def load_kriegstage() -> dict:
    """Laedt die Tageswerte des laufenden Rennens (Decks je Clan und Tag)."""
    if kriegstage_path.exists():
        try:
            with open(kriegstage_path, "r", encoding="utf-8") as f:
                daten = json.load(f)
            if isinstance(daten, dict) and isinstance(daten.get("tage"), dict):
                return daten
        except Exception as e:
            print(f"⚠️ kriegstage.json unlesbar, starte neu ({e})")
    return {"rennen": "", "tage": {}}


def save_kriegstage(daten: dict) -> None:
    try:
        with open(kriegstage_path, "w", encoding="utf-8") as f:
            json.dump(daten, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ kriegstage.json konnte nicht gespeichert werden: {e}")


def merke_kriegstag(daten: dict, kriegstag: str, clans: list) -> dict:
    """Schreibt die heutigen Deckzahlen fort – je Clan das Tagesmaximum.

    decksUsedToday waechst innerhalb eines Tages nur, der letzte Lauf des
    Tages hat also den Endstand. max() statt Zuweisung, damit ein verspaeteter
    Lauf nach dem Tageswechsel einen schon vollstaendigen Tag nicht
    kleinrechnet.
    """
    rennen = rennen_schluessel(kriegstag)
    if daten.get("rennen") != rennen:
        daten = {"rennen": rennen, "tage": {}}

    tag = daten["tage"].setdefault(kriegstag, {})
    for c in clans:
        eintrag = tag.get(c["tag"], {})
        tag[c["tag"]] = {
            "name": c["name"],
            "decks": max(int(eintrag.get("decks", 0)), int(c["decks_used"])),
            "moeglich": max(int(eintrag.get("moeglich", 0)), int(c["max_decks"])),
            "medaillen": max(int(eintrag.get("medaillen", 0)), int(c["medals_tag"])),
        }
    return daten


def safe_env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def t(de: str, en: str) -> str:
    """i18n dual-render helper. Emits both languages; CSS hides inactive one based on <html lang>."""
    return f'<span class="i18n-de">{de}</span><span class="i18n-en">{en}</span>'


def normalize_player_tag(tag: str) -> str:
    """Delegiert an app/utils.py::normalize_tag – CLAUDE.md Regel 12.

    Die eigene Fassung liess das fuehrende "#" weg und dekodierte kein "%23".
    Sie funktionierte nur, weil die CSV-Tags es schon mitbringen: alle vier
    Schluessel in strikes.json tragen es. Haette eine Zeile einmal einen Tag
    ohne "#" geliefert, waere die Verwarnung unter einem Schluessel gelandet,
    den die API (die normalize_tag benutzt) nie gefunden haette.
    """
    return normalize_tag(tag)


def normalize_player_name(name: str) -> str:
    return str(name or "").strip().casefold()


def bewerte_deck_quote(kriege: list[dict]) -> dict:
    """Bewertet, wie vollständig ein Spieler seine Decks ausspielt.

    `kriege` ist chronologisch (ältester zuerst) und enthält je Krieg
    {"decks": int, "im_clan": bool} – nur abgeschlossene Kriege, kein zzzcurrent.

    Gewertet wird ein Krieg nur, wenn der Spieler auch im VORHERIGEN Krieg schon
    im Clan war. Denn nur dann stand er beim Kriegsstart bereits im Clan und hatte
    tatsächlich alle 16 Decks zur Verfügung. Wer mitten in der Kriegswoche beitritt,
    konnte gar keine 16 spielen – sein Beitrittskrieg würde die Quote sonst
    verfälschen. Dasselbe gilt für Rückkehrer nach einer Pause.

    Der älteste Krieg im Fenster ist die Ausnahme: Dahinter reichen unsere Daten
    nicht zurück. War der Spieler dort im Clan, war er es vorher auch – der Krieg
    zählt. Sonst würden Langzeitmitglieder grundlos einen Krieg verlieren.

    Die Anwesenheit ("Dabei") bleibt davon unberührt: Der Beitrittskrieg zählt
    weiterhin als dabei gewesen, nur nicht als Maßstab für Vollständigkeit.
    """
    gewertete_decks = 0
    gewertete_kriege = 0
    for i, krieg in enumerate(kriege):
        if not krieg["im_clan"]:
            continue
        vorher_im_clan = (i == 0) or kriege[i - 1]["im_clan"]
        if not vorher_im_clan:
            continue  # Beitritts- oder Rückkehrkrieg – nicht wertbar
        gewertete_kriege += 1
        gewertete_decks += krieg["decks"]

    moeglich = gewertete_kriege * 16
    fehlend = moeglich - gewertete_decks
    quote = (gewertete_decks / moeglich) if moeglich else None

    auffaellig = (
        DECK_QUOTE_REGEL_AKTIV
        and quote is not None
        and gewertete_kriege >= DECK_QUOTE_MIN_KRIEGE
        and quote < DECK_QUOTE_MIN
        and fehlend >= DECK_QUOTE_MIN_FEHLEND
    )
    return {
        "quote": quote, "kriege": gewertete_kriege,
        "decks": gewertete_decks, "moeglich": moeglich,
        "fehlend": fehlend, "auffaellig": auffaellig,
    }


def migrate_strikes_to_tags(strikes: dict, tag_by_name: dict) -> dict:
    """Schluesselt Verwarnungen einmalig von Ingame-Name auf Spieler-Tag um.

    Bis August 2026 war strikes.json nach Namen indiziert. Weil sich Ingame-Namen jederzeit
    aendern lassen, hat eine Umbenennung den Verwarnungsstand still zurueckgesetzt – und die
    Verwarnung damit umgehbar gemacht. Tags sind dauerhaft stabil.

    Eintraege, zu denen sich kein aktuelles Mitglied finden laesst (Ex-Mitglieder), bleiben
    unter ihrem Namensschluessel stehen; das Aufraeumen erledigt spaeter die bestehende
    Bereinigung. Trifft ein Namensschluessel auf ein bereits vorhandenes Tag, gewinnt der
    Tag-Eintrag – so kann in der Uebergangsphase nichts doppelt gezaehlt werden.
    """
    migrated: dict = {}
    for key, value in strikes.items():
        if str(key).startswith("#"):
            migrated[key] = value

    for key, value in strikes.items():
        if str(key).startswith("#"):
            continue
        target = tag_by_name.get(normalize_player_name(key), key)
        if target not in migrated:
            migrated[target] = value

    return migrated


class ZustandsdateiDefekt(RuntimeError):
    """Eine vorhandene Zustandsdatei ist unlesbar. Der Lauf bricht ab."""


def lade_zustandsdatei(pfad: Path, standard, erwarteter_typ: type = dict):
    """Fehlt die Datei: Standardwert. Ist sie da, aber unlesbar: Abbruch.

    Vorher behandelte jeder Lader eine kaputte Datei wie eine fehlende und
    fing "bei 0 an" - und speicherte den Nullstand am Ende des Laufs zurueck.
    Nachgestellt fuer strikes.json: die laufenden Verwarnungen waren weg, und
    am Montag nach dem Wochenlauf startete ein zweiter Wochenlauf in
    derselben Woche (last_strike_week = 0). Bei member_memory.json galten alle
    Mitglieder als neu. Ein abgebrochener Lauf committet nichts (der
    Commit-Schritt im Workflow laeuft nur nach Erfolg); die Seite behaelt den
    letzten guten Stand, und der rote Lauf zeigt, dass jemand nachsehen muss.

    Bewusst NICHT hierueber: war_radar_cache.json (reiner Zwischenspeicher)
    und kriegstage.json (die Teilnahme-Karte nennt fehlende Tage selbst).
    """
    if not pfad.exists():
        return copy.deepcopy(standard)
    try:
        with open(pfad, "r", encoding="utf-8") as f:
            daten = json.load(f)
    except (OSError, ValueError) as e:
        raise ZustandsdateiDefekt(f"{pfad.name} ist unlesbar ({e})") from e
    if erwarteter_typ is not None and not isinstance(daten, erwarteter_typ):
        raise ZustandsdateiDefekt(
            f"{pfad.name} hat die falsche Form: {type(daten).__name__} statt {erwarteter_typ.__name__}")
    return daten


def load_website_opt_outs() -> tuple[dict, set, set]:
    """Wer sich abgemeldet hat, bleibt draussen - auch wenn die Datei kaputt ist.

    Vorher: "website_opt_out.json fehlerhaft, ignoriere Opt-Outs". Ein
    fehlendes Komma in der von Hand gepflegten Datei, und jeder Abgemeldete
    stand wieder auf der oeffentlichen Seite - dauerhaft, denn index.html
    liegt in der Git-Historie. Bei falscher Struktur geschah es sogar ohne
    Warnung. Jetzt bricht der Lauf ab, bevor etwas veroeffentlicht wird.
    """
    registry = lade_zustandsdatei(website_opt_out_path, {"players": []})
    eintraege = registry.get("players", [])
    if not isinstance(eintraege, list):
        raise ZustandsdateiDefekt(
            "website_opt_out.json: 'players' muss eine Liste sein, ist aber "
            f"{type(eintraege).__name__}")

    active_tags = set()
    active_names = set()
    for nr, entry in enumerate(eintraege, start=1):
        if not isinstance(entry, dict):
            raise ZustandsdateiDefekt(
                f"website_opt_out.json: Eintrag {nr} ist kein Objekt ({entry!r})")
        if not entry.get("active", True):
            continue
        # Freigabe-Stufe: erst ein geprüfter Eintrag wirkt (gewollt).
        if not entry.get("reviewed", False):
            continue

        tag = normalize_player_tag(entry.get("tag", ""))
        name = normalize_player_name(entry.get("name", ""))
        if not tag and not name:
            raise ZustandsdateiDefekt(
                f"website_opt_out.json: Eintrag {nr} ist freigegeben, nennt aber weder tag noch name")
        if tag:
            active_tags.add(tag)
        if name:
            active_names.add(name)

    return registry, active_tags, active_names


def is_player_opted_out(tag: str = "", name: str = "", opted_out_tags: set | None = None, opted_out_names: set | None = None) -> bool:
    opted_out_tags = opted_out_tags or set()
    opted_out_names = opted_out_names or set()
    return normalize_player_tag(tag) in opted_out_tags or normalize_player_name(name) in opted_out_names


def sanitize_top_decks_for_website(top_decks_data: dict, opted_out_tags: set, opted_out_names: set) -> dict:
    sanitized = copy.deepcopy(top_decks_data or {})
    decks = sanitized.get("decks", {})

    for deck_key in list(decks.keys()):
        deck_data = decks.get(deck_key, {})
        recent_matches = deck_data.get("recent_matches", [])
        filtered_matches = [
            match for match in recent_matches
            if not is_player_opted_out(match.get("tag", ""), match.get("player", ""), opted_out_tags, opted_out_names)
        ]

        deck_data["recent_matches"] = filtered_matches
        deck_data["wins"] = sum(1 for match in filtered_matches if match.get("result") == "win")
        deck_data["losses"] = sum(1 for match in filtered_matches if match.get("result") == "loss")

        visible_players = []
        for player_name in deck_data.get("players", []):
            if not is_player_opted_out(name=player_name, opted_out_tags=opted_out_tags, opted_out_names=opted_out_names):
                if player_name not in visible_players:
                    visible_players.append(player_name)
        deck_data["players"] = visible_players

        visible_tags = []
        for tag in deck_data.get("tags", []):
            if not is_player_opted_out(tag=tag, opted_out_tags=opted_out_tags, opted_out_names=opted_out_names):
                if tag not in visible_tags:
                    visible_tags.append(tag)
        deck_data["tags"] = visible_tags

        if deck_data["wins"] + deck_data["losses"] <= 0:
            del decks[deck_key]

    return sanitized


def build_legal_pages() -> Tuple[str, str]:
    site_name = safe_env("IMPRESSUM_SITE_NAME", CLAN_NAME)
    owner_name = safe_env("IMPRESSUM_OWNER_NAME")
    street = safe_env("IMPRESSUM_STREET")
    city = safe_env("IMPRESSUM_CITY")
    legal_email = safe_env("IMPRESSUM_EMAIL", safe_env("EMAIL_SENDER"))
    responsible_name = safe_env("IMPRESSUM_RESPONSIBLE_NAME", owner_name)

    missing_fields = [
        label for label, value in [
            ("Name der Website", site_name),
            ("Hauptverantwortliche Person", owner_name),
            ("Straße und Hausnummer", street),
            ("PLZ und Ort", city),
            ("E-Mail-Adresse", legal_email),
            ("Verantwortlich nach § 18 Abs. 2 MStV", responsible_name),
        ] if not value
    ]

    setup_notice = ""
    if missing_fields:
        setup_notice = (
            "<div class='legal-warning'>"
            "<b>Hinweis:</b> Das Impressum ist noch nicht vollständig konfiguriert. "
            "Bitte hinterlege diese Umgebungsvariablen bzw. GitHub-Secrets: "
            f"{html.escape(', '.join(missing_fields))}."
            "</div>"
        )

    impressum_html = f"""
        <div class="legal-page">
            {setup_notice}
            <h2>🧾 {t('Impressum', 'Imprint')}</h2>
            <p><b>{t('Angaben gemäß § 5 DDG', 'Information pursuant to § 5 DDG (German Digital Services Act)')}</b></p>
            <div class="legal-section">
                <p><b>{t('Clan Hamburg (nicht eingetragene Gemeinschaft)', 'Clan Hamburg (unregistered community)')}</b></p>
                <p><b>{t('Vertreten durch:', 'Represented by:')}</b></p>
                <p>{html.escape(owner_name)}</p>
                <p>{html.escape(street)}</p>
                <p>{html.escape(city)}</p>
            </div>
            <div class="legal-section">
                <h3>{t('Kontakt', 'Contact')}</h3>
                <p><b>{t('E-Mail:', 'Email:')}</b> <a href='mailto:{html.escape(legal_email)}'>{html.escape(legal_email)}</a></p>
            </div>
            <div class="legal-section">
                <h3>{t('Verantwortlich für den Inhalt nach § 18 Abs. 2 MStV', 'Responsible for content according to § 18 (2) MStV')}</h3>
                <p>{html.escape(responsible_name)}</p>
                <p>{t('(Anschrift wie oben)', '(Address as above)')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('Hinweis gemäß § 36 VSBG', 'Notice pursuant to § 36 VSBG')}</h3>
                <p>{t('Wir sind nicht bereit und nicht verpflichtet, an Streitbeilegungsverfahren vor einer Verbraucherschlichtungsstelle teilzunehmen.', 'We are neither willing nor obligated to take part in dispute resolution procedures before a consumer arbitration board.')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('Haftung für Links', 'Liability for links')}</h3>
                <p>{t('Diese Website enthält Links zu externen Websites Dritter, auf deren Inhalte wir keinen Einfluss haben. Für diese fremden Inhalte übernehmen wir keine Gewähr. Für die Inhalte der verlinkten Seiten ist stets der jeweilige Anbieter oder Betreiber der Seiten verantwortlich.', 'This website contains links to external third-party websites whose content we cannot influence. We accept no responsibility for this external content. The respective provider or operator of the linked pages is always responsible for the content of those pages.')}</p>
            </div>
        </div>
    """

    datenschutz_html = f"""
        <div class="legal-page">
            <h2>🧾 {t('Datenschutzerklärung', 'Privacy Policy')}</h2>
            <div class="legal-section">
                <h3>{t('1. Verantwortliche Stelle', '1. Controller')}</h3>
                <p>{t('Die verantwortliche Stelle für die Datenverarbeitung auf dieser Website ist im Impressum dieser Website angegeben.', 'The controller for data processing on this website is named in the imprint of this website.')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('2. Welche Daten verarbeitet werden', '2. What data is processed')}</h3>
                <p>{t('Auf dieser Website werden spielbezogene Daten dargestellt, insbesondere Ingame-Namen, Rollen, Trophäen, Spendenwerte sowie Kriegs- und Aktivitätsstatistiken.', 'This website displays game-related data, in particular in-game names, roles, trophies, donation values as well as war and activity statistics.')}</p>
                <p>{t('Diese Daten stammen aus öffentlich zugänglichen Schnittstellen (APIs) des Spiels Clash Royale sowie von Drittanbietern (z. B. RoyaleAPI).', 'This data comes from publicly accessible interfaces (APIs) of the game Clash Royale and from third parties (e.g. RoyaleAPI).')}</p>
                <p>{t('Die dargestellten Daten beziehen sich ausschließlich auf öffentlich verfügbare Spielinformationen und lassen in der Regel keinen direkten Rückschluss auf reale Personen zu.', 'The displayed data refers exclusively to publicly available game information and as a rule does not allow direct inferences about real persons.')}</p>
                <p>{t('Beim Aufruf der Website werden zudem technisch notwendige Verbindungsdaten verarbeitet. Dazu gehören insbesondere die IP-Adresse, Datum und Uhrzeit des Zugriffs sowie Informationen zum verwendeten Browser und Endgerät. Diese Daten fallen im Rahmen des Hostings automatisch an.', 'When the website is accessed, technically necessary connection data is also processed. This includes the IP address, date and time of access, and information about the browser and device used. This data is collected automatically as part of hosting.')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('3. Zweck der Verarbeitung', '3. Purpose of processing')}</h3>
                <p>{t('Die Verarbeitung der Daten erfolgt zu folgenden Zwecken:', 'Data is processed for the following purposes:')}</p>
                <ul>
                    <li>{t('Darstellung und Analyse der Clan-, Kriegs- und Aktivitätsdaten', 'Display and analysis of clan, war and activity data')}</li>
                    <li>{t('Bereitstellung der Website', 'Provision of the website')}</li>
                    <li>{t('Gewährleistung eines sicheren und stabilen Betriebs', 'Ensuring secure and stable operation')}</li>
                </ul>
            </div>
            <div class="legal-section">
                <h3>{t('4. Rechtsgrundlage der Verarbeitung', '4. Legal basis for processing')}</h3>
                <p>{t('Die Verarbeitung erfolgt auf Grundlage von Art. 6 Abs. 1 lit. f DSGVO (berechtigtes Interesse).', 'Processing is carried out on the basis of Art. 6 (1) (f) GDPR (legitimate interest).')}</p>
                <p>{t('Das berechtigte Interesse liegt in der Bereitstellung von Clan-Statistiken, der Analyse von Spielaktivitäten sowie der Darstellung von Informationen für die Community.', 'The legitimate interest lies in providing clan statistics, analyzing game activities and displaying information for the community.')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('5. Hosting', '5. Hosting')}</h3>
                <p>{t('Diese Website wird über GitHub Pages bereitgestellt.', 'This website is provided via GitHub Pages.')}</p>
                <p>{t('Dabei werden technisch notwendige Daten (z. B. IP-Adresse) verarbeitet, um die Website auszuliefern.', 'Technically necessary data (e.g. IP address) is processed to deliver the website.')}</p>
                <p>{t('Weitere Informationen findest du unter:', 'More information at:')}<br><a href="https://pages.github.com/" target="_blank" rel="noopener noreferrer">https://pages.github.com/</a></p>
                <p>{t('Es gilt die Datenschutzerklärung von GitHub:', "GitHub's privacy policy applies:")}<br><a href="https://docs.github.com/de/site-policy/privacy-policies/github-privacy-statement" target="_blank" rel="noopener noreferrer">https://docs.github.com/de/site-policy/privacy-policies/github-privacy-statement</a></p>
                <p>{t('Dabei kann es zu einer Übertragung personenbezogener Daten in Drittländer (z. B. USA) kommen. GitHub verwendet geeignete Garantien gemäß Art. 46 DSGVO.', 'Personal data may be transferred to third countries (e.g. USA). GitHub uses appropriate safeguards pursuant to Art. 46 GDPR.')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('6. Cookies und Tracking', '6. Cookies and tracking')}</h3>
                <p>{t('Diese Website verwendet keine eigenen Cookies, kein Kontaktformular und keine Analyse- oder Tracking-Tools.', 'This website does not use its own cookies, contact form, or analytics/tracking tools.')}</p>
                <p>{t('Für die gewählte Sprache (Deutsch/Englisch) wird ein technisch notwendiger Eintrag im lokalen Speicher des Browsers (localStorage) abgelegt. Er enthält keine personenbezogenen Daten und wird nicht an einen Server übertragen.', 'A technically necessary entry for the selected language (German/English) is stored in the local storage of your browser. It contains no personal data and is not transmitted to any server.')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('6a. Eingebundene Inhalte Dritter', '6a. Embedded third-party content')}</h3>
                <p>{t('Im Bereich „Top-Decks“ werden Kartenbilder direkt von den Servern von Supercell (api-assets.clashroyale.com) geladen. Beim Aufruf dieses Bereichs wird deine IP-Adresse an Supercell übertragen. Wir haben auf diese Verarbeitung keinen Einfluss.', 'In the "Top Decks" section, card images are loaded directly from Supercell servers (api-assets.clashroyale.com). When you open that section your IP address is transmitted to Supercell. We have no influence over this processing.')}</p>
                <p>{t('Es gilt die Datenschutzerklärung von Supercell:', "Supercell's privacy policy applies:")}<br><a href="https://supercell.com/en/privacy-policy/" target="_blank" rel="noopener noreferrer">https://supercell.com/en/privacy-policy/</a></p>
                <p>{t('Schriftarten und sonstige Ressourcen werden nicht von externen Anbietern nachgeladen. Externe Links (z. B. zu RoyaleAPI) werden erst beim Anklicken aufgerufen.', 'Fonts and other resources are not loaded from external providers. External links (e.g. to RoyaleAPI) are only called when you click them.')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('7. Versand der Clan-Auswertung per E-Mail', '7. Sending the clan report by email')}</h3>
                <p>{t('Wenn du dich per E-Mail für den Versand der Clan-Auswertung anmeldest, verarbeiten wir deine E-Mail-Adresse sowie ggf. deinen Ingame-Namen ausschließlich zum Zweck des Versands der Auswertung.', 'If you subscribe by email to receive the clan report, we process your email address and, where applicable, your in-game name solely for the purpose of sending the report.')}</p>
                <p>{t('Die Verarbeitung erfolgt auf Grundlage deiner Einwilligung (Art. 6 Abs. 1 lit. a DSGVO).', 'Processing is based on your consent (Art. 6 (1) (a) GDPR).')}</p>
                <p>{t('Die Daten werden ausschließlich für diesen Zweck verwendet und nicht an Dritte weitergegeben. Du kannst deine Einwilligung jederzeit widerrufen, indem du dich vom Verteiler abmeldest.', 'The data is used solely for this purpose and not shared with third parties. You can withdraw your consent at any time by unsubscribing from the list.')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('8. Rechte betroffener Personen', '8. Rights of data subjects')}</h3>
                <p>{t('Betroffene Personen haben im Rahmen der gesetzlichen Vorschriften folgende Rechte:', 'Within the framework of statutory provisions, data subjects have the following rights:')}</p>
                <ul>
                    <li>{t('Recht auf Auskunft (Art. 15 DSGVO)', 'Right of access (Art. 15 GDPR)')}</li>
                    <li>{t('Recht auf Berichtigung (Art. 16 DSGVO)', 'Right to rectification (Art. 16 GDPR)')}</li>
                    <li>{t('Recht auf Löschung (Art. 17 DSGVO)', 'Right to erasure (Art. 17 GDPR)')}</li>
                    <li>{t('Recht auf Einschränkung der Verarbeitung (Art. 18 DSGVO)', 'Right to restriction of processing (Art. 18 GDPR)')}</li>
                    <li>{t('Recht auf Widerspruch gegen die Verarbeitung (Art. 21 DSGVO)', 'Right to object to processing (Art. 21 GDPR)')}</li>
                    <li>{t('Recht auf Beschwerde bei einer Datenschutzaufsichtsbehörde', 'Right to lodge a complaint with a supervisory authority')}</li>
                </ul>
                <p>{t('Spieler haben außerdem die Möglichkeit, der Darstellung ihrer Daten auf dieser Website zu widersprechen. In diesem Fall werden die entsprechenden Daten nach Prüfung entfernt.', 'Players can also object to the display of their data on this website. In that case the corresponding data is removed after review.')}</p>
            </div>
            <div class="legal-section">
                <h3>{t('9. Kontakt zum Datenschutz', '9. Privacy contact')}</h3>
                <p>{t('Bei Fragen zum Datenschutz auf dieser Website kannst du dich an die im Impressum angegebene verantwortliche Stelle wenden.', 'For privacy questions about this website, please contact the controller named in the imprint.')}</p>
            </div>
        </div>
    """

    return impressum_html, datenschutz_html


# === 2. API Datenabruf ===

def fetch_and_build_player_csv(rennen: dict | None = None) -> Tuple[bool, dict]:
    if not API_TOKEN:
        print("❌ Fehler: Bitte trage deinen SUPERCELL_API_TOKEN in die GitHub Secrets ein.")
        return False, {}

    headers = {
        "Authorization": f"Bearer {API_TOKEN}",
        "Accept": "application/json"
    }

    print("Schritt 1: Rufe aktuelle Mitgliederliste ab...")
    members_url = f"{BASE_URL}/clans/{CLAN_TAG}/members"
    members_resp = requests.get(members_url, headers=headers, timeout=30)

    if members_resp.status_code != 200:
        print(f"❌ Fehler beim Abruf der Mitglieder: {members_resp.status_code}")
        return False, {}

    # --- SPENDEN-GEDÄCHTNIS LOGIK ---
    memory = lade_zustandsdatei(donations_memory_path, {})

    # Europe/Berlin wie bei jeder anderen Wochengrenze (Regel 6). In UTC lag der
    # Donnerstag im Sommer zwei Stunden daneben.
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    curr_week = kriegswoche(now)

    # gleiche_woche statt "!=", sonst greift der Reset JEDEN Donnerstagslauf:
    # json.dump schreibt das Tupel (2026, 50) als Liste [2026, 50], und
    # list != tuple ist in Python immer True. Das Gedaechtnis haelt den
    # Hoechststand der Spenden - bei jedem 10-Minuten-Lauf geleert, faellt es
    # auf den aktuellen API-Wert zurueck und der Hoechststand ist weg.
    # Exakt derselbe Fehler wie frueher bei last_strike_week; dort behoben,
    # hier uebersehen. Es ist die letzte Stelle dieser Art im Repo.
    if now.weekday() == 3 and not gleiche_woche(memory.get("last_reset_week", 0), curr_week):
        print("🧹 Donnerstag: Spenden-Gedächtnis wird für den neuen Krieg zurückgesetzt.")
        memory = {"last_reset_week": curr_week, "players": {}}

    players_memory = memory.get("players", {})
    current_members = {}

    for m in members_resp.json().get("items", []):
        tag = m["tag"]
        api_donations = m.get("donations", 0)
        api_received = m.get("donationsReceived", 0)

        mem_data = players_memory.get(tag, {"donations": 0, "received": 0})

        if api_donations > mem_data["donations"]:
            mem_data["donations"] = api_donations
        if api_received > mem_data["received"]:
            mem_data["received"] = api_received

        players_memory[tag] = mem_data

        current_members[tag] = {
            "name": m["name"],
            "role": m.get("role", "member"),
            "donations": mem_data["donations"],
            "donations_received": mem_data["received"],
            "trophies": m.get("trophies", 0)
        }

    memory["players"] = players_memory
    memory["last_reset_week"] = memory.get("last_reset_week", curr_week)
    with open(donations_memory_path, "w", encoding="utf-8") as f:
        json.dump(memory, f, ensure_ascii=False, indent=4)

    print("Schritt 2: Rufe Warlog (River Races) ab...")
    log_url = f"{BASE_URL}/clans/{CLAN_TAG}/riverracelog"
    log_resp = requests.get(log_url, headers=headers, timeout=30)

    if log_resp.status_code != 200:
        print(f"❌ Fehler beim Abruf des Warlogs: {log_resp.status_code}")
        return False, {}

    races = log_resp.json().get("items", [])
    print(f"✅ {len(races)} Kriege gefunden. Verarbeite Spielerdaten...")

    # Kriegsverlauf fuer die Website gleich hier erzeugen - die Daten liegen
    # vor, ein zweiter Abruf ueber einen fremden Dienst ist unnoetig.
    # Begruendung siehe baue_warlog_cache().
    _, _opt_tags, _opt_names = load_website_opt_outs()
    _erlaubte_tags = {
        normalize_player_tag(_t) for _t, _m in current_members.items()
        if not is_player_opted_out(tag=_t, name=_m.get("name", ""),
                                   opted_out_tags=_opt_tags, opted_out_names=_opt_names)
    }
    _warlog_cache = baue_warlog_cache(races, _erlaubte_tags)
    _warlog_pfad = BASE_DIR / "warlog_cache.json"
    try:
        _warlog_pfad.write_text(
            json.dumps(_warlog_cache, ensure_ascii=False, indent=2), encoding="utf-8")
        _mit_daten = sum(1 for v in _warlog_cache.values() if v)
        print(f"✅ Kriegsverlauf gebaut: {_mit_daten} von {len(_erlaubte_tags)} Mitgliedern "
              f"aus {len(races)} Kriegen (Ehemalige und Opt-outs bleiben draußen).")
    except OSError as e:
        print(f"⚠️ warlog_cache.json nicht schreibbar, Kriegsverlauf bleibt wie er war. ({e})")

    players_data = {}
    race_ids = []

    for race in races:
        raw_date = race.get("createdDate", "Unknown")
        race_id = raw_date[:8] if len(raw_date) >= 8 else raw_date
        race_ids.append(race_id)

        my_clan = None
        for standing in race.get("standings", []):
            if standing.get("clan", {}).get("tag") == CLAN_TAG_RAW:
                my_clan = standing.get("clan", {})
                break

        if my_clan:
            for p in my_clan.get("participants", []):
                ptag = p.get("tag")
                pname = p.get("name")
                decks = p.get("decksUsed", 0)
                fame = p.get("fame", 0)
                boat_attacks = p.get("boatAttacks", 0)

                if ptag not in players_data:
                    is_curr = ptag in current_members
                    role = current_members[ptag]["role"] if is_curr else "unknown"
                    donations = current_members[ptag]["donations"] if is_curr else 0
                    donations_recv = current_members[ptag]["donations_received"] if is_curr else 0
                    trophies = current_members[ptag]["trophies"] if is_curr else 0
                    players_data[ptag] = {
                        "name": pname,
                        "is_current": is_curr,
                        "role": role,
                        "donations": donations,
                        "donations_received": donations_recv,
                        "trophies": trophies,
                        "history": {}
                    }

                players_data[ptag]["history"][race_id] = {"decks": decks, "fame": fame, "boat_attacks": boat_attacks}

    for tag, data in current_members.items():
        if tag not in players_data:
            players_data[tag] = {
                "name": data["name"],
                "is_current": True,
                "role": data["role"],
                "donations": data["donations"],
                "donations_received": data["donations_received"],
                "trophies": data["trophies"],
                "history": {}
            }
        else:
            players_data[tag]["donations"] = data["donations"]
            players_data[tag]["donations_received"] = data["donations_received"]
            players_data[tag]["trophies"] = data["trophies"]

    # Schritt 2b: Aktuellen Krieg live integrieren (currentriverrace)
    # Strategie: Fester Schlüssel LIVE_RACE_ID (config.py) – sortiert immer ganz
    # vorne (z > Ziffern), damit fame_columns[0] den laufenden Krieg trifft.
    # Ob die Spalte entsteht, ist zugleich die Antwort auf "läuft ein Krieg?" –
    # siehe _krieg_laeuft in generate_html_report.
    # Nur einbauen wenn ein aktiver Krieg läuft (warDay oder colosseum).
    # Kein Datums-Kalkül → kein Konflikt mit Warlog-Einträgen möglich.
    print("Schritt 2b: Übernehme Live-Daten aus dem aktuellen Rennen...")
    # Kein eigener Abruf: main() holt currentriverrace genau einmal
    # (lade_aktuelles_rennen) und reicht dieselbe Antwort an den Radar weiter.
    if rennen is None:
        print("ℹ️ currentriverrace nicht verfügbar – keine Live-Spalte.")
    else:
        period_type = rennen.get("periodType", "")

        if period_type in KAMPF_PERIOD_TYPES:
            my_clan_live = None
            for c in rennen.get("clans", []):
                if c.get("tag") == CLAN_TAG.replace("%23", "#"):
                    my_clan_live = c
                    break

            if my_clan_live:
                current_race_id = LIVE_RACE_ID
                for p in my_clan_live.get("participants", []):
                    ptag = p.get("tag")
                    pname = p.get("name")
                    fame = p.get("fame", 0)        # kumulative Fame im aktuellen Krieg
                    decks = p.get("decksUsed", 0)  # Decks gesamt im aktuellen Krieg
                    ba = p.get("boatAttacks", 0)

                    if ptag not in players_data:
                        is_curr = ptag in current_members
                        players_data[ptag] = {
                            "name": pname,
                            "is_current": is_curr,
                            "role": current_members[ptag]["role"] if is_curr else "unknown",
                            "donations": current_members[ptag]["donations"] if is_curr else 0,
                            "donations_received": current_members[ptag]["donations_received"] if is_curr else 0,
                            "trophies": current_members[ptag]["trophies"] if is_curr else 0,
                            "history": {}
                        }

                    players_data[ptag]["history"][current_race_id] = {
                        "decks": decks, "fame": fame, "boat_attacks": ba
                    }

                race_ids.append(current_race_id)
                print(f"✅ Aktiver Krieg ({period_type}) als Live-Spalte '{LIVE_RACE_ID}' eingefügt.")
            else:
                print("ℹ️ Unser Clan nicht im aktuellen Rennen gefunden.")
        else:
            print(f"ℹ️ Kein aktiver Krieg (periodType={period_type}) – keine Live-Spalte.")

    date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = upload_folder / f"clan_export_{date_str}.csv"

    race_ids = sorted(set(race_ids), reverse=True)
    headers_csv = [
        "player_tag",
        "player_name",
        "player_is_current_member",
        "player_role",
        "player_donations",
        "player_donations_received",
        "player_trophies",
        "player_contribution_count",
        "player_participating_count",
        "player_total_decks_used",
        "player_total_boat_attacks"
    ]

    # s_<rid>_in_clan: 1 = Spieler war in diesem Krieg im Clan (auch mit 0 Decks), 0 = noch nicht da.
    # Ohne diese Spalte ist "war dabei, hat nichts gespielt" nicht von "war noch nicht im Clan"
    # unterscheidbar – beides steht sonst als 0/0 in der Zeile. Rein additiv: bestehende
    # Auswertungen filtern auf _fame / _decks_used und sehen die Spalte nicht.
    for rid in race_ids:
        headers_csv.extend([f"s_{rid}_fame", f"s_{rid}_decks_used", f"s_{rid}_boat_attacks", f"s_{rid}_in_clan"])

    with open(filename, mode="w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(headers_csv)
        total_races = len(race_ids)

        for tag, data in players_data.items():
            total_decks = 0
            total_boat_attacks = 0
            contribution_count = 0
            row_history = []

            for rid in race_ids:
                was_in_clan = rid in data["history"]
                r_data = data["history"].get(rid, {"decks": 0, "fame": 0, "boat_attacks": 0})
                decks = r_data["decks"]
                fame = r_data["fame"]
                ba = r_data.get("boat_attacks", 0)
                row_history.extend([fame, decks, ba, 1 if was_in_clan else 0])

                # zzzcurrent ist der laufende Krieg (noch nicht abgeschlossen).
                # Er wird nicht in den Score-Metriken gezählt – unfair, da noch nicht fertig.
                if rid != LIVE_RACE_ID:
                    total_decks += decks
                    total_boat_attacks += ba
                    if decks > 0:
                        contribution_count += 1

            # wars_in_clan: Anzahl Kriege in denen der Spieler laut API teilgenommen hat.
            # Entspricht der tatsaechlichen Clan-Zugehoerigkeit im Auswertungsfenster.
            # Nicht total_races (immer 10), weil neue Spieler die frueheren Kriege schlicht
            # noch nicht kennen konnten. zzzcurrent (laufender Krieg) wird nicht mitgezählt.
            wars_in_clan = len([k for k in data["history"] if k != LIVE_RACE_ID])

            row = [
                tag,
                data["name"],
                data["is_current"],
                data["role"],
                data.get("donations", 0),
                data.get("donations_received", 0),
                data.get("trophies", 0),
                contribution_count,
                wars_in_clan,
                total_decks,
                total_boat_attacks
            ]
            row.extend(row_history)
            writer.writerow(row)

    print(f"✅ Spieler-Daten erfolgreich exportiert nach: {filename}\n")
    return True, current_members


# === 2.3 Clan-Gesamtdaten abrufen ===

def fetch_clan_overview() -> dict:
    """Ruft Clan-Profil ab: Kriegstrophäen, Spenden/Woche, Mitgliederanzahl, Liga, lokales Ranking."""
    if not API_TOKEN:
        return {}

    headers = {"Authorization": f"Bearer {API_TOKEN}", "Accept": "application/json"}
    try:
        resp = requests.get(f"{BASE_URL}/clans/{CLAN_TAG}", headers=headers, timeout=30)
        if resp.status_code != 200:
            print(f"⚠️ Clan-Profil konnte nicht abgerufen werden: {resp.status_code}")
            return {}

        data = resp.json()
        war_league_name = data.get("warLeague", {}).get("name", "")

        # Lokales Ranking (Deutschland = 57000094)
        local_rank = None
        try:
            our_tag = CLAN_TAG.replace("%23", "#")
            rank_resp = requests.get(f"{BASE_URL}/locations/57000094/rankings/clanwars", headers=headers, timeout=30)
            if rank_resp.status_code == 200:
                for item in rank_resp.json().get("items", []):
                    if item.get("tag") == our_tag:
                        local_rank = item.get("rank")
                        break
        except Exception as e:
            print(f"⚠️ Lokales Ranking konnte nicht abgerufen werden: {e}")

        return {
            "clan_war_trophies": data.get("clanWarTrophies", 0),
            "donations_per_week": data.get("donationsPerWeek", 0),
            "member_count": data.get("members", 0),
            "required_trophies": data.get("requiredTrophies", 0),
            "description": data.get("description", ""),
            "clan_score": data.get("clanScore", 0),
            "war_league_name": war_league_name,
            "local_rank": local_rank,
        }
    except Exception as e:
        print(f"⚠️ Fehler beim Abruf des Clan-Profils: {e}")
        return {}


# === 2.4 Spieler-Profile abrufen ===

def fetch_player_profiles(current_members: dict) -> dict:
    """Ruft erweiterte Spielerprofile ab: Win/Loss, Best Trophies, Level, Lieblingskarte."""
    if not API_TOKEN:
        return {}

    headers = {"Authorization": f"Bearer {API_TOKEN}", "Accept": "application/json"}
    profiles = {}
    count = 0

    print("Schritt 5: Rufe Spieler-Profile ab (Bitte warten)...")
    for tag in current_members.keys():
        clean_tag = tag.replace("#", "%23")
        try:
            resp = requests.get(f"{BASE_URL}/players/{clean_tag}", headers=headers, timeout=30)
        except Exception:
            time.sleep(0.1)
            continue

        if resp.status_code != 200:
            time.sleep(0.1)
            continue

        data = resp.json()
        wins = data.get("wins", 0)
        losses = data.get("losses", 0)
        total_battles = wins + losses

        profiles[tag] = {
            "exp_level": data.get("expLevel", 0),
            "best_trophies": data.get("bestTrophies", 0),
            "wins": wins,
            "losses": losses,
            "win_rate": round((wins / total_battles) * 100) if total_battles > 0 else 0,
            "three_crown_wins": data.get("threeCrownWins", 0),
            "challenge_max_wins": data.get("challengeMaxWins", 0),
            "war_day_wins": data.get("warDayWins", 0),
            "total_donations": data.get("totalDonations", 0),
            "favourite_card": data.get("currentFavouriteCard", {}).get("name", ""),
        }

        count += 1
        if count % 10 == 0:
            print(f"  ... {count}/{len(current_members)} Profile geladen")
        time.sleep(0.1)

    print(f"✅ {len(profiles)} Spieler-Profile geladen.\n")
    return profiles


# === 2.5 Battlelogs analysieren (Top Decks) ===

def update_top_decks(current_members: dict, top_decks_data: dict, player_war_decks: dict) -> tuple[dict, dict, dict]:
    print("Schritt 4: Spioniere Battlelogs für Clan-Meta Decks aus (Bitte warten)...")
    headers = {"Authorization": f"Bearer {API_TOKEN}", "Accept": "application/json"}

    metadata = top_decks_data.get("_metadata", {"last_battles": {}})
    decks = top_decks_data.get("decks", {})
    opponent_decks = top_decks_data.get("_opponent_decks", {})  # Gegner-Deck-Analyse (persistiert)
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=DECK_LOOKBACK_DAYS)

    for deck_data in decks.values():
        deck_data.setdefault("recent_matches", [])
        deck_data.setdefault("players", [])
        deck_data.setdefault("tags", [])

    count = 0
    for tag, member_info in current_members.items():
        p_name = member_info["name"]
        clean_tag = tag.replace("#", "%23")

        try:
            resp = requests.get(f"{BASE_URL}/players/{clean_tag}/battlelog", headers=headers, timeout=30)
        except Exception:
            time.sleep(0.1)
            continue

        if resp.status_code != 200:
            time.sleep(0.1)
            continue

        battles = resp.json()
        latest_time_in_log = None
        last_processed_time = metadata["last_battles"].get(tag, "")

        for battle in battles:
            b_time = battle.get("battleTime", "")
            if not latest_time_in_log:
                latest_time_in_log = b_time

            if b_time <= last_processed_time:
                break

            b_type = battle.get("type", "")

            if "riverRace" in b_type:
                raw_tag = tag.replace("#", "")

                # Einzel-Kämpfe sammeln: entweder direkt (team) oder aus Duell-Runden (rounds)
                round_list = []

                if "team" in battle:
                    # Standard-Battle oder Triple Elixir etc.: direkt auswerten
                    round_list.append((battle["team"][0], battle["opponent"][0]))

                elif "rounds" in battle:
                    # Duell-Battle: jede Runde einzeln auswerten (Bo3)
                    for rnd in battle.get("rounds", []):
                        if "team" in rnd and rnd["team"] and "opponent" in rnd and rnd["opponent"]:
                            round_list.append((rnd["team"][0], rnd["opponent"][0]))

                for team, opponent in round_list:
                    cards = team.get("cards", [])

                    if len(cards) == 8:
                        crowns_t = team.get("crowns", 0)
                        crowns_o = opponent.get("crowns", 0)

                        is_win  = crowns_t > crowns_o
                        is_loss = crowns_o > crowns_t

                        if is_win or is_loss:
                            deck_ids = sorted([str(c["id"]) for c in cards])
                            deck_hash = "-".join(deck_ids)

                            if deck_hash not in decks:
                                decks[deck_hash] = {
                                    "cards": [
                                        {
                                            "id": c["id"],
                                            "name": c["name"],
                                            "icon": c.get("iconUrls", {}).get("medium", "")
                                        } for c in cards
                                    ],
                                    "wins": 0,
                                    "losses": 0,
                                    "players": [],
                                    "tags": [],
                                    "recent_matches": []
                                }

                            match_result = "win" if is_win else "loss"
                            existing_matches = decks[deck_hash].setdefault("recent_matches", [])
                            match_key = f"{b_time}|{raw_tag}|{match_result}"
                            if not any(
                                f"{m.get('time', '')}|{m.get('tag', '')}|{m.get('result', '')}" == match_key
                                for m in existing_matches
                            ):
                                existing_matches.append({
                                    "time": b_time,
                                    "result": match_result,
                                    "player": p_name,
                                    "tag": raw_tag
                                })

                            # Spieler-spezifisches Deck-Tracking (inkl. Battle-Typ)
                            if raw_tag not in player_war_decks:
                                player_war_decks[raw_tag] = {"name": p_name, "battles": []}
                            player_war_decks[raw_tag]["name"] = p_name
                            pw_battles = player_war_decks[raw_tag]["battles"]
                            pw_key = f"{b_time}|{deck_hash}|{match_result}"
                            if not any(
                                f"{b.get('time', '')}|{b.get('deck_hash', '')}|{b.get('result', '')}" == pw_key
                                for b in pw_battles
                            ):
                                pw_battles.append({
                                    "time":      b_time,
                                    "result":    match_result,
                                    "type":      b_type,
                                    "deck_hash": deck_hash,
                                    "cards": [
                                        {
                                            "id":   c["id"],
                                            "name": c["name"],
                                            "icon": c.get("iconUrls", {}).get("medium", "")
                                        } for c in cards
                                    ]
                                })

                        # Gegner-Deck-Tracking (vollständige Decks)
                        opp_cards = opponent.get("cards", [])
                        if len(opp_cards) == 8:
                            opp_deck_ids = sorted([str(oc["id"]) for oc in opp_cards])
                            opp_deck_hash = "-".join(opp_deck_ids)
                            if opp_deck_hash not in opponent_decks or not isinstance(opponent_decks[opp_deck_hash], dict) or "cards" not in opponent_decks[opp_deck_hash]:
                                opponent_decks[opp_deck_hash] = {
                                    "cards": [
                                        {
                                            "id":   oc["id"],
                                            "name": oc["name"],
                                            "icon": oc.get("iconUrls", {}).get("medium", "")
                                        } for oc in opp_cards
                                    ],
                                    "seen":   0,
                                    "losses": 0
                                }
                            opponent_decks[opp_deck_hash]["seen"] += 1
                            if is_loss:
                                opponent_decks[opp_deck_hash]["losses"] += 1

        if latest_time_in_log:
            metadata["last_battles"][tag] = latest_time_in_log

        count += 1
        if count % 10 == 0:
            print(f"  ... {count}/{len(current_members)} Spieler gescannt")
        time.sleep(0.1)

    for deck_hash in list(decks.keys()):
        deck_data = decks[deck_hash]
        recent_matches = []
        for match in deck_data.get("recent_matches", []):
            match_dt = parse_battle_time(match.get("time", ""))
            if match_dt and match_dt >= cutoff_dt:
                recent_matches.append(match)

        recent_matches.sort(key=lambda m: m.get("time", ""), reverse=True)
        deck_data["recent_matches"] = recent_matches
        deck_data["wins"] = sum(1 for m in recent_matches if m.get("result") == "win")
        deck_data["losses"] = sum(1 for m in recent_matches if m.get("result") == "loss")

        players_ordered = list(dict.fromkeys(m.get("player", "") for m in recent_matches if m.get("player")))
        tags_ordered = list(dict.fromkeys(m.get("tag", "") for m in recent_matches if m.get("tag")))
        deck_data["players"] = players_ordered
        deck_data["tags"] = tags_ordered

        if not recent_matches:
            del decks[deck_hash]

    # --- DECK CLEANUP (Max 100 Decks behalten, um JSON klein zu halten) ---
    # Aussortiert wird nach ANZAHL SPIELE, nicht nach Siegquote.
    #
    # Vorher war die Siegquote das erste Sortierkriterium. Damit flogen genau die
    # Decks zuerst raus, die Niederlagen gesammelt hatten – uebrig blieb eine
    # reine Gewinnerauswahl. Messung vom 22.09.2026: 93 von 100 gespeicherten
    # Decks standen auf 100 %, 38 davon aus einem einzigen Spiel. Eine Siegquote,
    # die fast immer 100 % ist, sagt nichts mehr aus, und die Ueberschrift
    # "die staerksten und belastbarsten Decks" war damit schlicht nicht gedeckt.
    #
    # Nach Spielanzahl zu kuerzen wirft stattdessen die Zufallstreffer weg
    # (ein Deck, ein Spiel) und behaelt die Decks mit belastbarer Bilanz –
    # auch die mit Niederlagen. Erst dadurch ist die Quote ueberhaupt eine Aussage.
    if len(decks) > 100:
        to_remove = heapq.nsmallest(
            len(decks) - 100, decks,
            key=lambda k: (decks[k]["wins"] + decks[k]["losses"], get_deck_winrate(decks[k]))
        )
        for k in to_remove:
            del decks[k]

    top_decks_data["_metadata"] = metadata
    top_decks_data["decks"] = decks
    top_decks_data["_opponent_decks"] = opponent_decks

    # Spieler-Decks: alte Einträge (> DECK_LOOKBACK_DAYS) entfernen
    for raw_tag in list(player_war_decks.keys()):
        recent = [
            b for b in player_war_decks[raw_tag]["battles"]
            if (dt := parse_battle_time(b.get("time", ""))) and dt >= cutoff_dt
        ]
        if recent:
            player_war_decks[raw_tag]["battles"] = sorted(recent, key=lambda b: b.get("time", ""), reverse=True)
        else:
            del player_war_decks[raw_tag]

    print("✅ Battlelogs erfolgreich gescannt. Top-Decks aktualisiert.\n")
    return top_decks_data, opponent_decks, player_war_decks


def parse_battle_time(battle_time: str) -> datetime | None:
    if not battle_time:
        return None

    for fmt in ("%Y%m%dT%H%M%S.000Z", "%Y%m%dT%H%M%S.%fZ", "%Y%m%dT%H%M%SZ"):
        try:
            return datetime.strptime(battle_time, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def get_deck_winrate(deck_data: dict) -> float:
    total_matches = deck_data.get("wins", 0) + deck_data.get("losses", 0)
    if total_matches <= 0:
        return 0.0
    return deck_data.get("wins", 0) / total_matches


def get_deck_guete(wins: int, total: int, z: float = 1.96) -> float:
    """Untere Grenze des 95%-Konfidenzintervalls der Siegquote (Wilson).

    Wofuer: Die rohe Siegquote taugt nicht zum Sortieren, weil sie die Anzahl der
    Spiele ignoriert. 6 Siege aus 6 Spielen ergeben 100 % und schlagen damit eine
    14:1-Bilanz mit 93 % – obwohl die zweite Zahl offensichtlich mehr wert ist.

    Die Wilson-Untergrenze beantwortet stattdessen: Wie gut ist dieses Deck
    mindestens, wenn man die Unsicherheit bei wenigen Spielen einrechnet?

        6:0   -> 0.61      14:1  -> 0.70      15:0  -> 0.80

    Damit landet oben, was sich auch bewaehrt hat, und nicht der Zufallstreffer.
    """
    if total <= 0:
        return 0.0
    p = wins / total
    nenner = 1 + z * z / total
    zaehler = p + z * z / (2 * total) - z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total)
    return max(0.0, zaehler / nenner)


def is_beginner_friendly_deck(cards: list) -> bool:
    card_names = {c.get("name", "") for c in cards}
    tricky_cards = {
        "X-Bow", "Mortar", "Goblin Barrel", "Skeleton Barrel", "Miner", "Graveyard",
        "Wall Breakers", "Goblin Drill", "Clone", "Mirror", "Freeze", "Tornado"
    }
    if card_names.intersection(tricky_cards):
        return False

    archetype = get_deck_archetype(cards)
    return any(kw in archetype for kw in ["Beatdown", "Rush", "Spam", "Hybrid", "Allrounder"])


def build_deck_sections(top_decks_data: dict) -> list:
    decks = []
    seen_card_names: set = set()
    for deck_hash, deck_data in top_decks_data.get("decks", {}).items():
        total_matches = deck_data.get("wins", 0) + deck_data.get("losses", 0)
        if total_matches <= 0:
            continue

        # Deduplication by card names (handles evolved card variants with different IDs)
        card_key = frozenset(c["name"] for c in deck_data.get("cards", []))
        if card_key in seen_card_names:
            continue
        seen_card_names.add(card_key)

        deck_copy = dict(deck_data)
        deck_copy["_hash"] = deck_hash
        deck_copy["total_matches"] = total_matches
        deck_copy["winrate"] = int(round(get_deck_winrate(deck_data) * 100))
        deck_copy["guete"] = get_deck_guete(deck_data.get("wins", 0), total_matches)
        deck_copy["archetype"] = get_deck_archetype(deck_data.get("cards", []))
        deck_copy["is_beginner_friendly"] = is_beginner_friendly_deck(deck_data.get("cards", []))
        decks.append(deck_copy)

    # Sortiert nach Guete, nicht nach roher Quote: sonst steht ein 6:0-Zufallstreffer
    # vor einer 14:1-Bilanz. Siehe get_deck_guete().
    meta_decks = sorted(
        [d for d in decks if d["total_matches"] >= DECK_META_MIN_MATCHES],
        key=lambda d: (d["guete"], d["total_matches"], d["wins"]),
        reverse=True
    )[:10]
    meta_hashes = {d["_hash"] for d in meta_decks}

    solid_decks = sorted(
        [d for d in decks if d["total_matches"] >= DECK_SOLID_MIN_MATCHES and d["winrate"] >= 55],
        key=lambda d: (d["total_matches"], d["winrate"], d["wins"]),
        reverse=True
    )
    solid_decks = [d for d in solid_decks if d["_hash"] not in meta_hashes][:10]
    solid_hashes = {d["_hash"] for d in solid_decks}

    beginner_decks = sorted(
        [
            d for d in decks
            if d["total_matches"] >= DECK_BEGINNER_MIN_MATCHES
            and d["winrate"] >= 50
            and d["is_beginner_friendly"]
        ],
        key=lambda d: (d["guete"], d["total_matches"], d["wins"]),
        reverse=True
    )
    beginner_decks = [d for d in beginner_decks if d["_hash"] not in meta_hashes and d["_hash"] not in solid_hashes][:10]

    return [
        {
            "title": "🏆 " + t("Meta-Decks", "Meta Decks"),
            "description": t(
                f"Die stärksten und belastbarsten Kriegs-Decks aus den letzten {DECK_LOOKBACK_DAYS} Tagen.",
                f"The strongest and most resilient war decks from the last {DECK_LOOKBACK_DAYS} days.",
            ),
            "decks": meta_decks
        },
        {
            "title": "🛡️ " + t("Solide Decks", "Solid Decks"),
            "description": t(
                f"Verlässliche Decks mit ordentlicher Quote und genug Spielen aus den letzten {DECK_LOOKBACK_DAYS} Tagen.",
                f"Reliable decks with a decent win rate and enough games from the last {DECK_LOOKBACK_DAYS} days.",
            ),
            "decks": solid_decks
        },
        {
            "title": "🎯 " + t("Einsteigerfreundlich", "Beginner-friendly"),
            "description": t(
                "Einfachere Decks für Leute, die ein klares und stabiles Kriegs-Deck suchen.",
                "Simpler decks for players looking for a clear and stable war deck.",
            ),
            "decks": beginner_decks
        }
    ]



def build_top_opponent_decks(opponent_decks: dict, top_n: int = 10) -> list:
    """Findet die Top-N Gegner-Decks gegen die wir am häufigsten verloren haben."""
    # Der Aufrufer darf None uebergeben (Parameter-Default in generate_html_report),
    # z. B. wenn der Gegner-Cache noch nicht existiert.
    if not opponent_decks:
        return []
    valid = [
        (deck_hash, data)
        for deck_hash, data in opponent_decks.items()
        if isinstance(data, dict) and "cards" in data and data.get("losses", 0) > 0
    ]
    if not valid:
        return []

    valid.sort(key=lambda x: (x[1].get("losses", 0), x[1].get("seen", 0)), reverse=True)
    result = []
    for rank, (deck_hash, data) in enumerate(valid[:top_n], start=1):
        seen   = data.get("seen", 0)
        losses = data.get("losses", 0)
        loss_rate = int(round(losses / seen * 100)) if seen > 0 else 0
        result.append({
            "rank":      rank,
            "cards":     data["cards"],
            "seen":      seen,
            "losses":    losses,
            "loss_rate": loss_rate,
            "archetype": get_deck_archetype(data["cards"]),
        })
    return result


def get_signal_state(value: float, green_min: float, yellow_min: float) -> tuple[str, str]:
    if value >= green_min:
        return "stark", "#10b981"
    if value >= yellow_min:
        return "okay", "#fbbf24"
    return "kritisch", "#ef4444"


def calculate_teamplay_score(active_players: list[dict]) -> tuple[int, dict]:
    total_players = len(active_players)
    if total_players == 0:
        return 0, {"donors": 0, "leecher": 0, "sleeper": 0, "donor_share": 0}

    donors = sum(1 for p in active_players if p["donations"] > 0)
    leecher = sum(
        1
        for p in active_players
        if p["donations"] == 0 and p["donations_received"] > 0
        and p.get("wars_in_window", 0) > APP_CONFIG["MIN_PARTICIPATION"]
    )
    sleeper = sum(1 for p in active_players if p["donations"] == 0 and p["donations_received"] == 0)

    donor_share = (donors / total_players) * 100
    leecher_share = (leecher / total_players) * 100
    sleeper_share = (sleeper / total_players) * 100

    score = round(max(0, min(100, donor_share - (leecher_share * 0.7) - (sleeper_share * 0.3))))
    return score, {
        "donors": donors,
        "leecher": leecher,
        "sleeper": sleeper,
        "donor_share": round(donor_share)
    }


def get_player_focus(score: float, fame_per_deck: int, donations: int, is_welpenschutz: bool, current_decks: int) -> tuple[str, str]:
    if is_welpenschutz:
        return "<span class='i18n-de'>neu dabei</span><span class='i18n-en'>newcomer</span>", "#38bdf8"
    if score >= APP_CONFIG["BADGE_STARK_SCORE"] and fame_per_deck >= APP_CONFIG["BADGE_STARK_FAME"]:
        return "<span class='i18n-de'>⭐ stark</span><span class='i18n-en'>⭐ strong</span>", "#10b981"
    if score >= APP_CONFIG["BADGE_STABIL_SCORE"] and fame_per_deck >= APP_CONFIG["BADGE_STABIL_FAME"]:
        return "<span class='i18n-de'>🛡️ stabil</span><span class='i18n-en'>🛡️ stable</span>", "#38bdf8"
    if score < APP_CONFIG["STRIKE_THRESHOLD"]:
        return "<span class='i18n-de'>⚠️ ausbaufähig</span><span class='i18n-en'>⚠️ room to grow</span>", "#f97316"
    if current_decks > 0 and fame_per_deck < APP_CONFIG["DROPPER_THRESHOLD"]:
        return "<span class='i18n-de'>👀 auffällig</span><span class='i18n-en'>👀 watch</span>", "#ef4444"
    return "<span class='i18n-de'>🙂 solide</span><span class='i18n-en'>🙂 solid</span>", "#94a3b8"


def get_deck_archetype(cards: list) -> str:
    card_names = [c.get("name", "") for c in cards]
    if any(n in card_names for n in ["Golem", "Lava Hound", "Giant", "Goblin Giant", "Electro Giant", "Elixir Golem"]):
        return "🛡️ " + t("Schwerer Angriff (Beatdown)", "Heavy Push (Beatdown)")
    if any(n in card_names for n in ["X-Bow", "Mortar"]):
        return "🏹 " + t("Belagerung (Siege)", "Siege")
    if any(n in card_names for n in ["Goblin Barrel", "Skeleton Barrel", "Miner", "Graveyard", "Wall Breakers", "Goblin Drill"]):
        return "🗡️ " + t("Nadelstiche (Bait/Control)", "Pinpricks (Bait/Control)")
    if any(n in card_names for n in ["Hog Rider", "Royal Hogs", "Battle Ram", "Ram Rider", "Balloon"]):
        return "⚡ " + t("Schneller Angriff (Rush/Spam)", "Fast Push (Rush/Spam)")
    return "⚔️ " + t("Hybrid / Allrounder", "Hybrid / All-rounder")


# === 3. Dateiverwaltung & Helfer ===

def get_encoded_header_image(path: Path) -> str:
    if not path.exists():
        return ""
    try:
        with open(path, "rb") as image_file:
            encoded_string = base64.b64encode(image_file.read()).decode("utf-8")
            return f"data:image/jpeg;base64,{encoded_string}"
    except Exception:
        return ""


def archiviere_alte_dateien(ordner: Path, archiv_ordner: Path, anzahl: int = 2, max_archiv: int = 10) -> None:
    archiv_ordner.mkdir(exist_ok=True, parents=True)
    dateien = sorted(ordner.glob("*.csv"), key=os.path.getctime)
    for datei in dateien[:-anzahl]:
        shutil.move(str(datei), archiv_ordner / datei.name)

    # --- ARCHIV CLEANUP (Physisch löschen) ---
    archiv_dateien = sorted(archiv_ordner.glob("*.csv"), key=os.path.getctime)
    for datei in archiv_dateien[:-max_archiv]:
        try:
            datei.unlink()
        except Exception:
            pass


def finde_neueste_csv(ordner: Path) -> Path:
    csvs = list(ordner.glob("*.csv"))
    if not csvs:
        raise FileNotFoundError("Keine CSV-Datei im Upload-Ordner gefunden.")
    return max(csvs, key=os.path.getctime)


def chunk_list(lst: list, n: int) -> list:
    return [lst[i:i + n] for i in range(0, len(lst), n)]


def enforce_chat_limit(message: str, prefix: str = "", limit: int = 255) -> str:
    full_message = f"{prefix}{message}"
    if len(full_message) <= limit:
        return full_message

    allowed_message_len = max(0, limit - len(prefix) - 3)
    trimmed_message = message[:allowed_message_len].rstrip(" ,.;:!-")
    return f"{prefix}{trimmed_message}..."


def escape_for_html(text: str) -> str:
    return html.escape(text, quote=True)


ADMIN_PBKDF2_ITERATIONS = 310_000


def encrypt_admin_block(plain_html: str, passphrase: str) -> dict | None:
    """Verschluesselt den Leitungs-Bereich fuer die oeffentliche index.html.

    Hintergrund: Das Repository ist oeffentlich und der Cron committet die erzeugte
    index.html. Alles, was im Klartext in der Seite steht, ist damit dauerhaft fuer
    jeden lesbar – auch ueber die Git-Historie. Der Admin-Teil (Spenden-Auffaelligkeiten,
    Chat- und Abschiedstexte) wird deshalb verschluesselt eingebettet und erst im Browser
    entschluesselt, wenn die Clanleitung das Passwort eingibt.

    Verfahren bewusst so gewaehlt, dass die WebCrypto-API es ohne Zusatzbibliothek
    entschluesseln kann: PBKDF2-HMAC-SHA256 -> 256-Bit-Schluessel -> AES-GCM.
    AESGCM.encrypt haengt den Auth-Tag hinten an, genau das erwartet WebCrypto.

    WICHTIG: Der Chiffretext bleibt fuer immer in der Git-Historie. Ein spaeter
    geaendertes Passwort schuetzt alte Commits nicht rueckwirkend – die Staerke des
    Passworts ist der einzige Schutz. Ohne gesetztes Passwort wird der Block komplett
    weggelassen (siehe Aufrufstelle), niemals im Klartext ausgeliefert.
    """
    if not passphrase:
        return None

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt = os.urandom(16)
    iv = os.urandom(12)
    key = hashlib.pbkdf2_hmac(
        "sha256", passphrase.encode("utf-8"), salt, ADMIN_PBKDF2_ITERATIONS, dklen=32
    )
    ciphertext = AESGCM(key).encrypt(iv, plain_html.encode("utf-8"), None)

    return {
        "v": 1,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "iter": ADMIN_PBKDF2_ITERATIONS,
        "data": base64.b64encode(ciphertext).decode("ascii"),
    }


def esc(text) -> str:
    """HTML-Escaping fuer alle Strings aus der API (Spielernamen, Kartennamen, Clannamen).

    Spielernamen duerfen in Clash Royale Zeichen wie < > & enthalten – im Clan gibt es
    z. B. ">MRK<". Ohne Escaping landen die roh im HTML und koennen das Markup zerlegen
    oder Script einschleusen. Immer an der Ausgabestelle anwenden, nie an der Quelle:
    Namen dienen an anderer Stelle als Schluessel (strikes.json, score_history.csv).
    """
    return html.escape(str(text), quote=True)


def baue_warlog_cache(races: list, erlaubte_tags: set | None = None) -> dict:
    """Kriegsverlauf je Spieler aus dem bereits geladenen riverracelog.

    Vorher nahm dieser Verlauf einen Umweg: prefetch_warlog.py fragte die
    Render-API 50-mal einzeln - ein Request pro Spieler - nach Daten, die jene
    API selbst wieder von Supercell holte. Derselbe riverracelog liegt in
    diesem Lauf aber schon vollstaendig vor (Schritt 2). Der Umweg war also
    nicht nur 50 Requests fuer null Mehrwert, er war auch die einzige Stelle,
    an der ein fremder Dienst den Kriegsverlauf lahmlegen konnte: Von Anfang
    Oktober bis Mitte Dezember 2026 stand die Render-Instanz auf "suspended"
    (HTTP 503), und die Seite zeigte zwei Monate lang fuer alle 50 Spieler
    "Keine Kriegsdaten vorhanden". Dazu ueberschrieb das Skript den Cache auch
    bei Totalausfall und verbrauchte sein Wochenfenster - am 05.10.2026 hat es
    so 39 vorhandene Spielerverlaeufe geloescht.

    Die Tabelle im Browser braucht genau fuenf Felder, siehe buildTable():
    created_date (JJJJMMTT), fame, decks_used, boat_attacks, our_rank.

    erlaubte_tags begrenzt das Ergebnis auf die Spieler, die auch eine Zeile
    auf der Seite bekommen - aktuelle Mitglieder ohne Website-Opt-out. Der
    riverracelog fuehrt jeden, der in den letzten zehn Kriegen mitgespielt
    hat, also auch laengst Ausgetretene: Beim ersten Lauf dieser Funktion
    standen 83 Spieler in der Datei, 33 davon ohne Tabellenzeile. Deren
    Kriegsstatistik landete damit unsichtbar, aber dauerhaft lesbar in der
    oeffentlichen index.html und in der Git-Historie (Regeln 11 und 12).
    Ohne Angabe wird nicht gefiltert - das ist nur fuer Tests gedacht.
    """
    cache: dict = {}
    for race in races:
        standings = race.get("standings", [])
        unser_platz = None
        unser_clan = None
        for i, standing in enumerate(standings):
            if standing.get("clan", {}).get("tag") == CLAN_TAG_RAW:
                unser_platz = i + 1
                unser_clan = standing.get("clan", {})
                break
        if not unser_clan:
            continue

        # buildTable schneidet das Datum per slice(6,8)+slice(4,6)+slice(0,4),
        # erwartet also JJJJMMTT - genau die ersten acht Zeichen von createdDate.
        raw_date = str(race.get("createdDate", ""))[:8]

        for teilnehmer in unser_clan.get("participants", []):
            tag = teilnehmer.get("tag")
            if not tag:
                continue
            if erlaubte_tags is not None and normalize_player_tag(tag) not in erlaubte_tags:
                continue
            cache.setdefault(tag, []).append({
                "created_date": raw_date,
                "fame": teilnehmer.get("fame", 0),
                "decks_used": teilnehmer.get("decksUsed", 0),
                "boat_attacks": teilnehmer.get("boatAttacks", 0),
                "our_rank": unser_platz,
            })

    # Neueste zuerst: buildTable zeigt die ersten 12 Eintraege.
    for tag in cache:
        cache[tag].sort(key=lambda w: w["created_date"], reverse=True)
    return cache


def kriegswoche(jetzt=None) -> tuple:
    """(Jahr, Kalenderwoche) der laufenden Woche in Europe/Berlin.

    Eine Funktion fuer alle Aufrufer. Wuerden Wochenbuchung und Nachhol-Pruefung
    den Schluessel je selbst berechnen, holte der Nachholer einen Lauf nach, den
    es schon gab - oder gar keinen. Europe/Berlin statt UTC wegen Regel 6.
    """
    if jetzt is None:
        jetzt = datetime.now(ZoneInfo("Europe/Berlin"))
    return tuple(jetzt.isocalendar()[:2])


def gleiche_woche(gespeichert, aktuell) -> bool:
    """Wochen-Schluessel vergleichen, egal ob Liste oder Tupel.

    strikes.json speichert (2026, 50) als [2026, 50]. Ein direkter Vergleich
    `[2026, 50] != (2026, 50)` ist in Python IMMER True - die Wochensperre in
    generate_html_report hat deshalb nie gegriffen: jeder Wochenlauf hat
    Maßnahmen erneut angewandt, auch ein zweiter in derselben Woche (am
    22.09.2026 liefen drei). Der Nachholer unten steht genau auf dieser Sperre,
    ohne sie wuerde er bei jedem 10-Minuten-Lauf erneut zuschlagen.
    """
    try:
        return tuple(int(x) for x in gespeichert) == tuple(int(x) for x in aktuell)
    except (TypeError, ValueError):
        # 0 (Startwert) oder kaputter Inhalt: dann gilt die Woche als offen.
        return False


def wochenlauf_faellig(strikes_data: dict, jetzt=None) -> tuple[bool, str]:
    """Soll ein radar-Lauf zum Wochenlauf hochgestuft werden?

    GitHubs schedule-Trigger ist das unzuverlaessigste Glied der Kette. Zwischen
    28.09. und 08.12.2026 kam er 7 bis 13,5 Stunden zu spaet - mit wachsendem
    Verzug, zuletzt ueber Mitternacht hinaus - und fiel am 05.10., 26.10. und
    16.11. komplett aus. Der 26.10. war die erste Woche nach Ablauf der
    Schonfrist: genau dann, als die Regeln erstmals greifen sollten, lief nichts.

    Die 10-Minuten-Laeufe kommen dagegen von cron-job.org ueber die
    Dispatch-API und laufen zuverlaessig. Also pruefen sie mit: Ist das
    Wochenfenster offen und fuer diese Kalenderwoche noch kein Wochenlauf
    gebucht, wird er nachgeholt. Ein verpasster Auslöser kostet damit zehn
    Minuten statt einer ganzen Woche.
    """
    if jetzt is None:
        jetzt = datetime.now(ZoneInfo("Europe/Berlin"))

    if gleiche_woche(strikes_data.get("last_strike_week", 0), kriegswoche(jetzt)):
        return False, ""

    # Das Fenster oeffnet montags 14:00 Europe/Berlin - also genau dann, wann
    # auch der schedule-Auslöser feuert (0 12 * * 1 UTC = 14:00 Berlin im
    # Sommer, 13:00 im Winter). Der Nachholer darf nie FRUEHER laufen als der
    # Auslöser, den er ersetzt: Das Flussrennen endet 10:00 UTC, und Supercells
    # riverracelog fuehrt den gerade beendeten Krieg nicht im selben Moment.
    # 14:00 Berlin liegt in beiden Zeitzonen-Varianten mindestens zwei Stunden
    # dahinter. (Frueher stand hier 12:00, weil prefetch_warlog.py den Cache ab
    # 12:00 Berlin auffrischte - dieser Umweg ist entfallen, der Verlauf
    # entsteht jetzt im Lauf selbst.)
    if jetzt.weekday() == 0 and jetzt.hour < 14:
        return False, "Fenster öffnet montags 14:00"

    return True, jetzt.strftime("%d.%m.%Y %H:%M")


# karenzzeit_aktiv und die Verwarnungsregel stehen jetzt in app/verwarnung.py,
# damit die API dieselben Schutzregeln anwendet. Der Name bleibt hier
# gebunden (siehe Import oben), damit bestehende Aufrufe weiter greifen.


def is_clan_war_period(now_utc: datetime | None = None) -> bool:
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)

    weekday = now_utc.weekday()
    current_minutes = now_utc.hour * 60 + now_utc.minute
    war_boundary_minutes = 10 * 60

    if weekday == 3:
        return current_minutes >= war_boundary_minutes
    if weekday in [4, 5, 6]:
        return True
    if weekday == 0:
        return current_minutes < war_boundary_minutes
    return False


def lade_aktuelles_rennen() -> dict | None:
    """Holt currentriverrace EINMAL pro Lauf. None heisst: keine Daten.

    Frueher holten der CSV-Export und der Radar die Ressource je selbst.
    Fiel einer der beiden Abrufe aus, widersprachen sich die Haelften der
    Seite: Die Beförderungsprüfung hielt die Fame des letzten Kriegs fuer
    aktuell (Regel 10), die Teilnahme-Bilanz versprach Decks von gestern
    (Regel 20), und die Mahnwache meldete "Alle haben gespielt", 100 %
    Tagesziel, obwohl niemand gespielt hatte. Ein Abruf, ein Zustand: Phase,
    Live-Fame, Mahnwache, Radar und Kriegstag-Ablage stammen jetzt aus
    derselben Antwort und koennen sich nicht mehr widersprechen.
    """
    if not API_TOKEN:
        return None
    headers = {"Authorization": f"Bearer {API_TOKEN}", "Accept": "application/json"}
    try:
        resp = requests.get(f"{BASE_URL}/clans/{CLAN_TAG}/currentriverrace",
                            headers=headers, timeout=30)
    except Exception as e:
        print(f"⚠️ currentriverrace nicht erreichbar: {e}")
        return None
    if resp.status_code != 200:
        print(f"⚠️ currentriverrace nicht verfügbar ({resp.status_code}).")
        return None
    try:
        daten = resp.json()
    except ValueError as e:
        print(f"⚠️ currentriverrace lieferte kein JSON: {e}")
        return None
    return daten if isinstance(daten, dict) else None


def kriegsphase_de(rennen: dict | None) -> str:
    """Phase aus demselben Abruf, der auch Fame und Mahnwache liefert.

    Ohne Daten: KRIEGSPHASE_UNBEKANNT. Der fruehere Rueckfall riet die Phase
    aus dem Wochentag - eine erfundene Angabe (Regel 18), die erst zusammen
    mit der leeren Mahnwache zur falschen Entwarnung wurde.
    """
    if not rennen:
        return KRIEGSPHASE_UNBEKANNT
    period_type = rennen.get("periodType") or ""
    if not period_type:
        return KRIEGSPHASE_UNBEKANNT
    if period_type == "colosseum":
        return "Colosseum"
    if period_type == "warDay":
        return "Clankrieg"
    return "Trainingstag"


def load_member_memory() -> dict:
    default_memory = {"current_players": {}, "ever_seen_players": {}, "pending_events": []}
    if not member_memory_path.exists():
        return default_memory

    # Unlesbar oder unbekannte Form: Abbruch statt Neuanfang. Ein Neuanfang
    # machte alle Mitglieder zu "neuen", ueberschrieb first_seen und loeschte
    # die Liste der frueheren Mitglieder (Rueckkehr-Warnung).
    loaded = lade_zustandsdatei(member_memory_path, default_memory)
    if (
        "current_players" in loaded and isinstance(loaded["current_players"], dict)
        and "ever_seen_players" in loaded and isinstance(loaded["ever_seen_players"], dict)
    ):
        loaded.setdefault("pending_events", [])
        if not isinstance(loaded["pending_events"], list):
            loaded["pending_events"] = []
        return loaded

    # Migration alter Struktur
    if "players" in loaded and isinstance(loaded["players"], dict):
        return {
            "current_players": loaded["players"],
            "ever_seen_players": loaded["players"].copy(),
            "pending_events": []
        }

    raise ZustandsdateiDefekt(
        "member_memory.json hat eine unbekannte Form (weder current_players/"
        "ever_seen_players noch players)")


def save_member_memory(member_memory: dict) -> None:
    with open(member_memory_path, "w", encoding="utf-8") as f:
        json.dump(member_memory, f, ensure_ascii=False, indent=4)


def baue_teilnahme_html(kriegstage: dict, t_fn, krieg_laeuft: bool = False,
                        heutiger_kriegstag: str | None = None) -> str:
    """Die Teilnahme-Bilanz des laufenden Rennens, Clan gegen Clan.

    Warum diese Karte mit der ABSOLUTEN Deckzahl fuehrt und nicht mit der
    Quote: Die Clans haben unterschiedlich viele Mitglieder, also
    unterschiedlich viele moegliche Decks. An echten Zahlen gemessen
    (Rennen vom 13.12.2026) korreliert die gespielte Deckzahl mit +0,95 zu
    den Medaillen, die Quote in Prozent nur mit +0,47 - ein kleiner Clan
    kann 64 % spielen und trotzdem Letzter sein, weil 64 % von 152 eben
    weniger sind als 50 % von 200. Eine reine Prozentanzeige wuerde die
    Aussage dieser Karte also gerade widerlegen.

    Beide Zahlen stehen deshalb nebeneinander: die Quote sagt, wie gut ein
    Clan sich selbst ausschoepft, die absolute Zahl entscheidet das Rennen.
    """
    tage = kriegstage.get("tage") or {}
    if not tage:
        return ""

    # Ueber alle bisherigen Kriegstage aufsummieren.
    summe: dict = {}
    for tag_key in sorted(tage):
        for clan_tag, w in (tage[tag_key] or {}).items():
            e = summe.setdefault(clan_tag, {"name": w.get("name", ""), "decks": 0,
                                            "moeglich": 0, "medaillen": 0, "tage": 0})
            e["name"] = w.get("name", e["name"])
            e["decks"] += int(w.get("decks", 0))
            e["moeglich"] += int(w.get("moeglich", 0))
            e["medaillen"] += int(w.get("medaillen", 0))
            e["tage"] += 1
    if not summe:
        return ""

    unser_tag = CLAN_TAG.replace("%23", "#")
    reihen = sorted(summe.items(), key=lambda kv: kv[1]["decks"], reverse=True)
    max_decks = max(e["decks"] for _, e in reihen) or 1

    # Welche Kriegstage wirklich drinstehen. len(tage) waere die Zahl der
    # gespeicherten Tage: am 13.12.2026 stand "Kriegstag 1 bis 1" auf der
    # Seite, obwohl Sonntag der VIERTE Kriegstag des Rennens war.
    nummern = sorted(kriegstag_nummer(k) for k in tage)
    luecke = nummern != list(range(1, len(nummern) + 1))
    if len(nummern) == 1:
        welche = t_fn(f"Kriegstag {nummern[0]} von 4",
                      f"war day {nummern[0]} of 4")
    elif luecke:
        welche = t_fn(f"Kriegstag {', '.join(str(n) for n in nummern)} von 4",
                      f"war days {', '.join(str(n) for n in nummern)} of 4")
    else:
        welche = t_fn(f"Kriegstag 1 bis {nummern[-1]} von 4",
                      f"war days 1 to {nummern[-1]} of 4")

    # Die Sortierung muss dastehen: Diese Karte ordnet nach gespielten Decks,
    # der Radar darueber nach Medaillen. Ohne den Hinweis liest sich unser
    # letzter Platz hier wie ein letzter Platz im Rennen.
    kopf = t_fn(f"Erfasst: {welche}, zusammengezählt – sortiert nach gespielten Decks.",
                f"Recorded: {welche}, added up – sorted by decks played.")
    if luecke or (nummern and nummern[0] > 1):
        kopf += " " + t_fn("Frühere Kriegstage wurden noch nicht erfasst.",
                           "Earlier war days were not recorded yet.")
    html = (
        "<div class='info-box teilnahme-bilanz' style=\"border-left-color:#22d3ee; "
        "background:rgba(8,51,68,0.25); margin-bottom:25px;\">"
        f"<h3 style='margin-top:0; color:#22d3ee; margin-bottom:4px; font-size:1.2em;'>"
        f"🚣 {t_fn('Wer mitkämpft, gewinnt', 'Taking part is what wins')}</h3>"
        f"<p style='margin:0 0 14px; font-size:0.85em; color:#94a3b8;'>{kopf}</p>"
    )

    for clan_tag, e in reihen:
        ist_wir = clan_tag == unser_tag
        quote = e["decks"] / e["moeglich"] if e["moeglich"] else 0.0
        pro_deck = e["medaillen"] / e["decks"] if e["decks"] else 0.0
        breite = e["decks"] / max_decks * 100
        farbe = "#22d3ee" if ist_wir else "#64748b"
        name = esc(e["name"]) + (f" <b>({t_fn('WIR', 'US')})</b>" if ist_wir else "")
        gewicht = "700" if ist_wir else "500"

        html += (
            f"<div style='margin-bottom:12px;'>"
            f"<div style='display:flex; justify-content:space-between; align-items:baseline; "
            f"gap:10px; font-size:0.9em; margin-bottom:4px;'>"
            f"<span style='color:#e2e8f0; font-weight:{gewicht};'>{name}</span>"
            f"<span style='color:#cbd5e1; white-space:nowrap;'>"
            f"<b style='color:{farbe}; font-size:1.05em;'>{e['decks']}</b>"
            f"<span style='color:#64748b;'> / {e['moeglich']} {t_fn('Decks', 'decks')} "
            f"({quote:.0%})</span></span></div>"
            f"<div style='height:9px; background:rgba(148,163,184,0.15); border-radius:5px; "
            f"overflow:hidden;'>"
            f"<div style='width:{breite:.1f}%; height:100%; background:{farbe}; "
            f"border-radius:5px;'></div></div>"
            f"<div style='font-size:0.75em; color:#64748b; margin-top:3px;'>"
            # Tausenderpunkt nur auf die Zahl, nicht auf den ganzen Abschnitt:
            # sonst trifft das replace irgendwann ein Komma im Text daneben.
            f"{format(e['medaillen'], ',').replace(',', '.')} "
            f"{t_fn('Medaillen', 'medals')}"
            + (f" · {pro_deck:.0f} {t_fn('pro Deck', 'per deck')}" if e["decks"] else "")
            + "</div></div>"
        )

    # "Heute noch offen" darf NUR aus dem heutigen Kriegstag kommen.
    # krieg_laeuft stammt aus dem currentriverrace-Abruf des CSV-Exports,
    # die Ablage aus dem des Radars - zwei Abrufe, von denen einer
    # ausfallen kann. Faellt der Radar-Abruf aus, ist der letzte erfasste
    # Tag gestern, und dessen Reste als heutige Chance auszugeben waere
    # frei erfunden: reproduziert als "noch 156 Decks offen - genug, um
    # die 140 aufzuholen", obwohl kein einziges davon noch spielbar war.
    if heutiger_kriegstag is None:
        heutiger_kriegstag = kriegstag_schluessel()
    aktuell = max(tage) == heutiger_kriegstag
    uns_heute = (tage[max(tage)] or {}).get(unser_tag) or {}
    offen_heute = max(0, int(uns_heute.get("moeglich", 0)) - int(uns_heute.get("decks", 0)))
    html += _teilnahme_fazit(reihen, unser_tag, t_fn, offen_heute,
                             krieg_laeuft and aktuell)
    return html + "</div>"


def _teilnahme_fazit(reihen: list, unser_tag: str, t_fn, offen_heute: int,
                     krieg_laeuft: bool) -> str:
    """Der Schlusssatz – gerechnet, rueckblickend, und ohne Versprechen.

    Drei Dinge, die er frueher falsch machte:

    1. "Mehr als genug, um das zu drehen" stand unbesehen da. Bei 80 Decks
       Rueckstand und 10 offenen Decks war das schlicht falsch.
    2. Er zaehlte ALLE ungespielten Decks des Rennens als Chance. Decks
       vergangener Kriegstage sind unwiederbringlich weg; nur die des
       laufenden Tages lassen sich noch spielen.
    3. Er stand auch ausserhalb eines Kriegstags, wo es gar nichts mehr zu
       spielen gibt.

    Der Rueckblick ist immer eine Tatsache, der Ausblick nur dann, wenn
    heute noch Decks offen sind UND ein Krieg laeuft.
    """
    nach_medaillen = sorted(reihen, key=lambda kv: kv[1]["medaillen"], reverse=True)
    pos = next((i for i, (tag, _) in enumerate(nach_medaillen) if tag == unser_tag), None)
    if pos is None:
        return ""

    # Ohne Medaillen gibt es keine Platzierung. Im Kolosseum stand hier
    # frueher fuer ALLE Clans 0, und die Sortierung meldete dann den Clan
    # mit den meisten Decks als Fuehrenden - auch wenn er Letzter war.
    if not any(e["medaillen"] for _, e in reihen):
        return ""

    stil = ("margin:14px 0 0; padding-top:12px; border-top:1px solid rgba(148,163,184,0.15); "
            "font-size:0.88em; color:#cbd5e1;")

    def _ausblick(noetig: int | None = None) -> str:
        """Was heute noch geht – oder nichts, wenn nichts mehr geht."""
        if not krieg_laeuft or offen_heute <= 0:
            return ""
        if noetig is not None and offen_heute >= noetig:
            return " " + t_fn(
                f"Heute sind bei uns noch <b>{offen_heute} Decks</b> offen – genug, "
                f"um die {noetig} aufzuholen.",
                f"We still have <b>{offen_heute} decks</b> open today – enough to "
                f"close the gap of {noetig}.")
        if noetig is not None:
            return " " + t_fn(
                f"Heute sind noch <b>{offen_heute} Decks</b> offen. Die Lücke der "
                f"vergangenen Tage holt das nicht mehr ein, aber jedes Deck zählt.",
                f"<b>{offen_heute} decks</b> are still open today. That will not close "
                f"the gap from earlier days, but every deck counts.")
        return " " + t_fn(f"Heute sind noch <b>{offen_heute} Decks</b> offen.",
                          f"<b>{offen_heute} decks</b> are still open today.")

    wir = nach_medaillen[pos][1]
    if pos == 0:
        # NICHT "Wir führen das Rennen an": Diese Karte summiert die
        # Medaillen der ERFASSTEN Tage. Das Flussrennen entscheidet sich an
        # der Bootsbewegung ueber das ganze Rennen, und erfasst sind unter
        # Umstaenden nur einzelne Tage - die Ueberschrift sagt das selbst.
        # Bei Gleichstand ist es ohnehin keine Fuehrung: sorted() ist
        # stabil, bei gleichen Medaillen gewann schlicht der Erste der nach
        # Decks sortierten Liste.
        gleichauf = [e for _, e in nach_medaillen[1:]
                     if e["medaillen"] == wir["medaillen"]]
        if gleichauf:
            satz = t_fn(
                f"An den erfassten Kriegstagen liegen wir mit "
                f"<b>{esc(gleichauf[0]['name'])}</b> gleichauf.",
                f"Across the recorded war days we are level with "
                f"<b>{esc(gleichauf[0]['name'])}</b>.")
        else:
            satz = t_fn("An den erfassten Kriegstagen haben wir die meisten Medaillen.",
                        "Across the recorded war days we have the most medals.")
        return f"<p style='{stil}'>🥇 {satz}{_ausblick()}</p>"

    vorn = nach_medaillen[pos - 1][1]
    d_decks = vorn["decks"] - wir["decks"]
    name = esc(vorn["name"])

    if d_decks > 0:
        rueckblick = t_fn(
            f"<b>{name}</b> liegt an den erfassten Tagen vor uns und hat "
            f"<b>{d_decks} Decks mehr</b> gespielt.",
            f"Across the recorded days <b>{name}</b> is ahead of us and played "
            f"<b>{d_decks} more decks</b>.")
        return f"<p style='{stil}'>🎯 {rueckblick}{_ausblick(d_decks)}</p>"

    if d_decks < 0:
        # Kommt vor und wird nicht verschwiegen.
        rueckblick = t_fn(
            f"<b>{name}</b> liegt an den erfassten Tagen vor uns, obwohl wir "
            f"<b>{-d_decks} Decks mehr</b> gespielt haben – hier entscheiden die Siege, "
            f"nicht die Menge.",
            f"<b>{name}</b> is ahead although we played <b>{-d_decks} more decks</b> – "
            f"here the wins decide, not the volume.")
    else:
        rueckblick = t_fn(
            f"<b>{name}</b> liegt an den erfassten Tagen vor uns, bei <b>gleicher Deckzahl</b>.",
            f"<b>{name}</b> is ahead with the <b>same number of decks</b>.")
    return f"<p style='{stil}'>🎯 {rueckblick}{_ausblick()}</p>"


# === 4. HTML Templates ===

def render_html_template(
    clan_name,
    heute_datum,
    header_img_src,
    hype_balken_html,
    radar_html,
    teilnahme_html,
    mahnwache_html,
    clan_ampel_html,
    weekly_summary_html,
    coach_html,
    clan_avg,
    clan_avg_points_per_deck,
    top_performers,
    top_spender,
    pusher_html,
    pusher_chat,
    records,
    urlaub_html,
    top_aufsteiger,
    admin_blob_json,
    table_html,
    deck_html,
    impressum_html,
    datenschutz_html,
    clan_overview_html="",
    konsequenzen_html="",
    leistungstraeger_html="",
    fame_zeitraum="",
    score_erklaerung="",
    score_gewichte_kurz="",
    deck_anteil_satz="",
    deck_nenner_satz="",
    opponent_meta_html="",
    warlog_data=None,
    join_cta_html=""
):
    # "</" maskieren, damit ein Wert wie "</script>" den Script-Block nicht vorzeitig beendet.
    warlog_json = json.dumps(warlog_data or {}, ensure_ascii=False).replace("</", "<\\/")
    # Schwellenwert im Regeltext: kommt aus config.py, damit Text und Bewertung nicht auseinanderlaufen.
    strike_threshold_txt = APP_CONFIG["STRIKE_THRESHOLD"]
    return f"""<!DOCTYPE html>
    <html lang="de">
    <head>
        <meta charset='utf-8'>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Auswertung: {clan_name}</title>
        <meta name="description" content="Wöchentliche Clan-Auswertung von {clan_name} ({CLAN_TAG_RAW}): Kriegsteilnahme, Deck-Nutzung und Fame je Mitglied, Top-Decks und Clan-Regeln.">
        <meta name="theme-color" content="#0f172a">
        <!-- Favicon als Inline-SVG: keine zusaetzliche Datei, keine zweite Anfrage
             und vor allem kein fremder Host (Regel 10). Ohne das fragt jeder
             Browser /favicon.ico an und bekommt eine 404. -->
        <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%230f172a'/%3E%3Crect x='7' y='16' width='4.5' height='9' rx='1.2' fill='%2338bdf8'/%3E%3Crect x='13.75' y='11' width='4.5' height='14' rx='1.2' fill='%2310b981'/%3E%3Crect x='20.5' y='7' width='4.5' height='18' rx='1.2' fill='%23fbbf24'/%3E%3C/svg%3E">
        <style>
            /* Nunito wird selbst ausgeliefert, NICHT von Google Fonts geladen – sonst ginge bei
               jedem Seitenaufruf die IP der Besucher an einen Google-Server (in DE abmahnrelevant).
               Die Dateien liegen unter fonts/ im Repo (SIL Open Font License, fonts/OFL.txt).
               Es ist eine Variable Font: eine Datei deckt 400–800 ab, daher der Bereich in
               font-weight. Zwei Subsets: latin deckt Deutsch/Englisch, latin-ext internationale
               Spielernamen (z. B. polnische oder türkische Zeichen). */
            @font-face {{
                font-family: 'Nunito';
                font-style: normal;
                font-weight: 400 800;
                font-display: swap;
                src: url('fonts/nunito-latin.woff2') format('woff2');
                unicode-range: U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD;
            }}
            @font-face {{
                font-family: 'Nunito';
                font-style: normal;
                font-weight: 400 800;
                font-display: swap;
                src: url('fonts/nunito-latin-ext.woff2') format('woff2');
                unicode-range: U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C0, U+2113, U+2C60-2C7F, U+A720-A7FF;
            }}
            html[lang="de"] .i18n-en {{ display: none !important; }}
            html[lang="en"] .i18n-de {{ display: none !important; }}
            .lang-toggle {{ position: absolute; top: 16px; right: 16px; display: inline-flex; gap: 0; background: rgba(15,23,42,0.85); border: 1px solid rgba(255,255,255,0.18); border-radius: 999px; padding: 3px; z-index: 5; backdrop-filter: blur(4px); box-shadow: 0 4px 12px rgba(0,0,0,0.4); }}
            .lang-toggle button {{ background: transparent; color: #94a3b8; border: 0; padding: 6px 14px; border-radius: 999px; font-family: inherit; font-weight: 800; font-size: 0.85em; letter-spacing: 0.06em; cursor: pointer; transition: all 0.2s ease; }}
            .lang-toggle button:hover {{ color: #fff; }}
            .lang-toggle button.active {{ background: #38bdf8; color: #0f172a; box-shadow: 0 2px 6px rgba(56,189,248,0.45); }}
            @media (max-width: 600px) {{ .lang-toggle {{ top: 10px; right: 10px; padding: 2px; }} .lang-toggle button {{ padding: 5px 10px; font-size: 0.78em; }} }}
            /* overflow-x NUR auf <html>. Auf <body> macht es den Body zum Scroll-Container,
               dadurch verliert jedes position:sticky darin (Tab-Leiste, Tabellenkoepfe) seine
               Wirkung. Auf <html> wird der Wert an den Viewport weitergereicht – sticky bleibt heil. */
            html {{ width: 100%; max-width: 100%; overflow-x: hidden; }}
            body {{ width: 100%; max-width: 100%; font-family: 'Nunito', 'Segoe UI', system-ui, -apple-system, 'Helvetica Neue', Arial, sans-serif; margin: 0; padding: 0; background: radial-gradient(1100px 600px at 50% -5%, rgba(56, 189, 248, 0.10), transparent 60%), linear-gradient(180deg, #0f172a 0%, #131f38 45%, #0f172a 100%); background-attachment: fixed; color: #f8fafc; }}
            .container {{ max-width: 1200px; margin: auto; padding: 20px; box-sizing: border-box; }}
            .header-container {{ position: relative; background: linear-gradient(rgba(15, 23, 42, 0.7), rgba(15, 23, 42, 0.9)), url('{header_img_src}') no-repeat center center; background-size: cover; border-radius: 12px; padding: 40px 20px; margin-top: 20px; margin-bottom: 20px; text-align: center; border: 1px solid rgba(255, 255, 255, 0.1); box-shadow: 0 4px 15px rgba(0, 0, 0, 0.3); }}
            .header-title {{ font-weight: 800; color: #ffffff; font-size: 2.2em; margin: 0; text-shadow: 0 2px 4px rgba(0,0,0,0.5); letter-spacing: 1px; }}
            .header-date {{ font-weight: 400; font-size: 0.45em; color: #cbd5e1; display: block; margin-top: 10px; letter-spacing: 0px; }}
            .header-mobile-tip {{ display: block; font-size: 0.55em; color: #f8fafc; margin-top: 15px; font-weight: 800; letter-spacing: 0.5px; text-shadow: 0 2px 4px rgba(0,0,0,0.8); }}
            /* Der Quer-halten-Tipp stand auch am Desktop, wo er nichts besagt.
               Oberhalb von 768px gibt es kein Platzproblem, also weg damit. */
            @media (min-width: 769px) {{ .header-mobile-tip.nur-schmal {{ display: none; }} }}

            /* Hinweis auf eine neuere Fassung. Ersetzt den fruehren Dauertext
               "bitte die Seite manuell neu laden (F5)": Der stand immer da,
               auch wenn die Seite die aktuellste war, und half genau dann
               nicht, wenn man ihn gebraucht haette. Jetzt erscheint er nur,
               wenn es wirklich etwas Neues gibt. */
            .neue-version {{ position: fixed; left: 50%; transform: translateX(-50%) translateY(140%);
                bottom: 18px; z-index: 2000; display: flex; align-items: center; gap: 12px;
                max-width: calc(100vw - 24px); padding: 12px 16px; border-radius: 10px;
                background: #38bdf8; color: #0f172a; font-weight: 700;
                box-shadow: 0 8px 24px rgba(0,0,0,0.45); transition: transform 0.25s ease; }}
            .neue-version.sichtbar {{ transform: translateX(-50%) translateY(0); }}
            .neue-version button {{ background: #0f172a; color: #e2e8f0; border: 0; border-radius: 7px;
                padding: 8px 14px; font: inherit; font-weight: 700; cursor: pointer; }}
            .neue-version button:hover {{ background: #1e293b; }}
            .neue-version button:focus-visible {{ outline: 3px solid #0f172a; outline-offset: 2px; }}
            @media (prefers-reduced-motion: reduce) {{ .neue-version {{ transition: none; }} }}

            .tab-container {{ display: flex; gap: 10px; margin-bottom: 30px; border-bottom: 2px solid rgba(255,255,255,0.1); padding-bottom: 15px; position: sticky; top: -1px; background: rgba(15, 23, 42, 0.98); z-index: 1000; padding-top: 15px; overflow-x: auto; white-space: nowrap; scrollbar-width: none; box-shadow: 0 4px 10px rgba(0,0,0,0.2); }}
            .tab-container::-webkit-scrollbar {{ display: none; }}
            .tab-btn {{ flex: 1; background: rgba(30, 41, 59, 0.8); color: #94a3b8; border: 1px solid rgba(255,255,255,0.1); padding: 14px 20px; border-radius: 8px; font-weight: 600; font-size: 1.05em; cursor: pointer; transition: all 0.2s ease; font-family: inherit; min-width: max-content; }}
            .tab-btn:hover {{ background: rgba(56, 189, 248, 0.2); color: #fff; }}
            .tab-btn.active {{ background: #38bdf8; color: #0f172a; border-color: #38bdf8; font-weight: 800; box-shadow: 0 4px 10px rgba(56, 189, 248, 0.3); }}

            /* Im Hochformat passt nur ein Reiter nebeneinander: gemessen auf 375 px
               waren 351 px sichtbar bei 747 px Inhalt, also war allein "Übersicht"
               zu sehen. Wischen ging zwar, nur sah man das nirgends. Bei vier
               Reitern reicht ein Umbruch auf zwei Zeilen, dann sind alle sichtbar.
               white-space und min-width muessen mit zurueckgesetzt werden, sonst
               verhindern sie den Umbruch. */
            @media (max-width: 640px) {{
                .tab-container {{ flex-wrap: wrap; white-space: normal; overflow-x: visible; gap: 8px; }}
                .tab-btn {{ flex: 1 1 calc(50% - 4px); min-width: 0; padding: 12px 10px; font-size: 0.95em; }}
            }}
            .tab-content {{ display: none; animation: fadeIn 0.4s ease-in-out; }}
            .tab-content.active {{ display: block; }}
            /* Bewusst nur opacity: ein transform auf .tab-content erzeugt einen Containing Block
               und setzt waehrend der Animation die sticky Tabellenkoepfe darin ausser Kraft. */
            @keyframes fadeIn {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}
            @media (prefers-reduced-motion: reduce) {{
                .tab-content {{ animation: none; }}
                * {{ scroll-behavior: auto !important; }}
            }}
            :focus-visible {{ outline: 3px solid #38bdf8; outline-offset: 2px; border-radius: 4px; }}
            /* Nur fuer Screenreader – sichtbar ausgeblendet, aber vorlesbar. */
            .visually-hidden {{ position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }}

            .welcome-box {{ background: linear-gradient(135deg, rgba(30, 41, 59, 0.95), rgba(15, 23, 42, 0.95)); border-left: 5px solid #fbbf24; padding: 25px 30px; border-radius: 12px; margin-bottom: 30px; font-size: 1.05em; color: #e2e8f0; line-height: 1.7; box-shadow: 0 8px 25px rgba(0, 0, 0, 0.3); border: 1px solid rgba(251, 191, 36, 0.2); }}
            .welcome-box p {{ margin: 0 0 12px 0; }}
            .welcome-box p:last-child {{ margin: 0; }}
            .welcome-title {{ font-size: 1.4em; color: #fbbf24; margin-top: 0; margin-bottom: 15px; font-weight: 800; display: flex; align-items: center; gap: 10px; }}

            .info-box {{ background: rgba(30, 41, 59, 0.85); border-left: 5px solid #38bdf8; padding: 20px 25px; border-radius: 8px; margin-bottom: 40px; font-size: 1em; color: #e2e8f0; line-height: 1.6; box-shadow: 0 4px 15px rgba(0, 0, 0, 0.2); border: 1px solid rgba(255, 255, 255, 0.05); }}
            .signal-board {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 15px; margin-bottom: 25px; }}
            .signal-card {{ background: rgba(30, 41, 59, 0.8); border-radius: 12px; padding: 18px 20px; border: 1px solid rgba(255,255,255,0.08); box-shadow: 0 4px 15px rgba(0,0,0,0.18); }}
            .signal-card h4 {{ margin: 0 0 8px 0; color: #cbd5e1; font-size: 0.95em; font-weight: 700; }}
            .signal-value {{ font-size: 1.8em; font-weight: 800; margin-bottom: 6px; }}
            .signal-state {{ font-size: 0.9em; font-weight: 700; }}
            .focus-badge {{ display: inline-block; margin-left: 8px; padding: 3px 8px; border-radius: 999px; font-size: 0.72em; font-weight: 800; vertical-align: middle; }}
            .dashboard {{ display: flex; gap: 20px; margin-bottom: 30px; flex-wrap: wrap; }}
            .card {{ flex: 1; min-width: 220px; background: rgba(30, 41, 59, 0.8); padding: 20px 25px; border-radius: 12px; border: 1px solid rgba(255, 255, 255, 0.08); box-shadow: 0 4px 15px rgba(0, 0, 0, 0.2); }}
            .card h3 {{ font-weight: 600; font-size: 1.1em; margin-top: 0; color: #cbd5e1; }}
            .card.avg {{ border-top: 4px solid #38bdf8; }}
            .card.top {{ border-top: 4px solid #fbbf24; }}
            .card.aufsteiger {{ border-top: 4px solid #10b981; }}
            .card.spender {{ border-top: 4px solid #a855f7; }}
            .card.leecher {{ border-top: 4px solid #64748b; }}
            .card.pusher {{ border-top: 4px solid #f97316; }}
            .card.hof {{ border-top: 4px solid #8b5cf6; }}
            .card.urlaub {{ border-top: 4px solid #0ea5e9; }}
            .card.messenger {{ border-top: 4px solid #f1c40f; width: 100%; flex: 100%; }}
            .card h1 {{ font-weight: 800; font-size: 2.5em; margin: 10px 0; color: #38bdf8; }}
            .card ul {{ margin: 0; padding-left: 20px; font-size: 1.05em; line-height: 1.6; color: #f1f5f9; }}

            .deck-slider {{ display: flex; overflow-x: auto; gap: 20px; padding-bottom: 20px; scroll-snap-type: x mandatory; }}
            .deck-slider::-webkit-scrollbar {{ height: 8px; }}
            .deck-slider::-webkit-scrollbar-track {{ background: rgba(0,0,0,0.2); border-radius: 4px; }}
            .deck-slider::-webkit-scrollbar-thumb {{ background: #38bdf8; border-radius: 4px; }}

            .deck-card {{ background: rgba(30, 41, 59, 0.8); border: 1px solid rgba(255,255,255,0.1); border-radius: 12px; padding: 20px; flex: 0 0 300px; scroll-snap-align: start; box-shadow: 0 4px 15px rgba(0,0,0,0.2); border-top: 4px solid #f97316; display: flex; flex-direction: column; }}
            .archetype-badge {{ display: inline-block; background: rgba(249, 115, 22, 0.15); color: #f97316; padding: 4px 8px; border-radius: 6px; font-size: 0.8em; font-weight: bold; margin-bottom: 15px; border: 1px solid rgba(249, 115, 22, 0.3); text-align: center; }}
            .deck-header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 15px; flex-wrap: wrap; gap: 10px; }}
            .winrate {{ background: rgba(16, 185, 129, 0.2); color: #10b981; padding: 4px 8px; border-radius: 6px; font-weight: bold; font-size: 0.85em; margin-left: auto; }}
            .deck-images {{ display: flex; flex-wrap: wrap; justify-content: center; background: rgba(0,0,0,0.3); padding: 10px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.05); }}
            /* height: auto ist hier Pflicht, nicht Kosmetik: Die Bilder tragen
               width='300' height='360' als Attribut. Setzt man per CSS nur die
               Breite, bleibt die Attribut-Hoehe von 360px stehen – gemessen am
               22.09.2026 wurde jede Karte als 64x360 gequetscht (Verhaeltnis 0,18
               statt 0,83). Erst mit height:auto greift das Seitenverhaeltnis.
               aspect-ratio haelt den Platz zusaetzlich frei, wenn die Karten-
               bilder von Supercell blockiert werden (Adblocker, strenge Browser) –
               sonst faellt das Deck in sich zusammen. */
            .deck-images img {{ width: 23%; height: auto; aspect-ratio: 300 / 360; margin: 1%; border-radius: 4px; }}
            .copy-btn {{ display: block; text-align: center; text-decoration: none; padding: 10px; border-radius: 8px; font-weight: bold; margin-top: 8px; transition: 0.2s; border: 1px solid rgba(255,255,255,0.1); }}
            .copy-btn:hover {{ opacity: 0.8; }}

            /* Spieler-Suche ueber der Detail-Auswertung */
            .spieler-suche {{ background: rgba(30, 41, 59, 0.8); border: 1px solid rgba(255,255,255,0.08); border-left: 4px solid #38bdf8; border-radius: 10px; padding: 16px 20px; margin-bottom: 25px; box-shadow: 0 4px 15px rgba(0,0,0,0.2); }}
            .spieler-suche label {{ display: block; color: #cbd5e1; font-weight: 700; font-size: 0.95em; margin-bottom: 10px; }}
            .suche-zeile {{ display: flex; gap: 10px; flex-wrap: wrap; }}
            .spieler-suche input[type="search"] {{ flex: 1 1 240px; min-width: 0; background: rgba(0,0,0,0.4); color: #fff; border: 1px solid rgba(255,255,255,0.2); border-radius: 8px; padding: 12px 14px; font-family: inherit; font-size: 1em; }}
            .spieler-suche input[type="search"]::placeholder {{ color: #64748b; }}
            .spieler-suche button {{ background: rgba(56,189,248,0.15); color: #38bdf8; border: 1px solid rgba(56,189,248,0.35); border-radius: 8px; padding: 12px 16px; font-family: inherit; font-weight: 700; font-size: 0.95em; cursor: pointer; white-space: nowrap; }}
            .spieler-suche button:hover {{ background: rgba(56,189,248,0.28); color: #fff; }}
            .stufen-filter {{ display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }}
            .stufe-btn {{ background: rgba(15, 23, 42, 0.7); color: #94a3b8; border: 1px solid rgba(255,255,255,0.12); border-radius: 999px; padding: 8px 14px; font-family: inherit; font-weight: 700; font-size: 0.85em; cursor: pointer; transition: all 0.15s ease; }}
            .stufe-btn:hover {{ background: rgba(56,189,248,0.18); color: #fff; }}
            .stufe-btn.aktiv {{ background: #38bdf8; color: #0f172a; border-color: #38bdf8; }}
            /* Stufe ist gerade unbesetzt: Knopf bleibt sichtbar (das Stufensystem soll
               immer vollstaendig erkennbar sein), aber gedaempft. Ausblenden waere
               irrefuehrend – dann sieht es aus, als gaebe es die Stufe nicht mehr. */
            .stufe-btn.leer {{ opacity: 0.45; }}
            .stufe-btn .anzahl {{ opacity: 0.75; font-weight: 600; margin-left: 4px; }}
            #spieler-suche-status {{ margin: 10px 0 0 0; font-size: 0.9em; color: #94a3b8; min-height: 1.2em; }}
            #spieler-suche-status.kein-treffer {{ color: #fbbf24; font-weight: 700; }}
            /* Ausblenden per Klasse statt inline-style: die Tabelle wechselt je nach
               Bildschirmbreite zwischen table-row und block – ein fester Wert waere falsch. */
            .suche-versteckt {{ display: none !important; }}

            .tier-section {{ position: relative; }}
            .tier-title {{ margin: 0; padding: 15px 0 10px 0; font-weight: 800; font-size: 1.4em; color: #fbbf24; border-bottom: 2px solid rgba(255,255,255,0.1); }}
            table {{ width: 100%; table-layout: fixed; border-collapse: collapse; background: rgba(15, 23, 42, 0.9); border-radius: 8px; margin-bottom: 30px; border: 1px solid rgba(255, 255, 255, 0.1); }}
            /* Spieler 18%->16% zugunsten der Status-Spalte (siehe nth-child(3)).
               179px reichen fuer die realen Ingame-Namen weiterhin locker. */
            th:nth-child(1) {{ width: 16%; }}
            th:nth-child(2) {{ width: 12%; text-align: center; }}
            /* 10%->12%: Das "➔ BEFÖRDERN"-Badge ist ~120px breit und passte sonst nicht
               in die Zelle (table-layout: fixed schneidet nicht ab, es ragte in "Dabei"). */
            th:nth-child(3) {{ width: 12%; text-align: center; }}
            th:nth-child(4) {{ width: 9%; text-align: center; }}
            th:nth-child(5) {{ width: 10%; text-align: center; }}
            th:nth-child(6) {{ width: 9%; text-align: center; }}
            th:nth-child(7) {{ width: 10%; text-align: center; }}
            th:nth-child(8) {{ width: 9%; text-align: center; }}
            th:nth-child(9) {{ width: 13%; text-align: center; }}
            tr:nth-child(odd) {{ background-color: rgba(0, 0, 0, 0.45); }} tr:nth-child(even) {{ background-color: rgba(255, 255, 255, 0.15); }} tr:hover {{ background-color: rgba(255, 255, 255, 0.3); }}
            th, td {{ padding: 14px 8px; text-align: left; word-wrap: break-word; overflow-wrap: break-word; vertical-align: middle; }}
            td:nth-child(2), td:nth-child(4), td:nth-child(5), td:nth-child(6), td:nth-child(7), td:nth-child(8), td:nth-child(9) {{ text-align: center; }}
            /* Kein nowrap in der Status-Spalte: bei table-layout:fixed ist sie nur ~10% breit,
               das "➔ BEFÖRDERN"-Badge allein ist aber breiter. Ohne Umbruch ragte es in die
               Nachbarspalte "Dabei" und verdeckte sie. Die Rollennamen sind Einzelwoerter,
               brechen also ohnehin nicht um. */
            th:nth-child(3), td:nth-child(3) {{ text-align: center; }}

            th {{ position: sticky; top: 128px; background-color: #0f172a; color: #94a3b8; z-index: 800; font-weight: 600; font-size: 0.9em; border-bottom: 1px solid rgba(255,255,255,0.1); line-height: 1.4; box-shadow: 0 4px 5px rgba(0,0,0,0.3); }}
            td {{ border-bottom: 1px solid rgba(255, 255, 255, 0.04); font-size: 1.05em; }}

            /* inline-block: das Badge rutscht als Ganzes in die naechste Zeile,
               statt zwischen "➔" und "BEFÖRDERN" auseinandergerissen zu werden. */
            .badge-ja {{ display: inline-block; background-color: #10b981; color: #ffffff; padding: 4px 8px; border-radius: 6px; font-weight: 800; font-size: 0.8em; margin-top: 4px; white-space: nowrap; }}
            .name-col {{ font-weight: 800; color: #ffffff; }}
            .focus-pill {{ display: inline-flex; align-items: center; justify-content: center; min-width: 104px; padding: 5px 10px; border-radius: 999px; font-size: 0.8em; font-weight: 800; white-space: nowrap; }}

            .trend-cell {{ font-size: 16px !important; white-space: nowrap; line-height: 1; }}

            .wiki-table {{ width: 100%; table-layout: auto; border-collapse: collapse; background: rgba(0, 0, 0, 0.3); border-radius: 8px; margin: 15px 0; border: 1px solid rgba(255, 255, 255, 0.1); font-size: 0.85em; overflow-x: auto; }}
            .wiki-table th {{ position: static; box-shadow: none; background-color: rgba(0,0,0,0.6); }}
            .wiki-table th, .wiki-table td {{ padding: 8px 5px; border-bottom: 1px solid rgba(255,255,255,0.05); }}
            .wiki-table tr:nth-child(odd) {{ background-color: transparent; }}
            .wiki-table tr:nth-child(even) {{ background-color: rgba(255, 255, 255, 0.05); }}

            .custom-tooltip {{ position: relative; display: inline-block; cursor: help; }}
            .custom-tooltip.dotted {{ border-bottom: 1px dotted rgba(56, 189, 248, 0.5); }}
            .custom-tooltip .tooltip-text {{ visibility: hidden; width: max-content; background-color: rgba(15, 23, 42, 0.98); color: #fff; text-align: center; border-radius: 6px; padding: 6px 12px; position: absolute; z-index: 9999; bottom: 140%; left: 50%; transform: translateX(-50%); border: 1px solid rgba(255, 255, 255, 0.2); box-shadow: 0 4px 10px rgba(0,0,0,0.4); opacity: 0; transition: opacity 0.2s ease-in-out; font-size: 0.9em; font-weight: normal; font-family: 'Nunito', 'Segoe UI', system-ui, -apple-system, 'Helvetica Neue', Arial, sans-serif; }}
            .custom-tooltip .tooltip-text::after {{ content: ""; position: absolute; top: 100%; left: 50%; margin-left: -5px; border-width: 5px; border-style: solid; border-color: rgba(255, 255, 255, 0.2) transparent transparent transparent; }}
            .custom-tooltip.align-left .tooltip-text {{ left: 0; transform: none; }}
            .custom-tooltip.align-left .tooltip-text::after {{ left: 10px; margin-left: 0; }}
            .custom-tooltip:hover .tooltip-text {{ visibility: visible; opacity: 1; }}

            .accordion-btn {{ background: rgba(30, 41, 59, 0.9); color: #cbd5e1; cursor: pointer; padding: 18px 25px; width: 100%; border: none; text-align: left; font-size: 1.1em; font-weight: 600; border-radius: 8px; margin-bottom: 8px; transition: all 0.3s ease; border: 1px solid rgba(255,255,255,0.05); font-family: inherit; display: flex; justify-content: space-between; align-items: center; box-shadow: 0 2px 5px rgba(0,0,0,0.2); scroll-margin-top: 80px; }}
            .accordion-btn.active, .accordion-btn:hover {{ background: rgba(56, 189, 248, 0.15); border-color: rgba(56, 189, 248, 0.3); color: #fff; }}
            .accordion-btn::after {{ content: '+'; font-size: 1.5em; color: #38bdf8; font-weight: bold; transition: 0.3s; }}
            .accordion-btn.active::after {{ content: '−'; transform: rotate(180deg); }}
            .accordion-content {{ padding: 0 25px; background: rgba(15, 23, 42, 0.6); max-height: 0; overflow: hidden; transition: max-height 0.3s ease-out; border-radius: 0 0 8px 8px; margin-top: -8px; margin-bottom: 15px; font-size: 1em; line-height: 1.6; color: #94a3b8; border-left: 2px solid #38bdf8; }}
            .accordion-content p, .accordion-content ul {{ padding: 15px 0; margin: 0; }}
            .accordion-content li {{ margin-bottom: 8px; }}

            .name-inline {{ display: inline-flex; align-items: center; flex-wrap: wrap; gap: 6px; }}
            .spenden-cell {{ display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
            .spenden-extra {{ line-height: 1; }}
            .legal-page {{ background: rgba(15, 23, 42, 0.72); padding: 24px 28px; border-radius: 12px; border: 1px solid rgba(255,255,255,0.08); line-height: 1.7; color: #e2e8f0; }}
            .legal-page h2 {{ margin-top: 0; color: #f8fafc; font-size: 1.8em; }}
            .legal-page h3 {{ color: #38bdf8; margin-bottom: 8px; }}
            .legal-page a {{ color: #38bdf8; }}
            .legal-section {{ margin-top: 24px; }}
            .legal-section p {{ margin: 6px 0; }}
            .legal-warning {{ background: rgba(251, 191, 36, 0.12); border-left: 4px solid #fbbf24; color: #fde68a; padding: 14px 16px; border-radius: 8px; margin-bottom: 20px; }}
            .site-footer {{ margin-top: 40px; padding: 20px 0 10px 0; border-top: 1px solid rgba(255,255,255,0.08); text-align: center; color: #94a3b8; }}
            .footer-links {{ display: flex; justify-content: center; gap: 18px; flex-wrap: wrap; margin-bottom: 10px; }}
            .footer-link {{ color: #38bdf8; text-decoration: none; font-weight: 700; cursor: pointer; }}
            .footer-link:hover {{ color: #7dd3fc; }}

            /* Die Karten-Ansicht gilt NUR fuer die direkten Zeilen dieser Tabellen.
               Vorher stand hier "table:not(.war-hist-table) td" - gemeint war, den
               Kriegsverlauf auszunehmen. Der ist aber eine Tabelle IN der
               Spielertabelle, und die aeussere erfuellt das :not(), also griffen
               alle Kartenregeln doch auf die inneren Zellen durch. Mit (0,2,2)
               schlugen sie dabei sogar .war-history-row (0,1,0), weshalb sich der
               Verlauf am Handy nicht mehr zuklappen liess, die Spaltenkoepfe
               verschwanden und jede Kriegszeile die Beschriftungen der
               Spielertabelle trug ("Spieler: 30.11.2026", "Check: 2600").
               Kindketten koennen die verschachtelte Tabelle nicht erreichen. */
            @media (max-width: 768px) {{
                body {{ background-attachment: scroll; }}
                .container {{ max-width: 100%; padding: 12px; }}
                .header-container {{ padding: 28px 16px; }}
                .header-title {{ font-size: 1.6em; }}
                .tier-title {{ position: static; font-size: 1.15em; padding: 12px 0 10px 0; }}
                table:not(.radar-table):not(.war-hist-table), .wiki-table {{
                    width: 100%;
                    table-layout: auto;
                    border: none;
                    background: transparent;
                    margin-bottom: 18px;
                }}
                table:not(.radar-table):not(.war-hist-table) > thead > tr > th, table:not(.radar-table):not(.war-hist-table) > tbody > tr > th, .wiki-table th {{ display: none; }}
                table:not(.radar-table):not(.war-hist-table) > tbody, table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row), table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td,
                .wiki-table tbody, .wiki-table tr, .wiki-table td {{
                    display: block;
                    width: 100%;
                }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row), .wiki-table tr {{
                    background: rgba(15, 23, 42, 0.92) !important;
                    border: 1px solid rgba(255,255,255,0.08);
                    border-radius: 14px;
                    margin-bottom: 14px;
                    padding: 10px 12px;
                    box-shadow: 0 4px 14px rgba(0,0,0,0.18);
                }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td, .wiki-table td {{
                    border: none;
                    padding: 8px 0;
                    display: grid;
                    grid-template-columns: 110px 1fr;
                    gap: 12px;
                    align-items: center;
                    text-align: left !important;
                    font-size: 0.98em;
                }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td::before, .wiki-table td::before {{
                    color: #94a3b8;
                    font-weight: 700;
                    font-size: 0.86em;
                    text-transform: none;
                }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(1)::before, .wiki-table td:nth-child(1)::before {{ content: "Spieler"; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(2)::before, .wiki-table td:nth-child(2)::before {{ content: "Check"; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(3)::before, .wiki-table td:nth-child(3)::before {{ content: "Status"; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(4)::before, .wiki-table td:nth-child(4)::before {{ content: "Dabei"; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(5)::before, .wiki-table td:nth-child(5)::before {{ content: "Deck-Nutzung"; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(6)::before, .wiki-table td:nth-child(6)::before {{ content: "Ø Fame/Deck"; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(7)::before, .wiki-table td:nth-child(7)::before {{ content: "Fame gesamt"; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(8)::before, .wiki-table td:nth-child(8)::before {{ content: "Trend"; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(9)::before, .wiki-table td:nth-child(9)::before {{ content: "Spenden"; }}
                /* Englische Spaltenbeschriftung der Karten-Ansicht. CSS content: laesst sich nicht
                   ueber die i18n-Spans uebersetzen, deshalb pro Sprache eine eigene Regel. */
                html[lang="en"] table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(1)::before, html[lang="en"] .wiki-table td:nth-child(1)::before {{ content: "Player"; }}
                html[lang="en"] table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(2)::before, html[lang="en"] .wiki-table td:nth-child(2)::before {{ content: "Check"; }}
                html[lang="en"] table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(3)::before, html[lang="en"] .wiki-table td:nth-child(3)::before {{ content: "Status"; }}
                html[lang="en"] table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(4)::before, html[lang="en"] .wiki-table td:nth-child(4)::before {{ content: "Present"; }}
                html[lang="en"] table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(5)::before, html[lang="en"] .wiki-table td:nth-child(5)::before {{ content: "Deck Usage"; }}
                html[lang="en"] table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(6)::before, html[lang="en"] .wiki-table td:nth-child(6)::before {{ content: "Avg Fame/Deck"; }}
                html[lang="en"] table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(7)::before, html[lang="en"] .wiki-table td:nth-child(7)::before {{ content: "Total Fame"; }}
                html[lang="en"] table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(8)::before, html[lang="en"] .wiki-table td:nth-child(8)::before {{ content: "Trend"; }}
                html[lang="en"] table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(9)::before, html[lang="en"] .wiki-table td:nth-child(9)::before {{ content: "Donations"; }}
                .wiki-table td {{ font-size: 0.92em; }}
                .name-col {{ font-size: 1.05em; }}
                .focus-pill {{ min-width: 0; width: fit-content; }}
                .trend-cell {{ font-size: 18px !important; }}
                .custom-tooltip .tooltip-text {{ max-width: 220px; width: max-content; white-space: normal; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(7), .wiki-table td:nth-child(7),
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(9), .wiki-table td:nth-child(9) {{ white-space: nowrap; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(7) > *, .wiki-table td:nth-child(7) > *,
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(9) > *, .wiki-table td:nth-child(9) > * {{ white-space: nowrap; }}
                table:not(.radar-table):not(.war-hist-table) > tbody > tr:not(.war-history-row) > td:nth-child(9) .custom-tooltip.dotted,
                .wiki-table td:nth-child(9) .custom-tooltip.dotted {{ border-bottom: none !important; }}
                .spenden-cell .custom-tooltip.dotted {{ border-bottom: none; }}
                .radar-table {{ width: 100%; table-layout: auto !important; font-size: 0.78em !important; }}
                .radar-table colgroup {{ display: none; }}
                .radar-table th {{ display: table-cell; position: static; box-shadow: none; font-size: 0.78em; padding: 6px 3px; }}
                .radar-table tbody {{ display: table-row-group; }}
                .radar-table tr {{ display: table-row; background: transparent !important; border: none; box-shadow: none; padding: 0; }}
                .radar-table td {{ display: table-cell; width: auto; padding: 8px 3px; border-bottom: 1px solid rgba(255,255,255,0.05); text-align: center !important; vertical-align: middle; word-break: break-word; }}
                .radar-table td:first-child {{ text-align: left !important; }}
                .radar-table td::before {{ content: none !important; }}
            }}
            @media (orientation: landscape) and (max-width: 1024px) {{
                body {{ background-attachment: scroll; }}
                .container {{ max-width: 100%; padding: 12px 14px; }}
                table:not(.radar-table):not(.war-hist-table) {{ table-layout: auto; font-size: 0.82em; }}
                /* Auch hier Kindkette: sonst wuerden im Querformat die Spaltenkoepfe
                   des Kriegsverlaufs mitkleben, der ja in der Tabelle steckt. */
                table:not(.radar-table):not(.war-hist-table):not(.wiki-table) > thead > tr > th,
                table:not(.radar-table):not(.war-hist-table):not(.wiki-table) > tbody > tr > th {{
                    position: sticky;
                    /* Muss >= Hoehe der sticky Tab-Leiste sein (gemessen 86px), sonst schiebt
                       sich der Tabellenkopf unter die Navigation. */
                    top: 88px;
                    white-space: nowrap;
                    padding: 8px 5px;
                    font-size: 0.8em;
                }}
                td:not(.radar-table td):not(.wiki-table td) {{ padding: 8px 5px; }}
                .focus-pill {{ min-width: 72px; font-size: 0.72em; padding: 3px 7px; }}
                .name-col {{ font-size: 0.95em; }}
                .tier-title {{ font-size: 1.2em; }}
            }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header-container">
                <div class="lang-toggle" role="group" aria-label="Language">
                    <button type="button" data-lang="de" aria-pressed="true">DE</button>
                    <button type="button" data-lang="en" aria-pressed="false">EN</button>
                </div>
                <h1 class="header-title"><button type="button" onclick="toggleChat()" aria-controls="admin-chat-container" aria-expanded="false" data-i18n-attr="title" data-i18n-de="Bereich der Clanleitung ein-/ausblenden" data-i18n-en="Toggle clan leadership area" title="Bereich der Clanleitung ein-/ausblenden" style="background: none; border: 0; padding: 0; font: inherit; color: inherit; cursor: pointer;"><span aria-hidden="true">📊</span><span class="visually-hidden">{t('Bereich der Clanleitung', 'Clan leadership area')}</span></button> {t('Clan-Auswertung', 'Clan Report')}: {clan_name} <br>
                <span class="header-date">{t('Stand', 'As of')}: {heute_datum}</span>
                <span class="header-mobile-tip nur-schmal">{t('📱 Tipp: Für die beste Übersicht am Handy bitte quer halten 🔄', '📱 Tip: For the best view on mobile, hold the device sideways 🔄')}</span></h1>
            </div>

            <div class="tab-container">
                <button class="tab-btn active" onclick="openTab(event, 'Overview')">🏠 {t('Übersicht', 'Overview')}</button>
                <button class="tab-btn" onclick="openTab(event, 'Table')">📋 {t('Detail-Auswertung', 'Detailed Stats')}</button>
                <button class="tab-btn" onclick="openTab(event, 'Wiki')">📖 {t('Regeln & System', 'Rules & System')}</button>
                <button class="tab-btn" onclick="openTab(event, 'Decks')">🃏 {t('Top-Decks', 'Top Decks')}</button>
            </div>

            <div id="Overview" class="tab-content active">
                <div class="welcome-box">
                    <h2 class="welcome-title">{t('Willkommen bei der HAMBURG-Family! 🤝', 'Welcome to the HAMBURG Family! 🤝')}</h2>
                    <p>{t('Schön, dass du über unsere Clan-Info hierher gefunden hast. Egal ob du schon ewig dabei bist oder gerade erst überlegst, uns beizutreten: Schau dich in Ruhe um!', 'Great that you found us through our clan info. Whether you have been around forever or are just thinking about joining: take a look around!')}</p>
                    <p>{t('Ein starker Clan braucht aktive Mitglieder. Auf dieser Seite tracken wir jede Woche transparent unseren Erfolg im Clankrieg und unsere Spendenbereitschaft.', 'A strong clan needs active members. On this page we transparently track our clan war success and donation behavior every week.')}</p>
                    <p>{t('Wir sind eine entspannte, aber ehrgeizige Truppe. Bei uns zählt Verlässlichkeit mehr als reine Trophäen. Wenn du einen dauerhaft aktiven Clan suchst und deine 4 Decks verlässlich spielst, bist du bei uns genau <b>richtig</b>! 🛡️', 'We are a relaxed but ambitious crew. Reliability matters more here than raw trophies. If you are looking for a persistently active clan and you reliably play your 4 decks, you are in exactly the <b>right</b> place! 🛡️')}</p>
                    <p>{t(f'Damit unser Clan langfristig erfolgreich bleibt, setzen wir auf klare und faire Regeln. Wer einmal verhindert ist, meldet sich vorab ab — das ist jederzeit okay. Zwei Dinge schauen wir uns an: Ein vollständig ausgelassener Kriegstag (0 von 4 Kämpfen) ohne Abmeldung wird direkt von der Clanleitung angesprochen. Zusätzlich läuft einmal pro Woche die automatische Auswertung: Wer dort unter einen Score von {APP_CONFIG["STRIKE_THRESHOLD"]} rutscht, bekommt einen internen Hinweis. Wie sich der Score zusammensetzt, steht unter „Regeln &amp; System“.', f'To keep our clan successful in the long run, we rely on clear and fair rules. If you cannot make it, just let us know in advance — that is always fine. We look at two things: completely skipping a war day (0 out of 4 battles) without notice is addressed directly by the clan leadership. On top of that, the automatic evaluation runs once a week: anyone dropping below a score of {APP_CONFIG["STRIKE_THRESHOLD"]} gets an internal flag. How the score is calculated is explained under "Rules &amp; System".')}</p>
                </div>

                {join_cta_html}

                {hype_balken_html}

                {radar_html}
                {teilnahme_html}
                {mahnwache_html}
                {clan_overview_html}
                {clan_ampel_html}
                {konsequenzen_html}
                {leistungstraeger_html}
                {weekly_summary_html}
                {coach_html}

                <div class="dashboard">
                    <div class="card avg">
                        <h3>📈 {t('Clan-Durchschnitt', 'Clan Average')}</h3>
                        <h1>{clan_avg}%</h1>
                    </div>
                    <div class="card avg">
                        <h3>⚔️ {t('Clan-Ø Punkte', 'Clan Avg Points')}</h3>
                        <h1>{clan_avg_points_per_deck}</h1>
                    </div>
                    <div class="card top">
                        <h3>🏆 {t('Top 3 Performer', 'Top 3 Performers')}</h3>
                        <ul>{top_performers}</ul>
                    </div>
                    <div class="card spender">
                        <h3>🃏 {t('Top 3 Spender', 'Top 3 Donors')}</h3>
                        <ul>{top_spender}</ul>
                    </div>
                    <div class="card pusher">
                        <h3>🚀 {t('Trophäen-Pusher', 'Trophy Pushers')}</h3>
                        <ul>{pusher_html}</ul>
                    </div>
                    <div class="card hof">
                        <h3>📖 {t('Hall of Fame (Ewig)', 'Hall of Fame (All-Time)')}</h3>
                        <ul style="font-size: 0.95em;">
                            <li><b>{t('Spenden-Gott', 'Donation God')}:</b> {esc(records['donations']['name'])} ({records['donations']['val']})</li>
                            <li><b>{t('Max Trophäen', 'Max Trophies')}:</b> {esc(records['trophies']['name'])} ({records['trophies']['val']} 🏆)</li>
                            <li><b>{t('Mega-Comeback', 'Mega Comeback')}:</b> {esc(records['delta']['name'])} (+{records['delta']['val']}%)</li>
                        </ul>
                    </div>
                    <div class="card urlaub">
                        <h3>🏖️ {t('Aktuell im Urlaub', 'On Vacation')}</h3>
                        <ul style="font-size: 0.95em;">{urlaub_html}</ul>
                    </div>
                    <div class="card aufsteiger">
                        <h3>🚀 {t('Größte Aufsteiger', 'Top Risers')}</h3>
                        <ul>{top_aufsteiger}</ul>
                    </div>
                    <!-- Leitungs-Bereich: steht NICHT im Klartext in dieser Datei.
                         Der Inhalt liegt verschluesselt in ADMIN_BLOB (unten im Script-Block)
                         und wird erst nach Passworteingabe im Browser entschluesselt. -->
                    <div id="admin-chat-container" style="display: none; width: 100%;">
                        <div class="card messenger" id="admin-lock">
                            <h3 style="color: #f1c40f; margin-bottom: 10px;">🔒 {t('Bereich der Clanleitung', 'Clan Leadership Area')}</h3>
                            <p style="font-size: 0.9em; color: #cbd5e1; margin-top: 0; margin-bottom: 15px;">{t('Dieser Bereich ist verschlüsselt. Bitte das Passwort der Clanleitung eingeben.', 'This area is encrypted. Please enter the clan leadership password.')}</p>
                            <form id="admin-unlock-form" style="display: flex; gap: 10px; flex-wrap: wrap; align-items: center;">
                                <label for="admin-pass" class="visually-hidden">{t('Passwort', 'Password')}</label>
                                <input type="password" id="admin-pass" autocomplete="current-password"
                                       data-i18n-attr="placeholder" data-i18n-de="Passwort" data-i18n-en="Password"
                                       placeholder="Passwort"
                                       style="flex: 1 1 200px; background: rgba(0,0,0,0.4); color: #fff; border: 1px solid rgba(255,255,255,0.2); border-radius: 6px; padding: 10px; font-family: inherit; font-size: 1em;">
                                <button type="submit"
                                        style="background: rgba(241,196,15,0.15); color: #f1c40f; border: 1px solid rgba(241,196,15,0.4); border-radius: 6px; padding: 10px 18px; font-family: inherit; font-weight: 800; font-size: 0.95em; cursor: pointer;">🔓 {t('Entsperren', 'Unlock')}</button>
                                <label style="display: flex; align-items: center; gap: 6px; color: #94a3b8; font-size: 0.85em; cursor: pointer;">
                                    <input type="checkbox" id="admin-remember"> {t('Auf diesem Gerät merken', 'Remember on this device')}
                                </label>
                            </form>
                            <p id="admin-error" role="alert" style="display: none; color: #ef4444; font-size: 0.9em; margin: 10px 0 0 0;"></p>
                        </div>
                        <div id="admin-content" style="width: 100%;"></div>
                    </div>

                </div>
            </div>

            <div id="Table" class="tab-content">
                <div style="background: rgba(30, 41, 59, 0.8); padding: 20px; border-radius: 8px; margin-bottom: 25px; font-size: 0.95em; border: 1px solid rgba(255,255,255,0.05); box-shadow: 0 4px 15px rgba(0,0,0,0.2);">
                    <h4 style="margin-top: 0; color: #38bdf8; margin-bottom: 5px;">📌 {t('Schnelle Symbol-Legende:', 'Quick Symbol Legend:')}</h4>
                    <p style="margin: 0 0 15px 0; font-size: 0.9em; color: #94a3b8; font-style: italic;">{t('Weitere Infos unter', 'More info under')} <b>📖 {t('Regeln & System', 'Rules & System')}</b>.</p>
                    <div style="display: flex; flex-wrap: wrap; gap: 15px; color: #cbd5e1;">
                        <div style="background: rgba(0,0,0,0.3); padding: 5px 10px; border-radius: 6px;"><b>🌱 {t('Welpenschutz', 'Pup Protection')}:</b> {t('Erster Clankrieg geschützt – danach volle Bewertung', 'First clan war protected – full scoring afterwards')}</div>
                        <div style="background: rgba(0,0,0,0.3); padding: 5px 10px; border-radius: 6px;"><b>⚠️ {t('Ø Punkte', 'Avg points')}:</b> {t('Auffällig niedriger Punkteschnitt pro Deck', 'Notably low points-per-deck average')} (&lt;{QUALITAET_SPIELER_SOLIDE})</div>
                        <div style="background: rgba(0,0,0,0.3); padding: 5px 10px; border-radius: 6px;"><b>🔥 Streak:</b> {t(f'{STREAK_MIN_KRIEGE}+ gewertete Kriege in Folge mit allen 16 Decks', f'{STREAK_MIN_KRIEGE}+ scored wars in a row with all 16 decks')}</div>
                    </div>
                </div>

                <h2 style="font-weight: 800; font-size: 1.8em; text-align: center; margin-top: 10px; margin-bottom: 20px; color: #ffffff;">📋 {t('Detail-Auswertung', 'Detailed Stats')}</h2>

                <div class="spieler-suche">
                    <label for="spieler-suche-feld">🔎 {t('Namen eingeben – mehrere durch Komma trennen, um sie zu vergleichen:', 'Enter names – separate several with a comma to compare them:')}</label>
                    <div class="suche-zeile">
                        <input type="search" id="spieler-suche-feld" autocomplete="off"
                               data-i18n-attr="placeholder"
                               data-i18n-de="z. B. Bensie, DST" data-i18n-en="e.g. Bensie, DST"
                               placeholder="z. B. Bensie, DST">
                        <button type="button" id="spieler-suche-reset"
                                data-i18n-attr="title"
                                data-i18n-de="Suche und Filter zurücksetzen" data-i18n-en="Clear search and filters"
                                title="Suche und Filter zurücksetzen">✕ {t('Alle', 'All')}</button>
                    </div>
                    <div class="stufen-filter" role="group"
                         data-i18n-attr="aria-label"
                         data-i18n-de="Nach Leistungsstufe filtern" data-i18n-en="Filter by performance tier"
                         aria-label="Nach Leistungsstufe filtern">
                        <button type="button" class="stufe-btn aktiv" data-tier="alle" aria-pressed="true">{t('Alle', 'All')}</button>
                        <button type="button" class="stufe-btn" data-tier="sehr-stark" aria-pressed="false">{t('Sehr stark', 'Very Strong')}</button>
                        <button type="button" class="stufe-btn" data-tier="solide-basis" aria-pressed="false">{t('Solide Basis', 'Solid Base')}</button>
                        <button type="button" class="stufe-btn" data-tier="mehr-drin" aria-pressed="false">{t('Mehr drin', 'Underperforming')}</button>
                        <button type="button" class="stufe-btn" data-tier="ausbaufaehig" aria-pressed="false">{t('Ausbaufähig', 'Room to Grow')}</button>
                        <button type="button" class="stufe-btn" data-tier="noch-nicht-bewertbar" aria-pressed="false">⏳ {t('Noch nicht bewertbar', 'Not yet rated')}</button>
                        <button type="button" class="stufe-btn" data-tier="urlaub" aria-pressed="false">🏖️ {t('Urlaub', 'Vacation')}</button>
                        <button type="button" class="stufe-btn" data-tier="offene-decks" aria-pressed="false">🎯 {t('Offene Decks', 'Unplayed decks')}</button>
                    </div>
                    <p id="spieler-suche-status" role="status" aria-live="polite"></p>
                </div>

                {table_html}
            </div>

            <div id="Wiki" class="tab-content">
                <h2 style="font-weight: 800; font-size: 1.8em; text-align: center; margin-top: 10px; margin-bottom: 30px; color: #8b5cf6;">📖 {t('Clan-Wiki: Regeln & System', 'Clan Wiki: Rules & System')}</h2>

                <button class="accordion-btn">📬 {t('Die Montags-Auswertung per E-Mail', 'The Monday Report by Email')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">Willst du diese Auswertung jeden Montag ganz bequem und automatisch in dein Postfach bekommen?</span><span class="i18n-en">Want this report delivered to your inbox every Monday, automatically?</span></p>
                    <ul>
                        <li><b><span class="i18n-de">Anmelden:</span><span class="i18n-en">Subscribe:</span></b> <span class="i18n-de">Schreib einfach eine kurze E-Mail mit deinem In-Game-Namen an:</span><span class="i18n-en">Send a short email with your in-game name to:</span> <b>strike2005-Hamburg_Royal@yahoo.com</b>. <span class="i18n-de">Mit deiner Anmeldung erklärst du dich damit einverstanden, dass wir deine E-Mail-Adresse zum Versand der wöchentlichen Clan-Auswertung speichern und verwenden.</span><span class="i18n-en">By subscribing you agree that we store and use your email address to send the weekly clan report.</span></li>
                        <li>🔒 <b><span class="i18n-de">Datenschutz:</span><span class="i18n-en">Privacy:</span></b> <span class="i18n-de">Deine E-Mail-Adresse wird ausschließlich für den Versand der Auswertung genutzt und nicht an Dritte weitergegeben. Der Versand erfolgt ausschließlich per <b>Blindkopie (BCC)</b>, sodass keine anderen Empfänger sichtbar sind.</span><span class="i18n-en">Your email is used solely for sending the report and never shared with third parties. Delivery is by <b>BCC</b> only, so other recipients stay hidden.</span></li>
                        <li><b><span class="i18n-de">Abmelden:</span><span class="i18n-en">Unsubscribe:</span></b> <span class="i18n-de">Eine kurze Nachricht reicht, und deine E-Mail-Adresse wird aus dem Verteiler entfernt.</span><span class="i18n-en">A short note is enough, and your email is removed from the list.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">⚖️ {t('Regeln bei Inaktivität', 'Rules on Inactivity')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">Wer verhindert ist, meldet sich vorher ab — das ist jederzeit okay. Maßgeblich ist danach der Score: Wer unter <b>{STRIKE_THRESHOLD}</b> liegt, bekommt eine Verwarnung — das sind über das Bewertungsfenster hinweg weniger als etwa die Hälfte der möglichen Decks, nicht erst gar kein Kampf. <b>Ältester, Vize und Anführer</b> werden dann eine Rang-Stufe tiefer gesetzt, <b>Mitglieder</b> stehen direkt auf der Verabschiedungsliste — diese Stufe der zweiten Chance gibt es für sie nicht.</span><span class="i18n-en">If you can't make it, just let us know in advance — that's always fine. After that the score decides: anyone below <b>{STRIKE_THRESHOLD}</b> gets a warning — over the rating window that means fewer than roughly half of the possible decks, not only those who don't fight at all. <b>Elders, co-leaders and the leader</b> are then moved down one rank, <b>members</b> go straight onto the farewell list — they don't have that second-chance step.</span></p>
                    <p style="background: rgba(56,189,248,0.08); border-left: 3px solid #38bdf8; padding: 10px 14px; border-radius: 6px;"><span class="i18n-de"><b>Zwei getrennte Dinge — bitte nicht verwechseln:</b><br>
                    <b>1. Der Kriegstag.</b> Ein komplett ausgelassener Kriegstag ohne Abmeldung wird von der Clanleitung von Hand angesprochen. Das ist eine Entscheidung von Menschen, keine Rechnung.<br>
                    <b>2. Die Wochen-Auswertung.</b> Einmal pro Woche läuft die automatische Bewertung über den Score (siehe unten). Wer dabei unter <b>{strike_threshold_txt}</b> liegt, bekommt einen internen Hinweis; wer darüber liegt, baut einen bestehenden Hinweis wieder ab. Ein einzelner schwacher Kriegstag führt hier nicht automatisch zu einer Maßnahme — entscheidend ist das Wochenbild.<br>
                    Der <b>Welpenschutz 🌱</b> gilt im ersten Krieg nach dem Beitritt: In dieser Zeit gibt es keine Verwarnung. Maßgeblich ist, wie lange du im Clan bist — nicht, wie oft du gespielt hast.</span><span class="i18n-en"><b>Two separate things — please don't mix them up:</b><br>
                    <b>1. The war day.</b> A completely skipped war day without notice is addressed manually by the clan leadership. That is a human decision, not a calculation.<br>
                    <b>2. The weekly evaluation.</b> Once a week the automatic scoring runs (see below). Anyone below <b>{strike_threshold_txt}</b> gets an internal flag; anyone above works off an existing flag. A single weak war day does not automatically trigger action here — what counts is the weekly picture.<br>
                    <b>Pup protection 🌱</b> applies during your first war after joining: no warnings in that period. What matters is how long you have been in the clan — not how often you played.</span></p>
                    <div style="overflow-x:auto;">
                        <table class="wiki-table">
                            <tr><th><span class="i18n-de">Spieler</span><span class="i18n-en">Player</span></th><th><span class="i18n-de">Check</span><span class="i18n-en">Check</span></th><th><span class="i18n-de">Status</span><span class="i18n-en">Status</span></th><th><span class="i18n-de">Dabei</span><span class="i18n-en">Present</span></th><th><span class="i18n-de">Deck-Nutzung</span><span class="i18n-en">Deck Usage</span></th><th><span class="i18n-de">Ø Fame/Deck</span><span class="i18n-en">Avg Fame/Deck</span></th><th><span class="i18n-de">Fame gesamt</span><span class="i18n-en">Total Fame</span></th><th><span class="i18n-de">Trend</span><span class="i18n-en">Trend</span></th><th>🃏 <span class="i18n-de">Spenden</span><span class="i18n-en">Donations</span></th></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler A</span><span class='i18n-en'>Player A</span></td><td><span class='focus-pill' style='background:#f9731622; color:#f97316; border:1px solid #f9731655;'><span class='i18n-de'>⚠️ ausbaufähig</span><span class='i18n-en'>⚠️ room to grow</span></span></td><td><span class='i18n-de'>Ältester</span><span class='i18n-en'>Elder</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>10/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#ef4444;'>95/160</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>179</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>14.320</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🔴🔴🔴🔴</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>303</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler B</span><span class='i18n-en'>Player B</span></td><td><span class='focus-pill' style='background:#f9731622; color:#f97316; border:1px solid #f9731655;'><span class='i18n-de'>⚠️ ausbaufähig</span><span class='i18n-en'>⚠️ room to grow</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#ef4444;'>4/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#ef4444;'>28/64</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#ef4444;'>100</span> ⚠️<br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>3.200</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🔴🔴🔴🔴</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>0</span> 💤</td></tr>
                        </table>
                    </div>
                    <ul>
                        <li><span class="i18n-de"><b>Die zweite Chance (Degradierung):</b> Wer als <i>Anführer</i>, <i>Vize</i> oder <i>Ältester</i> ohne Abmeldung nicht kämpft, wird nicht sofort entfernt, sondern genau <b>eine Rang-Stufe tiefer</b> gesetzt und bekommt so eine Bewährungschance.</span><span class="i18n-en"><b>The second chance (demotion):</b> Anyone with a <i>Leader</i>, <i>Co-leader</i> or <i>Elder</i> role who skips a war day without notice is not immediately removed, but is demoted exactly <b>one rank</b> as a probation chance.</span></li>
                        <li><span class="i18n-de"><b>Kein Spielraum für Mitglieder:</b> Wer als normales <i>Mitglied</i> (wie <b>Spieler B</b> oben) ohne Abmeldung gar nicht kämpft, verlässt den Clan. So bleibt Platz für verlässliche, aktive Spieler.</span><span class="i18n-en"><b>No leeway for Members:</b> Anyone with a regular <i>Member</i> role (like <b>Player B</b> above) who skips a war day without notice leaves the clan. This keeps room for reliable, active players.</span></li>
                        <li><span class="i18n-de"><b>Wieder ins Gleichgewicht kommen:</b> Wer nach einer Degradierung in der Folgewoche aktiv teilnimmt und alle Decks spielt, zeigt damit, dass er wieder dabei ist — und kann sich so seinen Rang zurückverdienen.</span><span class="i18n-en"><b>Getting back on track:</b> Anyone who, after a demotion, actively participates and plays all their decks the following week shows they are back on board — and can earn their rank back.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">🎯 {t('Dabei & Welpenschutz (Zuverlässigkeit)', 'Attendance & Pup Protection (Reliability)')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">Die <b>Dabei</b>-Spalte zeigt auf einen Blick, wie zuverlässig du bist — in wie vielen der verfügbaren Kriege du aktiv dabei warst.</span><span class="i18n-en">The <b>Present</b> column shows at a glance how reliable you are — in how many of the available wars you were actively participating.</span></p>
                    <p><span class="i18n-de">Die Zahl <b>X/Y</b> bedeutet: Du warst in X von Y Kriegen aktiv dabei.</span><span class="i18n-en">The number <b>X/Y</b> means: You were actively present in X out of Y wars.</span></p>
                    <ul>
                        <li><span class="i18n-de"><b>Anwesenheit:</b> In wie vielen Kriegen seit deinem Beitritt warst du aktiv dabei? <br><span style="color:#94a3b8; font-size:0.9em;">Beispiel: 8/10 bedeutet du hast 8 von 10 möglichen Kriegen mitgespielt. Die Kriege vor deinem Beitritt zählen nie gegen dich.</span></span><span class="i18n-en"><b>Attendance:</b> In how many wars since you joined were you actively present? <br><span style="color:#94a3b8; font-size:0.9em;">Example: 8/10 means you participated in 8 out of 10 possible wars. Wars before you joined never count against you.</span></span></li>
                        <li><span class="i18n-de"><b>Farben:</b> 🟢 ≥ 80% Anwesenheit, 🟡 ≥ 50%, 🔴 unter 50%, 🔵 Welpenschutz (nur erster Clankrieg)</span><span class="i18n-en"><b>Colors:</b> 🟢 ≥ 80% attendance, 🟡 ≥ 50%, 🔴 below 50%, 🔵 Pup protection (first clan war only)</span></li>
                    </ul>
                    <p style="color:#94a3b8; font-size:0.9em;">{score_erklaerung}</p>
                    <div style="overflow-x:auto;">
                        <table class="wiki-table">
                            <tr><th><span class="i18n-de">Spieler</span><span class="i18n-en">Player</span></th><th><span class="i18n-de">Check</span><span class="i18n-en">Check</span></th><th><span class="i18n-de">Status</span><span class="i18n-en">Status</span></th><th><span class="i18n-de">Dabei</span><span class="i18n-en">Present</span></th><th><span class="i18n-de">Deck-Nutzung</span><span class="i18n-en">Deck Usage</span></th><th><span class="i18n-de">Ø Fame/Deck</span><span class="i18n-en">Avg Fame/Deck</span></th><th><span class="i18n-de">Fame gesamt</span><span class="i18n-en">Total Fame</span></th><th><span class="i18n-de">Trend</span><span class="i18n-en">Trend</span></th><th>🃏 <span class="i18n-de">Spenden</span><span class="i18n-en">Donations</span></th></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler C </span><span class='i18n-en'>Player C </span><span class='custom-tooltip align-left' style='font-size: 0.9em;'>🔥 4</span></td><td><span class='focus-pill' style='background:#38bdf822; color:#38bdf8; border:1px solid #38bdf855;'><span class='i18n-de'>🛡️ stabil</span><span class='i18n-en'>🛡️ stable</span></span></td><td><span class='i18n-de'>Vize</span><span class='i18n-en'>Co-leader</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>10/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>160/160</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>131</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>10.480</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟢🟢🟢🟢</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>146</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler D </span><span class='i18n-en'>Player D </span><span class='custom-tooltip align-left' style='opacity:0.8;'>🌱</span></td><td><span class='focus-pill' style='background:#38bdf822; color:#38bdf8; border:1px solid #38bdf855;'><span class='i18n-de'>neu dabei</span><span class='i18n-en'>newcomer</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#60a5fa;'>1/10</span><br><span style='font-size:0.75em; color:#60a5fa;'><span class='i18n-de'>neu dabei</span><span class='i18n-en'>newcomer</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>16/16</span><br><span style='font-size:0.75em; color:#60a5fa;'><span class='i18n-de'>neu dabei</span><span class='i18n-en'>newcomer</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>200</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>1.600</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🔴</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>0</span></td></tr>
                        </table>
                    </div>
                    <ul>
                        <li><span class="i18n-de"><b>10/10 + Streak 🔥:</b> Perfekt dabei und alle Decks gespielt. Wer das mehrere Wochen in Folge schafft, bekommt das Flammen-Symbol (wie <b>Spieler C</b> oben mit 4 Wochen am Stück!).</span><span class="i18n-en"><b>10/10 + Streak 🔥:</b> Perfectly present and all decks played. Anyone who manages this for several weeks in a row gets the flame symbol (like <b>Player C</b> above with 4 weeks in a row!).</span></li>
                        <li><span class="i18n-de"><b>8/10 🟢:</b> Zwei Kriege verpasst – trotzdem guter Wert, solange die Ø Fame/Deck stimmt.</span><span class="i18n-en"><b>8/10 🟢:</b> Two wars missed — still a good value as long as the Avg Fame/Deck is decent.</span></li>
                        <li><span class="i18n-de"><b>5/10 🟡:</b> Genau die Hälfte dabei – mittelmäßige Anwesenheit, hier ist Luft nach oben.</span><span class="i18n-en"><b>5/10 🟡:</b> Exactly half present — mediocre attendance, room for improvement here.</span></li>
                        <li><span class="i18n-de"><b>Welpenschutz (🌱):</b> Dein erster Clankrieg (wie <b>Spieler D</b> oben) ist geschützt — keine Strafen, keine Bewertung. Ab dem zweiten Krieg bist du vollwertiges Mitglied und wirst wie alle anderen bewertet.</span><span class="i18n-en"><b>Pup protection (🌱):</b> Your first clan war (like <b>Player D</b> above) is protected — no penalties, no scoring. From the second war onwards you are a full member and rated like everyone else.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">🃏 {t('Deck-Nutzung (Dein größter Hebel)', 'Deck Usage (Your Biggest Lever)')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">Die <b>Deck-Nutzung</b>-Spalte zeigt, wie viele deiner möglichen Kriegs-Decks du tatsächlich gespielt hast — das ist der <b>wichtigste Einzelfaktor</b> im Bewertungs-System</span><span class="i18n-en">The <b>Deck Usage</b> column shows how many of your available war decks you actually played — this is the <b>most important single factor</b> in the scoring system</span> {deck_anteil_satz}</p>
                    <p><span class="i18n-de">Die Zahl <b>X/Y</b> bedeutet: Du hast X von maximal Y Decks gespielt.</span><span class="i18n-en">The number <b>X/Y</b> means: You played X out of a maximum of Y decks.</span> <br><span style="color:#94a3b8; font-size:0.9em;">{deck_nenner_satz}</span></p>
                    <ul>
                        <li><span class="i18n-de"><b>Farben:</b> 🟢 ≥ {DECK_QUOTE_GUT:.0%} gespielt, 🟡 ≥ {DECK_QUOTE_SOLIDE:.0%}, 🔴 unter {DECK_QUOTE_SOLIDE:.0%}</span><span class="i18n-en"><b>Colors:</b> 🟢 ≥ {DECK_QUOTE_GUT:.0%} played, 🟡 ≥ {DECK_QUOTE_SOLIDE:.0%}, 🔴 below {DECK_QUOTE_SOLIDE:.0%}</span></li>
                        <li><span class="i18n-de"><b>Warum so wichtig?</b> Jedes nicht gespielte Deck kostet den Clan direkt Medaillen. Wer zuverlässig alle Decks einsetzt, ist für das Team wertvoller als jemand, der zwar hervorragende Einzelkämpfe liefert, aber oft Decks stehen lässt.</span><span class="i18n-en"><b>Why so important?</b> Every unplayed deck directly costs the clan medals. Anyone who reliably plays all decks is more valuable to the team than someone who delivers outstanding battles but often leaves decks unused.</span></li>
                        <li><span class="i18n-de"><b>Beispiel:</b> 160/160 🟢 = Alle Decks in allen Kriegen gespielt. Perfekt!</span><span class="i18n-en"><b>Example:</b> 160/160 🟢 = All decks played in all wars. Perfect!</span></li>
                        <li><span class="i18n-de"><b>Beispiel:</b> 95/160 🔴 = Trotz voller Anwesenheit wurden viele Decks nicht gespielt — hier liegt der größte Verbesserungshebel.</span><span class="i18n-en"><b>Example:</b> 95/160 🔴 = Despite full attendance many decks were not played — this is where the biggest room for improvement lies.</span></li>
                    </ul>
                    <div style="overflow-x:auto;">
                        <table class="wiki-table">
                            <tr><th><span class="i18n-de">Spieler</span><span class="i18n-en">Player</span></th><th><span class="i18n-de">Check</span><span class="i18n-en">Check</span></th><th><span class="i18n-de">Status</span><span class="i18n-en">Status</span></th><th><span class="i18n-de">Dabei</span><span class="i18n-en">Present</span></th><th><span class="i18n-de">Deck-Nutzung</span><span class="i18n-en">Deck Usage</span></th><th><span class="i18n-de">Ø Fame/Deck</span><span class="i18n-en">Avg Fame/Deck</span></th><th><span class="i18n-de">Fame gesamt</span><span class="i18n-en">Total Fame</span></th><th><span class="i18n-de">Trend</span><span class="i18n-en">Trend</span></th><th>🃏 <span class="i18n-de">Spenden</span><span class="i18n-en">Donations</span></th></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler X</span><span class='i18n-en'>Player X</span></td><td><span class='focus-pill' style='background:#10b98122; color:#10b981; border:1px solid #10b98155;'><span class='i18n-de'>⭐ stark</span><span class='i18n-en'>⭐ strong</span></span></td><td><span class='i18n-de'>Ältester</span><span class='i18n-en'>Elder</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>10/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>160/160</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>185</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>14.800</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟢🟢🟢🟢</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>180</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler Y</span><span class='i18n-en'>Player Y</span></td><td><span class='focus-pill' style='background:#f9731622; color:#f97316; border:1px solid #f9731655;'><span class='i18n-de'>⚠️ ausbaufähig</span><span class='i18n-en'>⚠️ room to grow</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>10/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#ef4444;'>95/160</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>175</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>11.875</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟡🟡🔴🔴</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>60</span></td></tr>
                        </table>
                    </div>
                    <ul>
                        <li><span class="i18n-de"><i>Spieler X</i>: Alle 160 Decks gespielt — das ist der Idealfall. Trotz nicht außergewöhnlichem Ø Fame/Deck ist dieser Spieler ein echter Rückhalt für den Clan.</span><span class="i18n-en"><i>Player X</i>: All 160 decks played — that is the ideal case. Despite a not exceptional Avg Fame/Deck, this player is a real backbone for the clan.</span></li>
                        <li><span class="i18n-de"><i>Spieler Y</i>: Immer dabei, aber 65 Decks liegen gelassen. Trotz guter Kampfqualität (175 Punkte/Deck) kostet das den Score deutlich — weil jedes ungespielte Deck dem Clan fehlt.</span><span class="i18n-en"><i>Player Y</i>: Always present, but 65 decks left unplayed. Despite good battle quality (175 points/deck) this significantly costs the score — because every unplayed deck is missing for the clan.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">🟢🟡🔴 {t('Der Trend (Deine Konstanz)', 'The Trend (Your Consistency)')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">Die Ampel-Punkte zeigen deine Zuverlässigkeit der letzten <b>6 Wochen</b> auf einen Blick. Jeder Punkt steht für einen Krieg — gemessen wird die <b>Deck-Nutzung</b> dieses Krieges, mit denselben Grenzen wie in der Deck-Spalte (🟢 ≥ {DECK_QUOTE_GUT:.0%}, 🟡 ≥ {DECK_QUOTE_SOLIDE:.0%}, 🔴 darunter). <b>Der Punkt ganz rechts ist die aktuellste Auswertung</b>.</span><span class="i18n-en">The traffic light dots show your reliability over the last <b>6 weeks</b> at a glance. Each dot is one war and measures that war's <b>deck usage</b>, with the same boundaries as the deck column (🟢 ≥ {DECK_QUOTE_GUT:.0%}, 🟡 ≥ {DECK_QUOTE_SOLIDE:.0%}, 🔴 below). The <b>rightmost dot is the most recent evaluation</b>.</span></p>
                    <p style="color:#94a3b8; font-size:0.9em;"><span class="i18n-de">6 Wochen sind bewusst gewählt: Der Trend soll den vollen Kontext der Teilnahme über mehrere Wochen zeigen – ob jemand konstant dabei ist oder schwankt.</span><span class="i18n-en">6 weeks is a deliberate choice: the trend is meant to show the full context of participation over several weeks — whether someone is consistently active or inconsistent.</span></p>
                    <div style="overflow-x:auto;">
                        <table class="wiki-table">
                            <tr><th><span class="i18n-de">Spieler</span><span class="i18n-en">Player</span></th><th><span class="i18n-de">Check</span><span class="i18n-en">Check</span></th><th><span class="i18n-de">Status</span><span class="i18n-en">Status</span></th><th><span class="i18n-de">Dabei</span><span class="i18n-en">Present</span></th><th><span class="i18n-de">Deck-Nutzung</span><span class="i18n-en">Deck Usage</span></th><th><span class="i18n-de">Ø Fame/Deck</span><span class="i18n-en">Avg Fame/Deck</span></th><th><span class="i18n-de">Fame gesamt</span><span class="i18n-en">Total Fame</span></th><th><span class="i18n-de">Trend</span><span class="i18n-en">Trend</span></th><th>🃏 <span class="i18n-de">Spenden</span><span class="i18n-en">Donations</span></th></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler E</span><span class='i18n-en'>Player E</span></td><td><span class='focus-pill' style='background:#f9731622; color:#f97316; border:1px solid #f9731655;'><span class='i18n-de'>⚠️ ausbaufähig</span><span class='i18n-en'>⚠️ room to grow</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>8/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>100/128</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>180</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>11.520</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟢🟢🟡🟡🟡🔴</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>150</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler F</span><span class='i18n-en'>Player F</span></td><td><span class='focus-pill' style='background:#38bdf822; color:#38bdf8; border:1px solid #38bdf855;'><span class='i18n-de'>🛡️ stabil</span><span class='i18n-en'>🛡️ stable</span></span></td><td><span class='i18n-de'>Ältester</span><span class='i18n-en'>Elder</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>6/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>80/96</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>160</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>7.680</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🔴🔴🟡🟢🟢🟢</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>200</span></td></tr>
                        </table>
                    </div>
                    <ul>
                        <li><span class="i18n-de"><b>🟢 Grün (Zuverlässig):</b> Hohe Anwesenheit und Decks gut ausgespielt.</span><span class="i18n-en"><b>🟢 Green (Reliable):</b> High attendance and decks well played.</span></li>
                        <li><span class="i18n-de"><b>🟡 Gelb (Mittelfeld):</b> Akzeptable Teilnahme, aber noch Luft nach oben.</span><span class="i18n-en"><b>🟡 Yellow (Mid-range):</b> Acceptable participation, but still room to grow.</span></li>
                        <li><span class="i18n-de"><b>🔴 Rot (Kritisch):</b> Zu wenig Anwesenheit oder zu viele liegen gelassene Decks.</span><span class="i18n-en"><b>🔴 Red (Critical):</b> Too little attendance or too many unplayed decks.</span></li>
                        <li><span class="i18n-de"><i>Beispiel Spieler E:</i> War früher stark, aber die letzten vier Wochen gehen zunehmend nach unten – der Trend zeigt klar, dass die Teilnahme nachlässt.</span><span class="i18n-en"><i>Example Player E:</i> Was strong before, but the last four weeks are increasingly going downwards — the trend clearly shows declining participation.</span></li>
                        <li><span class="i18n-de"><i>Beispiel Spieler F:</i> Hat sich nach einem schwachen Start klar erholt. Drei grüne Wochen in Folge rechts zeigen, dass der Trend stimmt.</span><span class="i18n-en"><i>Example Player F:</i> Has clearly recovered after a weak start. Three consecutive green weeks on the right show that the trend is correct.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">🏷️ {t('Check-Spalte (Orientierung)', 'Check Column (Orientation)')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">Die <b>Check</b>-Spalte ist eine kurze, leicht lesbare Orientierung auf einen Blick. Sie ersetzt keine Zahlen, sondern hilft nur dabei, Spieler schneller einzuordnen.</span><span class="i18n-en">The <b>Check</b> column is a short, easily readable orientation at a glance. It doesn't replace numbers, but only helps to classify players more quickly.</span></p>
                    <div style="overflow-x:auto;">
                        <table class="wiki-table">
                            <tr><th><span class="i18n-de">Spieler</span><span class="i18n-en">Player</span></th><th><span class="i18n-de">Check</span><span class="i18n-en">Check</span></th><th><span class="i18n-de">Status</span><span class="i18n-en">Status</span></th><th><span class="i18n-de">Dabei</span><span class="i18n-en">Present</span></th><th><span class="i18n-de">Deck-Nutzung</span><span class="i18n-en">Deck Usage</span></th><th><span class="i18n-de">Ø Fame/Deck</span><span class="i18n-en">Avg Fame/Deck</span></th><th><span class="i18n-de">Fame gesamt</span><span class="i18n-en">Total Fame</span></th><th><span class="i18n-de">Trend</span><span class="i18n-en">Trend</span></th><th>🃏 <span class="i18n-de">Spenden</span><span class="i18n-en">Donations</span></th></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler P</span><span class='i18n-en'>Player P</span></td><td><span class='focus-pill' style='background:#10b98122; color:#10b981; border:1px solid #10b98155;'><span class='i18n-de'>⭐ stark</span><span class='i18n-en'>⭐ strong</span></span></td><td><span class='i18n-de'>Ältester</span><span class='i18n-en'>Elder</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>10/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>160/160</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>182</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>14.560</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟢🟢🟢🟢</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>220</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler Q</span><span class='i18n-en'>Player Q</span></td><td><span class='focus-pill' style='background:#38bdf822; color:#38bdf8; border:1px solid #38bdf855;'><span class='i18n-de'>🛡️ stabil</span><span class='i18n-en'>🛡️ stable</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>9/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>130/144</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>142</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>10.224</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟢🟢🟡🟢</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>95</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler R</span><span class='i18n-en'>Player R</span></td><td><span class='focus-pill' style='background:#94a3b822; color:#94a3b8; border:1px solid #94a3b855;'><span class='i18n-de'>🙂 solide</span><span class='i18n-en'>🙂 solid</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>7/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>95/112</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>150</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>8.400</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟡🟡🟡🟢</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>70</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler S</span><span class='i18n-en'>Player S</span></td><td><span class='focus-pill' style='background:#ef444422; color:#ef4444; border:1px solid #ef444455;'><span class='i18n-de'>👀 auffällig</span><span class='i18n-en'>👀 watch</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>9/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>138/144</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#ef4444;'>102</span> ⚠️<br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>7.344</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟢🟡🟡🟢</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>40</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler T</span><span class='i18n-en'>Player T</span></td><td><span class='focus-pill' style='background:#f9731622; color:#f97316; border:1px solid #f9731655;'><span class='i18n-de'>⚠️ ausbaufähig</span><span class='i18n-en'>⚠️ room to grow</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#ef4444;'>4/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#ef4444;'>40/64</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>140</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>4.480</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🔴🔴🟡🔴</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>30</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler U </span><span class='i18n-en'>Player U </span><span class='custom-tooltip align-left' style='opacity:0.8;'>🌱</span></td><td><span class='focus-pill' style='background:#38bdf822; color:#38bdf8; border:1px solid #38bdf855;'><span class='i18n-de'>neu dabei</span><span class='i18n-en'>newcomer</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#60a5fa;'>2/10</span><br><span style='font-size:0.75em; color:#60a5fa;'><span class='i18n-de'>neu dabei</span><span class='i18n-en'>newcomer</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>32/32</span><br><span style='font-size:0.75em; color:#60a5fa;'><span class='i18n-de'>neu dabei</span><span class='i18n-en'>newcomer</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>170</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>2.720</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟢🟢</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>35</span></td></tr>
                        </table>
                    </div>
                    <ul>
                        <li><span class="i18n-de"><b>⭐ stark:</b> Sehr verlässlich und gleichzeitig stark bei den Punkten pro Deck.</span><span class="i18n-en"><b>⭐ strong:</b> Very reliable and at the same time strong in points per deck.</span></li>
                        <li><span class="i18n-de"><b>🛡️ stabil:</b> Gute, solide Leistung ohne große Schwächen. Genau solche Spieler tragen einen Clan langfristig.</span><span class="i18n-en"><b>🛡️ stable:</b> Good, solid performance without major weaknesses. Exactly these players carry a clan in the long run.</span></li>
                        <li><span class="i18n-de"><b>🙂 solide:</b> Nicht auffällig schlecht, aber auch noch nicht ganz oben. Hier ist noch Luft nach oben.</span><span class="i18n-en"><b>🙂 solid:</b> Not noticeably bad, but not quite at the top either. There is still room for improvement.</span></li>
                        <li><span class="i18n-de"><b>👀 auffällig:</b> Die Teilnahme kann okay sein, aber die Punkte pro Deck fallen gerade eher schwach aus. Hier lohnt ein genauerer Blick.</span><span class="i18n-en"><b>👀 watch:</b> Participation may be okay, but the points per deck are currently rather weak. A closer look is worthwhile here.</span></li>
                        <li><span class="i18n-de"><b>⚠️ ausbaufähig:</b> Die Teilnahme ist im Moment klar verbesserungswürdig. Diese Spieler liegen beim Score schon im unteren Bereich.</span><span class="i18n-en"><b>⚠️ room to grow:</b> Participation is clearly in need of improvement at the moment. These players are already in the lower range of the score.</span></li>
                        <li><span class="i18n-de"><b>neu dabei:</b> Spieler befindet sich im ersten Clankrieg (Welpenschutz). Ab dem zweiten Krieg gilt die volle Bewertung.</span><span class="i18n-en"><b>newcomer:</b> Player is in their first clan war (pup protection). From the second war onwards the full scoring applies.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">⚔️ {t('Ø Punkte (Der Qualitäts-Check)', 'Avg Points (The Quality Check)')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">Hier schauen wir, wie effektiv du deine Decks einsetzt. Das System teilt deine gesammelten Kriegspunkte durch die Anzahl deiner gespielten Decks – und das als <b>rollierender Schnitt über die letzten 3–4 Kriege</b>.</span><span class="i18n-en">Here we look at how effectively you use your decks. The system divides your total war points by the number of decks you played — as a <b>rolling average over the last 3–4 wars</b>.</span></p>
                    <p style="color:#94a3b8; font-size:0.9em;"><span class="i18n-de">Warum mehrere Kriege? Ein einzelner Krieg kann durch starke oder schwache Gegner verzerrt sein. Der Schnitt über 3–4 Wochen gibt ein faireres, stabileres Bild deiner tatsächlichen Kampfqualität.</span><span class="i18n-en">Why multiple wars? A single war can be skewed by strong or weak opponents. The average over 3–4 weeks gives a fairer, more stable picture of your actual battle quality.</span></p>
                    <div style="overflow-x:auto;">
                        <table class="wiki-table">
                            <tr><th><span class="i18n-de">Spieler</span><span class="i18n-en">Player</span></th><th><span class="i18n-de">Check</span><span class="i18n-en">Check</span></th><th><span class="i18n-de">Status</span><span class="i18n-en">Status</span></th><th><span class="i18n-de">Dabei</span><span class="i18n-en">Present</span></th><th><span class="i18n-de">Deck-Nutzung</span><span class="i18n-en">Deck Usage</span></th><th><span class="i18n-de">Ø Fame/Deck</span><span class="i18n-en">Avg Fame/Deck</span></th><th><span class="i18n-de">Fame gesamt</span><span class="i18n-en">Total Fame</span></th><th><span class="i18n-de">Trend</span><span class="i18n-en">Trend</span></th><th>🃏 <span class="i18n-de">Spenden</span><span class="i18n-en">Donations</span></th></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler J </span><span class='i18n-en'>Player J </span><span class='custom-tooltip align-left' style='font-size: 0.9em;'>❌ 3/3</span></td><td><span class='focus-pill' style='background:#f9731622; color:#f97316; border:1px solid #f9731655;'><span class='i18n-de'>⚠️ ausbaufähig</span><span class='i18n-en'>⚠️ room to grow</span></span></td><td><span class='i18n-de'>Ältester</span><span class='i18n-en'>Elder</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>8/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>125/128</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#ef4444;'>100</span> ⚠️<br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>6.400</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🔴🔴🔴🔴🔴🔴</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>72</span></td></tr>
                        </table>
                    </div>
                    <ul>
                        <li><span class="i18n-de"><b>Orientierungswerte:</b> Ein normaler Spieler mit einem Mix aus Siegen und Niederlagen landet bei etwa <b>162 Punkten pro Deck</b>. Wer fast alle Kämpfe gewinnt kommt auf bis zu <b>225</b>. Wer fast alles verliert landet bei etwa <b>112</b>.</span><span class="i18n-en"><b>Reference values:</b> A normal player with a mix of wins and losses lands at around <b>162 points per deck</b>. Those who win almost all battles reach up to <b>225</b>. Those who lose almost everything land at around <b>112</b>.</span></li>
                        <li><span class="i18n-de"><b>⚠️ Auffälliger Bereich (&lt; {QUALITAET_SPIELER_SOLIDE} Punkte):</b> Wer dauerhaft unter {QUALITAET_SPIELER_SOLIDE} liegt, kämpft deutlich schlechter als ein normaler Spieler. Häufige Ursachen: Bootsangriffe statt normaler Kämpfe, oder konsequent schlechte Decks. Duelle sind besonders lukrativ – ein 2-0 Duellsieg bringt ~250 Punkte pro Spiel.</span><span class="i18n-en"><b>⚠️ Notable range (&lt; {QUALITAET_SPIELER_SOLIDE} points):</b> Anyone consistently below {QUALITAET_SPIELER_SOLIDE} fights significantly worse than a normal player. Common causes: boat attacks instead of regular battles, or consistently poor decks. Duels are particularly lucrative — a 2-0 duel win gives ~250 points per game.</span></li>
                        <li><span class="i18n-de"><b>Ein einzelner schwacher Krieg reicht nicht für eine Warnung:</b> Der Schnitt läuft über die letzten 3–4 Kriege. Ausreißer durch Pech beim Matchmaking werden so herausgefiltert.</span><span class="i18n-en"><b>A single weak war is not enough for a warning:</b> The average runs over the last 3–4 wars. Outliers due to bad matchmaking luck are filtered out this way.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">📊 {t('Clan-Durchschnitt & ⚔️ Clan-Ø Punkte', 'Clan Average & ⚔️ Clan Avg Points')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">In der Übersicht seht ihr zwei Clan-Werte, die absichtlich zwei verschiedene Fragen beantworten: <b>Wie zuverlässig spielen wir unsere Decks aus?</b> und <b>wie stark kämpfen wir pro Deck?</b></span><span class="i18n-en">In the overview you see two clan values that intentionally answer two different questions: <b>How reliably do we play our decks?</b> and <b>how strongly do we fight per deck?</b></span></p>
                    <ul>
                        <li><span class="i18n-de"><b>📈 Clan-Durchschnitt:</b> Zeigt den Durchschnitt des gewichteten Scores aller aktiven Mitglieder ({score_gewichte_kurz}). Beispiel: <b>90%+</b> ist stark, weil fast alle ihre Decks sauber spielen. Ein Wert um <b>60%</b> oder darunter zeigt, dass dem Clan viele Decks fehlen.</span><span class="i18n-en"><b>📈 Clan Average:</b> Shows the average of the weighted score of all active members. Example: <b>90%+</b> is strong because almost everyone plays their decks cleanly. A value around <b>60%</b> or below shows that the clan is missing many decks.</span></li>
                        <li><span class="i18n-de"><b>⚔️ Clan-Ø Punkte:</b> Dieser Wert teilt die <b>gesamten aktuellen Kriegspunkte</b> des Clans durch die <b>gesamt gespielten Decks</b> der aktiven Mitglieder. Er zeigt also, wie stark der Clan pro eingesetztem Deck kämpft. Beispiel: Ein Wert von <b>{BADGE_STARK_FAME}+</b> ist stark (viele Siege), ab <b>{BADGE_STABIL_FAME}</b> gilt er als solide. Werte unter <b>{QUALITAET_SPIELER_SOLIDE}</b> sind auffällig schwach und deuten auf Bootsangriffe oder viele Niederlagen hin.</span><span class="i18n-en"><b>⚔️ Clan Avg Points:</b> This value divides the <b>total current war points</b> of the clan by the <b>total decks played</b> by active members. It shows how strongly the clan fights per deployed deck. Example: A value of <b>{BADGE_STARK_FAME}+</b> is strong (many wins), from <b>{BADGE_STABIL_FAME}</b> it counts as solid. Values below <b>{QUALITAET_SPIELER_SOLIDE}</b> are notably weak and indicate boat attacks or many losses.</span></li>
                        <li><span class="i18n-de"><b>Verteilungsampel (🟢 🟡 🔴):</b> Direkt unter dem Clan-Ø Punkte-Wert seht ihr wie viele aktive Spieler in welchem Bereich liegen: 🟢 stark (≥ {QUALITAET_SPIELER_GUT} Punkte/Deck), 🟡 solide ({QUALITAET_SPIELER_SOLIDE}–{QUALITAET_SPIELER_GUT - 1}), 🔴 auffällig (&lt; {QUALITAET_SPIELER_SOLIDE}). Die Spieler-Ampel ist bewusst milder als der Clan-Wert darüber. So sieht man auf einen Blick, ob ein niedriger Clan-Wert an wenigen Ausreißern oder am gesamten Clan liegt.</span><span class="i18n-en"><b>Distribution traffic light (🟢 🟡 🔴):</b> Directly below the Clan Avg Points value you can see how many active players are in which range: 🟢 strong (≥ {QUALITAET_SPIELER_GUT} points/deck), 🟡 solid ({QUALITAET_SPIELER_SOLIDE}–{QUALITAET_SPIELER_GUT - 1}), 🔴 notable (&lt; {QUALITAET_SPIELER_SOLIDE}). The per-player scale is deliberately milder than the clan value above. This shows at a glance whether a low clan value is due to a few outliers or the entire clan.</span></li>
                        <li><span class="i18n-de"><b>Trend-Pfeil (▲ / ▼):</b> Zeigt die Veränderung des Clan-Ø Punkte-Werts gegenüber der Vorwoche. Erscheint ab dem zweiten Weekly Run nach einem Update.</span><span class="i18n-en"><b>Trend arrow (▲ / ▼):</b> Shows the change of the Clan Avg Points value compared to the previous week. Appears from the second weekly run after an update.</span></li>
                        <li><span class="i18n-de"><b>Unterschied:</b> Ein hoher Clan-Durchschnitt heißt, dass viele Leute ihre Decks spielen. Ein hoher Clan-Ø Punkte heißt, dass diese Decks auch qualitativ gute Punkte holen. Beides zusammen ist ideal.</span><span class="i18n-en"><b>Difference:</b> A high Clan Average means that many people play their decks. A high Clan Avg Points means that these decks also score good quality points. Both together is ideal.</span></li>
                        <li><span class="i18n-de"><b>Die Urlaubs-Regel:</b> Wenn jemand offiziell im Urlaub (🏖️) ist und pausiert, wird er aus beiden Clan-Werten komplett herausgenommen.</span><span class="i18n-en"><b>The vacation rule:</b> When someone is officially on vacation (🏖️) and pausing, they are completely removed from both clan values.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">🃏 {t('Spenden-Verhalten (Teamplay)', 'Donation Behavior (Teamplay)')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">Ein starker Clan hilft sich gegenseitig beim Leveln der Karten. Deshalb schauen wir auch auf das Spendenverhalten im Clan.</span><span class="i18n-en">A strong clan helps each other leveling up cards. That is why we also look at donation behavior in the clan.</span></p>
                    <div style="overflow-x:auto;">
                        <table class="wiki-table">
                            <tr><th><span class="i18n-de">Spieler</span><span class="i18n-en">Player</span></th><th><span class="i18n-de">Check</span><span class="i18n-en">Check</span></th><th><span class="i18n-de">Status</span><span class="i18n-en">Status</span></th><th><span class="i18n-de">Dabei</span><span class="i18n-en">Present</span></th><th><span class="i18n-de">Deck-Nutzung</span><span class="i18n-en">Deck Usage</span></th><th><span class="i18n-de">Ø Fame/Deck</span><span class="i18n-en">Avg Fame/Deck</span></th><th><span class="i18n-de">Fame gesamt</span><span class="i18n-en">Total Fame</span></th><th><span class="i18n-de">Trend</span><span class="i18n-en">Trend</span></th><th>🃏 <span class="i18n-de">Spenden</span><span class="i18n-en">Donations</span></th></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler K</span><span class='i18n-en'>Player K</span></td><td><span class='focus-pill' style='background:#10b98122; color:#10b981; border:1px solid #10b98155;'><span class='i18n-de'>⭐ stark</span><span class='i18n-en'>⭐ strong</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>10/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>160/160</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#10b981;'>200</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>16.000</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟢🟢🟢🟢</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>0</span></td></tr>
                            <tr><td class='name-col'><span class='i18n-de'>Spieler L</span><span class='i18n-en'>Player L</span></td><td><span class='focus-pill' style='background:#94a3b822; color:#94a3b8; border:1px solid #94a3b855;'><span class='i18n-de'>🙂 solide</span><span class='i18n-en'>🙂 solid</span></span></td><td><span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>5/10</span><br><span style='font-size:0.75em; color:#64748b;'><span class="i18n-de">Kriege aktiv</span><span class="i18n-en">Wars active</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>72/80</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span></td><td style='white-space:nowrap;'><span style='font-weight:800; color:#fbbf24;'>150</span><br><span style='font-size:0.75em; color:#64748b;'>{fame_zeitraum}</span></td><td style='white-space:nowrap;'><span style='font-weight:700; color:#c4b5fd;'>6.000</span><br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span></td><td class='trend-cell'>🟡🟡🟡🟡</td><td style='color:#38bdf8; font-weight:bold;'><span class='custom-tooltip dotted'>0</span></td></tr>
                        </table>
                    </div>
                    <ul>
                        <li><span class="i18n-de">In der Spalte steht die reine Zahl: wie viele Karten du gespendet hast. Der Tooltip zeigt zusätzlich, wie viele du erhalten hast.</span><span class="i18n-en">The column shows the plain number: how many cards you donated. The tooltip additionally shows how many you received.</span></li>
                        <li><span class="i18n-de"><b>Keine Bewertung auf dieser Seite:</b> Es gibt hier bewusst keine Markierung wie „Spenden auffällig" neben einzelnen Namen. Wer viel fordert und nichts zurückgibt, wird von der Clanleitung direkt angesprochen – nicht öffentlich auf der Website ausgestellt.</span><span class="i18n-en"><b>No public judgement here:</b> There is deliberately no flag such as "notable donations" next to individual names. Anyone who requests a lot and gives nothing back is addressed directly by the clan leadership – not put on display on the website.</span></li>
                        <li><span class="i18n-de"><b>Warum Spenden zählen:</b> Karten teilen kostet dich nichts und hilft allen beim Aufleveln. Deshalb schauen wir auf den Clan-Schnitt – nicht auf einzelne Personen.</span><span class="i18n-en"><b>Why donations matter:</b> Sharing cards costs you nothing and helps everyone level up. That is why we look at the clan average – not at individuals.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">🔧 {t('Tools', 'Tools')}</button>
                <div class="accordion-content">
                    <ul>
                        <li><b><a href="https://deckai.app/" target="_blank" style="color: #38bdf8;">DeckAI</a></b> — <span class="i18n-de">Analyse- und Deckbau-Tool für Clash Royale. Hilft beim Bewerten von Decks, zeigt Matchups, schlägt Kartenwechsel vor, erstelle einen optimierten Satz Clan-War-Decks mit deinen besten Karten und Vorlieben (Beatdown, Cycle, Control, Bridge Spam, Siege, Bait) und gibt Hinweise zu sinnvollen Upgrades. Nützlich für Spieler, die ihre Decks verbessern und gezielter für Ladder, Duelle und Clan-Krieg bauen wollen.</span><span class="i18n-en">Analysis and deck-building tool for Clash Royale. Helps evaluate decks, shows matchups, suggests card swaps, creates an optimized set of Clan War decks with your best cards and preferences (Beatdown, Cycle, Control, Bridge Spam, Siege, Bait) and gives hints for useful upgrades. Useful for players who want to improve their decks and build more purposefully for Ladder, Duels and Clan War.</span></li>
                        <li><b><a href="https://www.noff.gg/clash-royale/" target="_blank" style="color: #38bdf8;">NOFF</a></b> — <span class="i18n-de">In der Art wie DeckAI, nur in Englisch.</span><span class="i18n-en">Similar to DeckAI, but in English.</span></li>
                    </ul>
                </div>

                <button class="accordion-btn">⚔️ {t('Clash Royale Angriffsarten', 'Clash Royale Attack Types')}</button>
                <div class="accordion-content">
                    <p><span class="i18n-de">Diese Decks repräsentieren die Kerntaktiken der jeweiligen Angriffsarten. Je nach aktueller „Meta" können einzelne Karten variieren, aber das strategische Prinzip bleibt gleich.</span><span class="i18n-en">These decks represent the core tactics of the respective attack types. Depending on the current "meta", individual cards may vary, but the strategic principle remains the same.</span></p>

                    <h4 style="color: #f97316; margin-top: 18px;"><span class="i18n-de">1. Beatdown (Der Dampfwalzen-Angriff)</span><span class="i18n-en">1. Beatdown (The Steamroller Push)</span></h4>
                    <p><span class="i18n-de">Das Ziel ist ein massiver Angriff mit einem Tank an der Spitze, der kaum aufzuhalten ist.</span><span class="i18n-en">The goal is a massive attack with a tank at the front that is nearly unstoppable.</span></p>
                    <ul>
                        <li><span class="i18n-de"><b>Vorgehensweise:</b> Ein Tank mit hohen Trefferpunkten wird hinten platziert, um Elixier für Unterstützungstruppen zu sammeln.</span><span class="i18n-en"><b>Approach:</b> A tank with high hit points is placed at the back to collect elixir for support troops.</span></li>
                        <li><span class="i18n-de"><b>Beispiel-Deck (Golem Night Witch):</b> Golem, Nachthexe, Baby-Drache, Blitzeinschlag, Der Stamm (Log), Tornado, Holzfäller, Megaminion.</span><span class="i18n-en"><b>Example deck (Golem Night Witch):</b> Golem, Night Witch, Baby Dragon, Lightning, The Log, Tornado, Lumberjack, Mega Minion.</span>
                        <br><a href="https://royaleapi.com/decks/stats/golem,night-witch,baby-dragon,lightning,the-log,tornado,lumberjack,mega-minion" target="_blank" style="color: #38bdf8;">🔗 <span class="i18n-de">Auf RoyaleAPI öffnen</span><span class="i18n-en">Open on RoyaleAPI</span></a></li>
                    </ul>

                    <h4 style="color: #f97316; margin-top: 18px;"><span class="i18n-de">2. Cycle / Chip Damage (Die Nadelstiche)</span><span class="i18n-en">2. Cycle / Chip Damage (The Pinpricks)</span></h4>
                    <p><span class="i18n-de">Man versucht, den gegnerischen Turm durch viele schnelle, kostengünstige Angriffe langsam zu zermürben.</span><span class="i18n-en">The goal is to slowly wear down the opponent's tower through many quick, cheap attacks.</span></p>
                    <ul>
                        <li><span class="i18n-de"><b>Vorgehensweise:</b> Schnelle Kartenrotation, um die eigene Win-Condition öfter auszuspielen, als der Gegner kontern kann.</span><span class="i18n-en"><b>Approach:</b> Fast card rotation to play your win condition more often than the opponent can counter.</span></li>
                        <li><span class="i18n-de"><b>Beispiel-Deck (2.6 Hog Cycle):</b> Hog Rider, Eisgeist, Skelette, Eis-Golem, Kanone, Feuerball, Der Stamm (Log), Musketierin.</span><span class="i18n-en"><b>Example deck (2.6 Hog Cycle):</b> Hog Rider, Ice Spirit, Skeletons, Ice Golem, Cannon, Fireball, The Log, Musketeer.</span>
                        <br><a href="https://royaleapi.com/decks/stats/hog-rider,ice-spirit,skeletons,ice-golem,cannon,fireball,the-log,musketeer" target="_blank" style="color: #38bdf8;">🔗 <span class="i18n-de">Auf RoyaleAPI öffnen</span><span class="i18n-en">Open on RoyaleAPI</span></a></li>
                    </ul>

                    <h4 style="color: #f97316; margin-top: 18px;"><span class="i18n-de">3. Control / Counter-Push (Aus der Defensive glänzen)</span><span class="i18n-en">3. Control / Counter-Push (Shine From Defense)</span></h4>
                    <p><span class="i18n-de">Ein reaktiver Stil, bei dem die überlebenden Verteidigungstruppen sofort zum Gegenangriff genutzt werden.</span><span class="i18n-en">A reactive style where surviving defensive troops are immediately used for a counter-attack.</span></p>
                    <ul>
                        <li><span class="i18n-de"><b>Vorgehensweise:</b> Den Gegner effizient abwehren und den daraus resultierenden Elixier-Vorteil bestrafen.</span><span class="i18n-en"><b>Approach:</b> Defend against the opponent efficiently and punish the resulting elixir advantage.</span></li>
                        <li><span class="i18n-de"><b>Beispiel-Deck (P.E.K.K.A. Bridge Spam):</b> P.E.K.K.A., Kampfholzfäller, Königsgeist, Magieschütze, Kampframme, Gift, Zap, Elektromagier.</span><span class="i18n-en"><b>Example deck (P.E.K.K.A. Bridge Spam):</b> P.E.K.K.A., Lumberjack, Royal Ghost, Magic Archer, Battle Ram, Poison, Zap, Electro Wizard.</span>
                        <br><a href="https://royaleapi.com/decks/stats/pekka,lumberjack,royal-ghost,magic-archer,battle-ram,poison,zap,electro-wizard" target="_blank" style="color: #38bdf8;">🔗 <span class="i18n-de">Auf RoyaleAPI öffnen</span><span class="i18n-en">Open on RoyaleAPI</span></a></li>
                    </ul>

                    <h4 style="color: #f97316; margin-top: 18px;"><span class="i18n-de">4. Bridge Spam (Tempo-Druck)</span><span class="i18n-en">4. Bridge Spam (Tempo Pressure)</span></h4>
                    <p><span class="i18n-de">Truppen werden direkt an der Brücke platziert, um den Gegner zu sofortigen und oft hektischen Reaktionen zu zwingen.</span><span class="i18n-en">Troops are placed directly at the bridge to force the opponent into immediate and often hectic reactions.</span></p>
                    <ul>
                        <li><span class="i18n-de"><b>Vorgehensweise:</b> Karten mit hoher Geschwindigkeit nutzen, sobald der Gegner wenig Elixier hat oder eine teure Karte hinten spielt.</span><span class="i18n-en"><b>Approach:</b> Use high-speed cards as soon as the opponent has little elixir or plays an expensive card at the back.</span></li>
                        <li><span class="i18n-de"><b>Beispiel-Deck (Ram Rider Spam):</b> Ram Rider, Dunkler Prinz, Banditin, Infernodrache, Elektro-Geist, Barbarenfass, Riesenschneeball, Blitz.</span><span class="i18n-en"><b>Example deck (Ram Rider Spam):</b> Ram Rider, Dark Prince, Bandit, Inferno Dragon, Electro Spirit, Barbarian Barrel, Giant Snowball, Lightning.</span>
                        <br><a href="https://royaleapi.com/decks/stats/ram-rider,dark-prince,bandit,inferno-dragon,electro-spirit,barbarian-barrel,giant-snowball,lightning" target="_blank" style="color: #38bdf8;">🔗 <span class="i18n-de">Auf RoyaleAPI öffnen</span><span class="i18n-en">Open on RoyaleAPI</span></a></li>
                    </ul>

                    <h4 style="color: #f97316; margin-top: 18px;"><span class="i18n-de">5. Siege (Belagerung)</span><span class="i18n-en">5. Siege</span></h4>
                    <p><span class="i18n-de">Angriffe erfolgen von der eigenen Spielfeldhälfte aus, ohne die Brücke zu überqueren.</span><span class="i18n-en">Attacks are launched from your own side of the field without crossing the bridge.</span></p>
                    <ul>
                        <li><span class="i18n-de"><b>Vorgehensweise:</b> Gebäude wie den X-Bogen an der Brücke platzieren und diese mit allen Mitteln verteidigen.</span><span class="i18n-en"><b>Approach:</b> Place buildings like the X-Bow at the bridge and defend them by any means.</span></li>
                        <li><span class="i18n-de"><b>Beispiel-Deck (X-Bow 3.0):</b> X-Bogen, Tesla, Ritter, Bogenschützen, Eisgeist, Skelette, Feuerball, Der Stamm (Log).</span><span class="i18n-en"><b>Example deck (X-Bow 3.0):</b> X-Bow, Tesla, Knight, Archers, Ice Spirit, Skeletons, Fireball, The Log.</span>
                        <br><a href="https://royaleapi.com/decks/stats/x-bow,tesla,knight,archers,ice-spirit,skeletons,fireball,the-log" target="_blank" style="color: #38bdf8;">🔗 <span class="i18n-de">Auf RoyaleAPI öffnen</span><span class="i18n-en">Open on RoyaleAPI</span></a></li>
                    </ul>

                    <h4 style="color: #f97316; margin-top: 18px;"><span class="i18n-de">6. Bait (Die Köder-Taktik)</span><span class="i18n-en">6. Bait (The Bait Tactic)</span></h4>
                    <p><span class="i18n-de">Den Gegner dazu verleiten, seine Zauber für weniger wichtige Karten zu verschwenden, um dann mit der eigentlichen Gefahr zuzuschlagen.</span><span class="i18n-en">Lure the opponent into wasting their spells on less important cards, then strike with the actual threat.</span></p>
                    <ul>
                        <li><span class="i18n-de"><b>Vorgehensweise:</b> Karten wie die Prinzessin nutzen, um „Log" oder „Arrows" zu erzwingen, und dann das Koboldfass werfen.</span><span class="i18n-en"><b>Approach:</b> Use cards like Princess to force out "Log" or "Arrows", then throw the Goblin Barrel.</span></li>
                        <li><span class="i18n-de"><b>Beispiel-Deck (Classic Log Bait):</b> Koboldfass, Prinzessin, Koboldgang, Infernoturm, Ritter, Eisgeist, Rakete, Der Stamm (Log).</span><span class="i18n-en"><b>Example deck (Classic Log Bait):</b> Goblin Barrel, Princess, Goblin Gang, Inferno Tower, Knight, Ice Spirit, Rocket, The Log.</span>
                        <br><a href="https://royaleapi.com/decks/stats/goblin-barrel,princess,goblin-gang,inferno-tower,knight,ice-spirit,rocket,the-log" target="_blank" style="color: #38bdf8;">🔗 <span class="i18n-de">Auf RoyaleAPI öffnen</span><span class="i18n-en">Open on RoyaleAPI</span></a></li>
                    </ul>
                </div>

            </div>

            <div id="Decks" class="tab-content">
                <h2 style="font-weight: 800; font-size: 1.8em; text-align: center; margin-top: 10px; margin-bottom: 10px; color: #ffffff;">🃏 {t('Clan-Meta: Die besten Kriegs-Decks', 'Clan Meta: The Best War Decks')}</h2>
                <p style="text-align: center; color: #94a3b8; margin-bottom: 30px;">{t('Das System analysiert die Clankriegs-Kämpfe der letzten 30 Tage und sortiert sie für euch in starke Meta-Decks, solide Allrounder und einsteigerfreundliche Optionen.', 'The system analyzes clan war battles from the last 30 days and sorts them into strong meta decks, solid all-rounders and beginner-friendly options.')}</p>
                <div>
                    {deck_html}
                </div>
                {opponent_meta_html}
            </div>

            <div id="Impressum" class="tab-content">
                {impressum_html}
            </div>

            <div id="Datenschutz" class="tab-content">
                {datenschutz_html}
            </div>

            <footer class="site-footer">
                <div class="footer-links">
                    <a class="footer-link" href="#Impressum" onclick="openTabByName('Impressum'); return false;">{t('Impressum', 'Imprint')}</a>
                    <a class="footer-link" href="#Datenschutz" onclick="openTabByName('Datenschutz'); return false;">{t('Datenschutz', 'Privacy')}</a>
                </div>
            </footer>
        </div>

        <script>
            (function initLanguage() {{
                var stored = null;
                try {{ stored = localStorage.getItem('clanLang'); }} catch (e) {{}}
                var supported = ['de', 'en'];
                var initial = supported.indexOf(stored) !== -1
                    ? stored
                    : ((navigator.language || 'de').toLowerCase().indexOf('en') === 0 ? 'en' : 'de');
                setLanguage(initial);
                document.addEventListener('DOMContentLoaded', function () {{
                    var btns = document.querySelectorAll('.lang-toggle button[data-lang]');
                    btns.forEach(function (btn) {{
                        btn.addEventListener('click', function () {{
                            setLanguage(btn.getAttribute('data-lang'));
                        }});
                    }});
                    syncToggleUI(document.documentElement.lang);
                    // setLanguage() lief oben schon, da gab es das DOM aber noch nicht –
                    // die Attribut-Uebersetzung deshalb hier nachholen.
                    uebersetzeAttribute(document.documentElement.lang);
                }});
            }})();

            function setLanguage(lang) {{
                if (lang !== 'de' && lang !== 'en') lang = 'de';
                document.documentElement.lang = lang;
                try {{ localStorage.setItem('clanLang', lang); }} catch (e) {{}}
                syncToggleUI(lang);
                uebersetzeAttribute(lang);
            }}

            // Attribute (title, placeholder, aria-label) lassen sich nicht ueber die
            // i18n-Spans umschalten – Markup in einem Attributwert zerlegt das HTML.
            // Solche Texte stehen deshalb in data-i18n-de / data-i18n-en und werden
            // hier auf das in data-i18n-attr genannte Attribut geschrieben.
            function uebersetzeAttribute(lang) {{
                var elemente = document.querySelectorAll('[data-i18n-attr]');
                elemente.forEach(function (el) {{
                    var attr = el.getAttribute('data-i18n-attr');
                    var wert = el.getAttribute('data-i18n-' + lang);
                    if (attr && wert !== null) el.setAttribute(attr, wert);
                }});
            }}

            function syncToggleUI(lang) {{
                var btns = document.querySelectorAll('.lang-toggle button[data-lang]');
                btns.forEach(function (btn) {{
                    var active = btn.getAttribute('data-lang') === lang;
                    btn.classList.toggle('active', active);
                    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
                }});
            }}

            function toggleChat() {{
                var el = document.getElementById("admin-chat-container");
                if (!el) return;
                var oeffnen = (el.style.display === "none" || el.style.display === "");
                el.style.display = oeffnen ? "block" : "none";

                var knopf = document.querySelector('.header-title button[aria-controls="admin-chat-container"]');
                if (knopf) knopf.setAttribute("aria-expanded", oeffnen ? "true" : "false");
                if (!oeffnen) return;

                // Der Bereich haengt am Ende der Uebersicht, rund 3000px unter dem Knopf.
                // Ohne Tabwechsel und Scrollen sieht es aus, als passiere beim Klick nichts.
                var uebersicht = document.getElementById("Overview");
                if (uebersicht && !uebersicht.classList.contains("active")) {{
                    openTabByName("Overview");
                }}
                setTimeout(function () {{
                    // Bewusst ohne smooth-Animation: Der Bereich liegt rund 3000px tiefer.
                    // Smooth-Scrolling wird je nach Browser/Einstellung verzoegert oder ganz
                    // ignoriert – dann sieht es aus, als reagiere der Knopf nicht. Der harte
                    // Sprung ist sofort sichtbar und funktioniert ueberall.
                    // 90px Abzug: Platz fuer die sticky Tab-Leiste ueber dem Bereich.
                    var ziel = Math.max(0, el.getBoundingClientRect().top + window.scrollY - 90);
                    window.scrollTo(0, ziel);
                    var feld = document.getElementById("admin-pass");
                    if (feld && feld.offsetParent !== null) feld.focus({{ preventScroll: true }});
                }}, 60);
            }}

            function openTab(evt, tabName) {{
                var i, tabcontent, tablinks;
                tabcontent = document.getElementsByClassName("tab-content");
                for (i = 0; i < tabcontent.length; i++) {{
                    tabcontent[i].style.display = "none";
                    tabcontent[i].classList.remove("active");
                }}
                tablinks = document.getElementsByClassName("tab-btn");
                for (i = 0; i < tablinks.length; i++) {{
                    tablinks[i].classList.remove("active");
                }}
                document.getElementById(tabName).style.display = "block";
                setTimeout(() => document.getElementById(tabName).classList.add("active"), 10);
                evt.currentTarget.classList.add("active");
                // Harter Sprung statt smooth – gleiche Begruendung wie bei toggleChat():
                // Smooth-Scrolling wird je nach Browser und Systemeinstellung ignoriert.
                // Dann bleibt die Seite stehen wo sie war, und die Ueberschrift des neuen
                // Tabs liegt hinter der sticky Tab-Leiste.
                window.scrollTo(0, 0);
            }}

            function openTabByName(tabName) {{
                var i, tabcontent, tablinks;
                tabcontent = document.getElementsByClassName("tab-content");
                for (i = 0; i < tabcontent.length; i++) {{
                    tabcontent[i].style.display = "none";
                    tabcontent[i].classList.remove("active");
                }}
                tablinks = document.getElementsByClassName("tab-btn");
                for (i = 0; i < tablinks.length; i++) {{
                    tablinks[i].classList.remove("active");
                    var onclickAttr = tablinks[i].getAttribute("onclick") || "";
                    if (onclickAttr.indexOf("'" + tabName + "'") !== -1) {{
                        tablinks[i].classList.add("active");
                    }}
                }}
                document.getElementById(tabName).style.display = "block";
                setTimeout(() => document.getElementById(tabName).classList.add("active"), 10);
                // Harter Sprung statt smooth – gleiche Begruendung wie bei toggleChat():
                // Smooth-Scrolling wird je nach Browser und Systemeinstellung ignoriert.
                // Dann bleibt die Seite stehen wo sie war, und die Ueberschrift des neuen
                // Tabs liegt hinter der sticky Tab-Leiste.
                window.scrollTo(0, 0);
            }}

            (function enableMobileSwipeNavigation() {{
                var swipeTabs = ["Overview", "Table", "Wiki", "Decks"];
                var startX = null;
                var startY = null;
                var startTarget = null;
                var minSwipeDistance = 70;
                var maxVerticalDrift = 50;

                function isMobileWidth() {{
                    return window.matchMedia("(max-width: 768px)").matches;
                }}

                function shouldIgnoreSwipe(target) {{
                    if (!target || !target.closest) return false;
                    return !!target.closest(".tab-container, .deck-slider, .accordion-btn, .accordion-content, textarea, input, select, a, button, .copy-btn");
                }}

                function getActiveSwipeTab() {{
                    for (var i = 0; i < swipeTabs.length; i++) {{
                        var el = document.getElementById(swipeTabs[i]);
                        if (el && el.classList.contains("active")) {{
                            return swipeTabs[i];
                        }}
                    }}
                    return "Overview";
                }}

                document.addEventListener("touchstart", function(e) {{
                    if (!isMobileWidth() || !e.touches || e.touches.length !== 1) return;
                    startTarget = e.target;
                    if (shouldIgnoreSwipe(startTarget)) {{
                        startX = null;
                        startY = null;
                        return;
                    }}
                    startX = e.touches[0].clientX;
                    startY = e.touches[0].clientY;
                }}, {{ passive: true }});

                document.addEventListener("touchend", function(e) {{
                    if (!isMobileWidth() || startX === null || !e.changedTouches || e.changedTouches.length !== 1) return;
                    var endX = e.changedTouches[0].clientX;
                    var endY = e.changedTouches[0].clientY;
                    var deltaX = endX - startX;
                    var deltaY = endY - startY;

                    startX = null;
                    startY = null;

                    if (Math.abs(deltaX) < minSwipeDistance || Math.abs(deltaY) > maxVerticalDrift) return;
                    if (shouldIgnoreSwipe(startTarget)) return;

                    var currentTab = getActiveSwipeTab();
                    var currentIndex = swipeTabs.indexOf(currentTab);
                    if (currentIndex === -1) return;

                    if (deltaX < 0 && currentIndex < swipeTabs.length - 1) {{
                        openTabByName(swipeTabs[currentIndex + 1]);
                    }} else if (deltaX > 0 && currentIndex > 0) {{
                        openTabByName(swipeTabs[currentIndex - 1]);
                    }}
                }}, {{ passive: true }});
            }})();

            var acc = document.getElementsByClassName("accordion-btn");
            for (var i = 0; i < acc.length; i++) {{
                acc[i].addEventListener("click", function() {{
                    var isActive = this.classList.contains("active");

                    for (var j = 0; j < acc.length; j++) {{
                        acc[j].classList.remove("active");
                        acc[j].nextElementSibling.style.maxHeight = null;
                    }}

                    if (!isActive) {{
                        this.classList.add("active");
                        setTimeout(() => {{
                            this.scrollIntoView({{behavior: "smooth", block: "start"}});
                        }}, 300);
                        this.nextElementSibling.style.maxHeight = this.nextElementSibling.scrollHeight + "px";
                    }}
                }});
            }}

            // ── Spieler-Suche in der Detail-Auswertung ──────────────────────────────
            // Blendet alle Zeilen aus, die nicht zum eingegebenen Namen passen, damit
            // jedes Mitglied seine eigenen Werte findet, ohne 50 Zeilen abzusuchen.
            (function setupSpielerSuche() {{
                var SPEICHER = "clanSuchName";

                // Zwei Schreibweisen pro Name, damit beide Tippgewohnheiten funktionieren:
                //   "deutsch"  -> Müller wird zu "mueller" (wer "mueller" tippt)
                //   "schlicht" -> Müller wird zu "muller"  (wer "muller" tippt)
                // Nur eine der beiden zu pruefen wuerde jeweils die andere Haelfte
                // der Leute ins Leere laufen lassen. Akzente (é, ñ) fallen ebenfalls weg.
                function formen(text) {{
                    var s = String(text || "").toLowerCase().trim();
                    var deutsch = s.replace(/ä/g, "ae").replace(/ö/g, "oe")
                                   .replace(/ü/g, "ue").replace(/ß/g, "ss");
                    var schlicht = s.replace(/ß/g, "ss");
                    if (String.prototype.normalize) {{
                        deutsch = deutsch.normalize("NFD").replace(/[\\u0300-\\u036f]/g, "");
                        schlicht = schlicht.normalize("NFD").replace(/[\\u0300-\\u036f]/g, "");
                    }}
                    return [deutsch, schlicht];
                }}

                function passtZu(name, suche) {{
                    var n = formen(name), s = formen(suche);
                    return n[0].indexOf(s[0]) !== -1 || n[1].indexOf(s[1]) !== -1;
                }}

                var aktuelleStufe = "alle";

                function filtern(suchtext) {{
                    var suche = String(suchtext || "").trim();
                    // Mehrere Namen durch Komma trennen: "Bensie, DST" zeigt beide
                    // nebeneinander – so lassen sich Werte direkt vergleichen.
                    var begriffe = suche.split(",")
                        .map(function (b) {{ return b.trim(); }})
                        .filter(function (b) {{ return b.length > 0; }});

                    var zeilen = document.querySelectorAll("#Table .player-row");
                    var treffer = 0;

                    zeilen.forEach(function (zeile) {{
                        var name = zeile.getAttribute("data-name");
                        var nameOk = begriffe.length === 0 || begriffe.some(function (b) {{
                            return passtZu(name, b);
                        }});
                        var block = zeile.closest(".tier-section");
                        // "offene-decks" ist keine Leistungsstufe, sondern eine Eigenschaft
                        // einzelner Zeilen – deshalb am data-offen der Zeile pruefen und
                        // nicht am data-tier des Blocks.
                        var stufeOk = aktuelleStufe === "alle" ||
                                      (aktuelleStufe === "offene-decks"
                                          ? zeile.getAttribute("data-offen") === "1"
                                          : (block && block.getAttribute("data-tier") === aktuelleStufe));
                        var passt = nameOk && stufeOk;

                        zeile.classList.toggle("suche-versteckt", !passt);
                        if (passt) treffer++;

                        // Der aufgeklappte Kriegsverlauf haengt als eigene Zeile darunter.
                        var verlauf = zeile.nextElementSibling;
                        if (verlauf && verlauf.classList.contains("war-history-row")) {{
                            verlauf.classList.toggle("suche-versteckt", !passt);
                        }}
                    }});

                    // Tier-Bloecke ohne sichtbare Zeile ganz ausblenden, sonst bleiben
                    // leere Ueberschriften wie "Sehr stark" ohne Inhalt stehen.
                    document.querySelectorAll("#Table .tier-section").forEach(function (block) {{
                        var sichtbar = block.querySelectorAll(".player-row:not(.suche-versteckt)").length;
                        block.classList.toggle("suche-versteckt", sichtbar === 0);
                    }});

                    // Genau ein Treffer -> Kriegsverlauf gleich mit aufklappen, damit man
                    // seine letzten Kriege ohne weiteren Klick sieht. Bei mehreren
                    // Treffern bleibt alles zu, sonst wird die Vergleichsansicht unuebersichtlich.
                    var sichtbareZeilen = document.querySelectorAll("#Table .player-row:not(.suche-versteckt)");
                    if (sichtbareZeilen.length === 1 && begriffe.length > 0) {{
                        var einzige = sichtbareZeilen[0];
                        if (!einzige.classList.contains("expanded") && typeof oeffneKriegsverlauf === "function") {{
                            oeffneKriegsverlauf(einzige);
                        }}
                    }}

                    var status = document.getElementById("spieler-suche-status");
                    if (status) {{
                        var en = document.documentElement.lang === "en";
                        var gefiltert = begriffe.length > 0 || aktuelleStufe !== "alle";
                        if (!gefiltert) {{
                            status.textContent = "";
                            status.classList.remove("kein-treffer");
                        }} else if (treffer === 0) {{
                            // Unterscheiden: Stufe ist schlicht unbesetzt (voellig normal)
                            // vs. der Name wurde nicht gefunden (Tippfehler o. ae.).
                            var stufeLeer = aktuelleStufe !== "alle" &&
                                !document.querySelector('#Table .tier-section[data-tier="' + aktuelleStufe + '"]');
                            var stufenName = "";
                            var aktiverKnopf = document.querySelector('.stufe-btn[data-tier="' + aktuelleStufe + '"]');
                            if (aktiverKnopf) {{
                                var etikett = aktiverKnopf.cloneNode(true);
                                var z = etikett.querySelector(".anzahl");
                                if (z) z.remove();
                                // Nur den sichtbaren Sprachteil nehmen, nicht beide.
                                etikett.querySelectorAll(en ? ".i18n-de" : ".i18n-en").forEach(function (s) {{ s.remove(); }});
                                stufenName = etikett.textContent.trim();
                            }}
                            if (stufeLeer && begriffe.length === 0) {{
                                status.textContent = en
                                    ? "No one is in \\"" + stufenName + "\\" at the moment – that is not an error."
                                    : "In der Stufe \\"" + stufenName + "\\" ist aktuell niemand – das ist kein Fehler.";
                            }} else {{
                                // Stufe und Name koennen nicht gleichzeitig aktiv sein,
                                // also liegt es hier immer an der Schreibweise.
                                status.textContent = en
                                    ? "No player found. Check the spelling – the name must match the in-game name."
                                    : "Kein Spieler gefunden. Bitte Schreibweise prüfen – der Name muss dem Ingame-Namen entsprechen.";
                            }}
                            status.classList.add("kein-treffer");
                        }} else {{
                            var txt = en
                                ? treffer + " of " + zeilen.length + " players shown"
                                : treffer + " von " + zeilen.length + " Spielern angezeigt";
                            if (treffer > 1 && begriffe.length > 1) {{
                                txt += en ? " – comparison" : " – Vergleich";
                            }}
                            status.textContent = txt;
                            status.classList.remove("kein-treffer");
                        }}
                    }}
                    return treffer;
                }}

                // Von aussen aufrufbar, damit der Stufen-Filter dieselbe Logik nutzt.
                window.clanFilterAktualisieren = function () {{
                    var feld = document.getElementById("spieler-suche-feld");
                    return filtern(feld ? feld.value : "");
                }};

                document.addEventListener("DOMContentLoaded", function () {{
                    var feld = document.getElementById("spieler-suche-feld");
                    var reset = document.getElementById("spieler-suche-reset");
                    if (!feld) return;

                    feld.addEventListener("input", function () {{
                        if (feld.value.trim()) stufeZuruecksetzen();
                        filtern(feld.value);
                        try {{
                            if (feld.value.trim()) localStorage.setItem(SPEICHER, feld.value.trim());
                            else localStorage.removeItem(SPEICHER);
                        }} catch (e) {{}}
                    }});

                    // ── Stufen-Filter (Sehr stark / Solide Basis / Mehr drin / …) ──
                    var stufenKnoepfe = document.querySelectorAll(".stufe-btn");

                    // Namenssuche und Stufen-Filter schliessen sich gegenseitig aus.
                    // Beides gleichzeitig ergibt schnell "0 Treffer" ohne erkennbaren Grund
                    // (z. B. Stufe "Sehr stark" + ein Name aus "Mehr drin").
                    function stufeSetzen(slug) {{
                        aktuelleStufe = slug;
                        if (feld.value !== "") {{
                            feld.value = "";
                            try {{ localStorage.removeItem(SPEICHER); }} catch (e) {{}}
                        }}
                        stufenKnoepfe.forEach(function (b) {{
                            var an = b.getAttribute("data-tier") === slug;
                            b.classList.toggle("aktiv", an);
                            b.setAttribute("aria-pressed", an ? "true" : "false");
                        }});
                        filtern("");
                    }}

                    // Gegenrichtung: Sobald jemand tippt, faellt der Stufen-Filter auf "Alle"
                    // zurueck – sonst versteckt er den gesuchten Spieler stillschweigend.
                    function stufeZuruecksetzen() {{
                        if (aktuelleStufe === "alle") return;
                        aktuelleStufe = "alle";
                        stufenKnoepfe.forEach(function (b) {{
                            var an = b.getAttribute("data-tier") === "alle";
                            b.classList.toggle("aktiv", an);
                            b.setAttribute("aria-pressed", an ? "true" : "false");
                        }});
                    }}

                    // Anzahl je Stufe an den Knopf schreiben. Alle Stufen bleiben sichtbar,
                    // auch unbesetzte – sonst wirkt es, als sei die Stufe abgeschafft worden.
                    stufenKnoepfe.forEach(function (b) {{
                        var slug = b.getAttribute("data-tier");
                        var anzahl;
                        if (slug === "alle") {{
                            anzahl = document.querySelectorAll("#Table .player-row").length;
                        }} else if (slug === "offene-decks") {{
                            anzahl = document.querySelectorAll('#Table .player-row[data-offen="1"]').length;
                        }} else {{
                            var block = document.querySelector('#Table .tier-section[data-tier="' + slug + '"]');
                            anzahl = block ? parseInt(block.getAttribute("data-anzahl"), 10) || 0 : 0;
                        }}
                        b.setAttribute("data-anzahl", anzahl);
                        b.classList.toggle("leer", anzahl === 0);
                        var zaehler = document.createElement("span");
                        zaehler.className = "anzahl";
                        zaehler.textContent = "(" + anzahl + ")";
                        b.appendChild(document.createTextNode(" "));
                        b.appendChild(zaehler);
                        b.addEventListener("click", function () {{ stufeSetzen(slug); }});
                    }});

                    if (reset) reset.addEventListener("click", function () {{
                        feld.value = "";
                        try {{ localStorage.removeItem(SPEICHER); }} catch (e) {{}}
                        stufeSetzen("alle");   // setzt auch den Namensfilter zurueck
                        feld.focus();
                    }});

                    // Beim naechsten Besuch nicht erneut tippen muessen.
                    var gemerkt = null;
                    try {{ gemerkt = localStorage.getItem(SPEICHER); }} catch (e) {{}}
                    if (gemerkt) {{
                        feld.value = gemerkt;
                        // Passt der gemerkte Name nicht mehr (umbenannt, Clan verlassen),
                        // lieber alles zeigen als eine leere Tabelle.
                        if (filtern(gemerkt) === 0) {{
                            feld.value = "";
                            filtern("");
                            try {{ localStorage.removeItem(SPEICHER); }} catch (e) {{}}
                        }}
                    }}

                    // Sprachwechsel: Statuszeile in der neuen Sprache neu schreiben.
                    document.querySelectorAll('.lang-toggle button[data-lang]').forEach(function (b) {{
                        b.addEventListener("click", function () {{ filtern(feld.value); }});
                    }});
                }});
            }})();

            // Direktlinks auf einen Bereich, z. B. clan-hamburg.de/#Wiki oder #Datenschutz.
            // Ohne das landet jeder geteilte Link immer auf der Uebersicht.
            (function enableHashNavigation() {{
                var valid = ["Overview", "Table", "Wiki", "Decks", "Impressum", "Datenschutz"];
                function openFromHash() {{
                    var name = (location.hash || "").replace("#", "");
                    if (valid.indexOf(name) !== -1) openTabByName(name);
                }}
                window.addEventListener("hashchange", openFromHash);
                if (document.readyState === "loading") {{
                    document.addEventListener("DOMContentLoaded", openFromHash);
                }} else {{
                    openFromHash();
                }}
            }})();

            // ── Verschluesselter Bereich der Clanleitung ────────────────────────────
            // Der Inhalt steht nirgends im Klartext in dieser Datei. ADMIN_BLOB enthaelt
            // AES-GCM-Chiffretext; der Schluessel entsteht erst im Browser aus dem
            // eingegebenen Passwort (PBKDF2-HMAC-SHA256). Ohne Passwort ist der Block
            // wertlos – auch fuer jemanden, der den Quelltext liest.
            var ADMIN_BLOB = {admin_blob_json};

            (function setupAdminUnlock() {{
                // Ohne ADMIN_PASSPHRASE beim Erzeugen gibt es keinen Block. Dann muss auch
                // der 📊-Knopf weg – sonst oeffnet er ein Passwortfeld, das nichts entsperren
                // kann, und das sieht nach einem kaputten Knopf aus.
                if (!ADMIN_BLOB) {{
                    document.addEventListener("DOMContentLoaded", function () {{
                        var knopf = document.querySelector('.header-title button[aria-controls="admin-chat-container"]');
                        if (knopf) knopf.style.display = "none";
                        var kasten = document.getElementById("admin-chat-container");
                        if (kasten) kasten.remove();
                    }});
                    return;
                }}
                var STORE_KEY = "clanAdminPass";

                function b64ToBytes(b64) {{
                    var bin = atob(b64);
                    var out = new Uint8Array(bin.length);
                    for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
                    return out;
                }}

                async function entschluesseln(passwort) {{
                    var enc = new TextEncoder();
                    var basis = await crypto.subtle.importKey(
                        "raw", enc.encode(passwort), "PBKDF2", false, ["deriveKey"]);
                    var schluessel = await crypto.subtle.deriveKey(
                        {{ name: "PBKDF2", salt: b64ToBytes(ADMIN_BLOB.salt),
                           iterations: ADMIN_BLOB.iter, hash: "SHA-256" }},
                        basis, {{ name: "AES-GCM", length: 256 }}, false, ["decrypt"]);
                    var klar = await crypto.subtle.decrypt(
                        {{ name: "AES-GCM", iv: b64ToBytes(ADMIN_BLOB.iv) }},
                        schluessel, b64ToBytes(ADMIN_BLOB.data));
                    return new TextDecoder().decode(klar);
                }}

                function anzeigen(html) {{
                    var ziel = document.getElementById("admin-content");
                    var schloss = document.getElementById("admin-lock");
                    if (!ziel) return;
                    ziel.innerHTML = html;
                    if (schloss) schloss.style.display = "none";
                    // Der Block kommt erst nach DOMContentLoaded ins DOM – die
                    // Attribut-Uebersetzung muss fuer den neuen Inhalt nachgezogen werden.
                    uebersetzeAttribute(document.documentElement.lang);
                }}

                async function versuchen(passwort, merken, beiFehler) {{
                    try {{
                        var html = await entschluesseln(passwort);
                        anzeigen(html);
                        try {{
                            (merken ? localStorage : sessionStorage).setItem(STORE_KEY, passwort);
                        }} catch (e) {{}}
                        return true;
                    }} catch (e) {{
                        // AES-GCM schlaegt bei falschem Passwort fehl (Auth-Tag passt nicht).
                        try {{ sessionStorage.removeItem(STORE_KEY); localStorage.removeItem(STORE_KEY); }} catch (e2) {{}}
                        if (beiFehler) beiFehler();
                        return false;
                    }}
                }}

                document.addEventListener("DOMContentLoaded", function () {{
                    var form = document.getElementById("admin-unlock-form");
                    var feld = document.getElementById("admin-pass");
                    var fehler = document.getElementById("admin-error");
                    var merkenBox = document.getElementById("admin-remember");
                    if (!form || !feld) return;

                    form.addEventListener("submit", function (e) {{
                        e.preventDefault();
                        if (fehler) fehler.style.display = "none";
                        versuchen(feld.value, merkenBox && merkenBox.checked, function () {{
                            if (fehler) {{
                                fehler.textContent = document.documentElement.lang === "en"
                                    ? "Wrong password."
                                    : "Passwort falsch.";
                                fehler.style.display = "block";
                            }}
                            feld.value = "";
                            feld.focus();
                        }});
                    }});

                    // Bereits gemerktes Passwort? Dann still im Hintergrund entsperren.
                    var gemerkt = null;
                    try {{
                        gemerkt = sessionStorage.getItem(STORE_KEY) || localStorage.getItem(STORE_KEY);
                    }} catch (e) {{}}
                    if (gemerkt) versuchen(gemerkt, false, null);
                }});
            }})();
        </script>
<style>
.player-row {{ cursor: pointer; }}
.player-row:hover td {{ background: rgba(167,139,250,0.06) !important; }}
.player-row.expanded td {{ background: rgba(124,58,237,0.08) !important; }}
.war-history-row {{ display: none; }}
.war-history-row.open {{ display: table-row; }}
.war-history-inner {{
  padding: 12px 16px 14px;
  background: rgba(15,12,35,0.75);
  border-left: 3px solid #7c3aed;
}}
.war-history-inner h4 {{ margin: 0 0 10px; color: #a78bfa; font-size: 0.88em; font-weight: 700; }}
.war-hist-table {{ width: 100%; border-collapse: collapse; font-size: 0.82em; max-width: 580px; }}
.war-hist-table th {{ text-align: center; color: #64748b; font-weight: 600; padding: 4px 10px; border-bottom: 1px solid rgba(255,255,255,0.08); font-size: 0.82em; text-transform: uppercase; }}
.war-hist-table td {{ text-align: center; padding: 5px 10px; border-bottom: 1px solid rgba(255,255,255,0.04); color: #e2e8f0; }}
.fame-bar-wrap {{ display: inline-block; width: 44px; height: 4px; background: rgba(255,255,255,0.1); border-radius: 2px; vertical-align: middle; margin-left: 5px; }}
.fame-bar {{ height: 100%; border-radius: 2px; background: #7c3aed; }}
.war-expand-icon {{ float: right; opacity: 0.35; font-size: 0.65em; margin-top: 4px; transition: transform 0.2s, opacity 0.2s; pointer-events: none; }}
.player-row.expanded .war-expand-icon {{ transform: rotate(180deg); opacity: 0.85; }}
.war-loading {{ color: #64748b; font-size: 0.85em; margin: 4px 0 0; }}
.datum-kurz {{ display: none; }}

/* Kriegsverlauf im Hochformat. Gemessen auf 375px waren es vorher 2233px fuer
   zehn Kriege - knapp drei Bildschirmhoehen fuer einen Spieler, weil jede Zeile
   als fuenfzeilige Karte gerendert wurde. Die Ursache steckt in der
   Karten-Ansicht weiter oben und ist dort behoben; hier geht es nur noch darum,
   die wiederhergestellte Tabelle auf die verfuegbare Breite zu bringen. */
@media (max-width: 640px) {{
  .war-history-inner {{ padding: 10px 8px 12px; }}
  .war-hist-table {{ max-width: none; font-size: 0.8em; }}
  .war-hist-table th {{ padding: 4px 3px; font-size: 0.78em; }}
  .war-hist-table td {{ padding: 6px 3px; }}
  /* Boot bleibt dem Desktop vorbehalten: von 451 Eintraegen sind 11 ungleich
     null, die Spalte zeigt am Handy fast nur Nullen und kostet Breite. */
  .war-hist-table .spalte-boot {{ display: none; }}
  .datum-lang {{ display: none; }}
  .datum-kurz {{ display: inline; }}
  .fame-bar-wrap {{ width: 28px; margin-left: 3px; }}
}}
</style>
<script>
var WARLOG_DATA = {warlog_json};
(function(){{
  function fameColor(f) {{ return f>=3600?'#10b981':f>=2800?'#fbbf24':f>=1600?'#f97316':'#ef4444'; }}
  function deckColor(d) {{ return d>=14?'#10b981':d>=8?'#fbbf24':'#ef4444'; }}
  function fmtDate(s) {{ if(!s||s.length<8) return '-'; return s.slice(6,8)+'.'+s.slice(4,6)+'.'+s.slice(0,4); }}
  // Zwei Schreibweisen, die Auswahl trifft CSS. Am Handy kostet die Jahreszahl
  // Breite und sagt nichts: die zehn Kriege liegen alle in denselben Monaten.
  function datumZellen(s) {{
    if(!s||s.length<8) return '-';
    var tagMonat=s.slice(6,8)+'.'+s.slice(4,6)+'.';
    return '<span class="datum-lang">'+tagMonat+s.slice(0,4)+'</span>'
         + '<span class="datum-kurz">'+tagMonat+'</span>';
  }}
  function buildTable(wars) {{
    if(!wars||!wars.length) return '<p class="war-loading"><span class="i18n-de">Keine Kriegsdaten vorhanden.</span><span class="i18n-en">No war data available.</span></p>';
    var maxF=Math.max.apply(null,wars.map(function(w){{return w.fame||0;}}));
    var rows=wars.slice(0,12).map(function(w){{
      var f=w.fame||0,d=w.decks_used||0,pct=maxF>0?Math.round(f/maxF*100):0;
      return '<tr>'
        +'<td>'+datumZellen(w.created_date)+'</td>'
        +'<td style="color:'+fameColor(f)+';font-weight:700;">'+f+' <span class="fame-bar-wrap"><span class="fame-bar" style="width:'+pct+'%"></span></span></td>'
        +'<td style="color:'+deckColor(d)+';">'+d+'/16</td>'
        +'<td class="spalte-boot">'+(w.boat_attacks||0)+'</td>'
        +'<td>'+(w.our_rank?'#'+w.our_rank:'-')+'</td>'
        +'</tr>';
    }}).join('');
    return '<table class="war-hist-table"><thead><tr>'
      +'<th><span class="i18n-de">Datum</span><span class="i18n-en">Date</span></th>'
      +'<th>Fame</th><th>Decks</th>'
      +'<th class="spalte-boot"><span class="i18n-de">Boot</span><span class="i18n-en">Boat</span></th>'
      +'<th><span class="i18n-de">Platz</span><span class="i18n-en">Rank</span></th>'
      +'</tr></thead><tbody>'+rows+'</tbody></table>';
  }}
  var WAR_TITLE='<span class="i18n-de">Kriegsverlauf</span><span class="i18n-en">War History</span>';
  function toggleRow(playerRow) {{
    var tag=playerRow.getAttribute('data-tag');
    if(!tag) return;
    var next=playerRow.nextElementSibling;
    if(!next||!next.classList.contains('war-history-row')) {{
      var tr=document.createElement('tr');
      tr.className='war-history-row';
      var td=document.createElement('td');
      td.colSpan=playerRow.cells.length;
      var inner=document.createElement('div');
      inner.className='war-history-inner';
      var wars=WARLOG_DATA[tag]||[];
      inner.innerHTML='<h4>'+WAR_TITLE+'</h4>'+buildTable(wars);
      td.appendChild(inner);tr.appendChild(td);
      playerRow.parentNode.insertBefore(tr,playerRow.nextSibling);
      next=tr;
    }}
    var open=next.classList.toggle('open');
    playerRow.classList.toggle('expanded',open);
    playerRow.setAttribute('aria-expanded', open ? 'true' : 'false');
  }}
  document.addEventListener('click',function(e){{
    var row=e.target.closest('.player-row');
    if(row) toggleRow(row);
  }});
  // Der Kriegsverlauf muss auch ohne Maus erreichbar sein: die Zeilen sind per
  // tabindex fokussierbar, Enter und Leertaste klappen sie auf und zu.
  document.addEventListener('keydown',function(e){{
    if(e.key!=='Enter'&&e.key!==' '&&e.key!=='Spacebar') return;
    var row=e.target.closest&&e.target.closest('.player-row');
    if(!row) return;
    e.preventDefault();
    toggleRow(row);
  }});
  document.querySelectorAll('.player-row').forEach(function(row){{
    var first=row.cells[0];
    if(first){{var icon=document.createElement('span');icon.className='war-expand-icon';icon.textContent='▼';first.appendChild(icon);}}
  }});

  // Fuer die Spieler-Suche: bei genau einem Treffer wird der Verlauf automatisch
  // geoeffnet. Bewusst nur oeffnen, nie schliessen – sonst wuerde die Suche einen
  // Verlauf zuklappen, den der Nutzer selbst aufgemacht hat.
  window.oeffneKriegsverlauf = function(row) {{
    if (row && !row.classList.contains('expanded')) toggleRow(row);
  }};

  // Chat-Texte in die Zwischenablage kopieren.
  document.addEventListener('click',function(e){{
    var btn=e.target.closest&&e.target.closest('.chat-copy-btn');
    if(!btn) return;
    var box=document.getElementById(btn.getAttribute('data-target'));
    if(!box) return;
    // innerHTML sichern, nicht textContent: die Beschriftung besteht aus den
    // i18n-de/i18n-en-Spans und wuerde sonst nach dem ersten Klick zerstoert.
    if(btn.dataset.label===undefined) btn.dataset.label=btn.innerHTML;
    function done(okText){{
      btn.textContent=okText;
      setTimeout(function(){{btn.innerHTML=btn.dataset.label;}},1500);
    }}
    if(navigator.clipboard&&navigator.clipboard.writeText){{
      navigator.clipboard.writeText(box.value).then(function(){{done('✅');}},function(){{
        box.select();done(document.execCommand('copy')?'✅':'❌');
      }});
    }} else {{
      box.select();done(document.execCommand('copy')?'✅':'❌');
    }}
  }});
}})();

// ── Hinweis auf eine neuere Fassung ────────────────────────────────────────
// Frueher stand oben im Kopf dauerhaft "zum Anzeigen der neuesten Daten bitte
// die Seite manuell neu laden (F5)". Das war eine stehende Arbeitsanweisung an
// alle Besucher, auch wenn die Seite die aktuellste war - und half genau dann
// nicht weiter, wenn man sie gebraucht haette, weil niemand weiss, WANN es
// etwas Neues gibt. Jetzt fragt die Seite das selbst nach.
//
// Verglichen wird gegen document.lastModified, also den Stand der gerade
// geladenen Datei, nicht gegen eine eingebaute Uhrzeit: Zwischen Skriptlauf,
// Commit und GitHub-Pages-Deploy liegen Minuten, ein Vergleich mit der
// Bauzeit haette direkt nach dem Laden falschen Alarm ausgeloest.
//
// Der Abruf geht an die eigene Seite (Regel 10: keine Anfragen an Dritte).
(function(){{
  var STAND = new Date(document.lastModified).getTime();
  if (!isFinite(STAND)) return;   // ohne belastbaren Stand lieber gar nichts
  var gemeldet = false;

  function zeigeHinweis() {{
    if (gemeldet) return;
    gemeldet = true;
    var box = document.createElement('div');
    box.className = 'neue-version';
    box.setAttribute('role', 'status');
    box.innerHTML = '<span>{t('🔄 Es gibt neuere Daten.', '🔄 Newer data is available.')}</span>'
      + '<button type="button">{t('Jetzt laden', 'Load now')}</button>';
    box.querySelector('button').addEventListener('click', function(){{
      location.reload();
    }});
    document.body.appendChild(box);
    // Erst im naechsten Frame sichtbar schalten, sonst faehrt der Balken nicht ein.
    requestAnimationFrame(function(){{ box.classList.add('sichtbar'); }});
  }}

  function pruefe() {{
    if (gemeldet || document.hidden) return;
    fetch(location.pathname, {{ method: 'HEAD', cache: 'no-store' }})
      .then(function(r){{
        var lm = r.headers.get('Last-Modified');
        if (!lm) return;
        var neu = new Date(lm).getTime();
        if (isFinite(neu) && neu > STAND) zeigeHinweis();
      }})
      .catch(function(){{ /* offline oder Abruf blockiert: still bleiben */ }});
  }}

  // Alle fuenf Minuten, und sobald der Reiter wieder nach vorn kommt - dann
  // ist der Bedarf am groessten und ein Aufruf am billigsten.
  setInterval(pruefe, 5 * 60 * 1000);
  document.addEventListener('visibilitychange', function(){{
    if (!document.hidden) pruefe();
  }});
}})();
</script>
    </body>
    </html>
    """


def generate_html_report(
    df_active: pd.DataFrame,
    df_history: pd.DataFrame,
    fame_spalte: str,
    heute_datum: str,
    header_img_src: str,
    radar_clans: list,
    records: dict,
    strikes_data: dict,
    race_state_de: str,
    raw_mahnwache: list | None,
    top_decks_data: dict,
    echte_neulinge: list,
    rueckkehrer: list,
    warn_rueckkehrer: list,
    kicked_players: dict,
    is_weekly_run: bool,
    clan_overview: dict = None,
    player_profiles: dict = None,
    opponent_decks: dict = None,
    player_war_decks: dict = None,
    current_war_participants: dict = None,
    warlog_data: dict = None,
) -> Tuple[str, pd.DataFrame, str, dict, dict, dict]:
    player_stats = []
    urlauber_liste = []

    if urlaub_path.exists():
        with urlaub_path.open("r", encoding="utf-8") as f:
            urlauber_liste = [line.strip() for line in f if line.strip()]
    urlauber_liste_lower = [u.lower() for u in urlauber_liste]

    role_map = {
        "member":   ("<span class='i18n-de'>Mitglied</span><span class='i18n-en'>Member</span>",   "Member"),
        "elder":    ("<span class='i18n-de'>Ältester</span><span class='i18n-en'>Elder</span>",     "Elder"),
        "coleader": ("<span class='i18n-de'>Vize</span><span class='i18n-en'>Co-leader</span>",     "Co-leader"),
        "leader":   ("<span class='i18n-de'>Anführer</span><span class='i18n-en'>Leader</span>",    "Leader"),
        "unknown":  ("<span class='i18n-de'>Ehemalig</span><span class='i18n-en'>Former</span>",    "Former"),
    }

    # Verwarnungen werden ueber den Spieler-Tag gefuehrt, nicht ueber den Ingame-Namen.
    # Der Namensstand aus frueheren Laeufen wird hier einmalig umgeschluesselt.
    tag_by_name = {
        normalize_player_name(n): normalize_player_tag(tg)
        for n, tg in zip(df_active["player_name"].tolist(), df_active["player_tag"].tolist())
        if str(tg or "").strip()
    }
    strikes = migrate_strikes_to_tags(strikes_data.get("players", {}), tag_by_name)
    last_strike_week = strikes_data.get("last_strike_week", 0)

    curr_week = kriegswoche()  # (Jahr, Woche) – verhindert Fehler beim Jahreswechsel

    karenz_aktiv, karenz_bis = karenzzeit_aktiv()

    apply_strikes_now = False
    if is_weekly_run:
        if not gleiche_woche(last_strike_week, curr_week):
            # Wochenwechsel wird IMMER gebucht – auch in der Karenzzeit. Sonst
            # blieben die Listen der Vorwoche stehen und der Konsequenzen-Block
            # zeigte alte Namen als "diese Woche".
            strikes_data["last_strike_week"] = curr_week
            strikes_data["demoted_this_week"] = []
            strikes_data["kicked_this_week"] = []
            if karenz_aktiv:
                # Bewusst auch KEINE Verwarnung sammeln: Sonst stuende am Tag
                # nach Ablauf der Karenzzeit sofort eine Maßnahme an, und die
                # Schonfrist waere wertlos gewesen.
                print(f"🕊️ Karenzzeit bis {karenz_bis} – Bewertung wird angezeigt, "
                      f"aber keine Verwarnungen, Degradierungen oder Ausschlüsse.")
            else:
                apply_strikes_now = True

    # Vorhandene Historie vorbereiten
    if df_history.empty:
        df_history = pd.DataFrame(columns=["player_name", "score", "date", "trophies"])

    # Loop-invariante Spalten einmal vor der Schleife berechnen
    _all_cols = df_active.columns
    fame_columns_all = sorted(
        [col for col in _all_cols if str(col).startswith("s_") and str(col).endswith("_fame")],
        reverse=True
    )
    # Zeitfenster fuer den Ø-Fame/Deck.
    # Der laufende Krieg (zzzcurrent) bleibt in BEIDEN Modi draussen: Er ist noch
    # nicht abgeschlossen und wuerde den Wert waehrend des Kriegstags wandern
    # lassen – dieselbe Begruendung, aus der er schon bei Decks und Teilnahme
    # ausgeklammert wird.
    _fame_cols_fertig = [c for c in fame_columns_all if LIVE_RACE_ID not in c]
    if FAME_SCHNITT_ALLE_KRIEGE:
        # Ueber alle verzeichneten Kriege: laesst sich vom Mitglied im
        # Kriegsverlauf nachrechnen und schwankt nicht mit dem Zeitfenster.
        fame_cols_rolling = _fame_cols_fertig
    else:
        fame_cols_rolling = _fame_cols_fertig[:4]
    decks_cols_rolling = [col.replace("_fame", "_decks_used") for col in fame_cols_rolling]
    _fame_zeitraum_de = ("Ø alle Kriege" if FAME_SCHNITT_ALLE_KRIEGE
                         else f"Ø letzte {len(fame_cols_rolling)} Kriege")
    _fame_zeitraum_en = ("Avg all wars" if FAME_SCHNITT_ALLE_KRIEGE
                         else f"Avg last {len(fame_cols_rolling)} wars")
    aktueller_decks_spalte = fame_spalte.replace("_fame", "_decks_used")
    _player_profiles   = player_profiles or {}

    # Laeuft gerade ein Krieg? Entscheidet ueber die Beförderungsempfehlung:
    # Ohne laufenden Krieg stammt die Fame aus dem vergangenen Krieg und ist
    # keine aktuelle Leistung.
    #
    # Die Frage haengt bewusst an der FAME-SPALTE, nicht an race_state_de.
    # Vorher stand hier (race_state_de == "Clankrieg") - zwei Fehler in einer
    # Zeile:
    #   1. Das Kolosseum fiel raus, obwohl dort genauso Fame gesammelt wird
    #      und die Live-Spalte dafuer gebaut wird. Gemessen: bei 2800 Fame im
    #      Kolosseum kam keine Empfehlung. Betrifft jede vierte Woche.
    #   2. race_state_de kommt aus einem ZWEITEN currentriverrace-Abruf.
    #      Faellt der Abruf fuer die Live-Spalte aus und dieser nicht, gibt es
    #      keine s_zzzcurrent_fame-Spalte, fame_spalte rutscht auf den letzten
    #      ABGESCHLOSSENEN Krieg - und dessen Fame galt dann als aktuelle
    #      Leistung. Beide Ausfaelle werden nur geloggt, nichts bricht ab.
    # Die Spalte existiert nur, wenn derselbe Abruf Daten geliefert hat, aus
    # dem die Fame stammt. Phase und Zahl koennen so nicht auseinanderlaufen.
    _krieg_laeuft = (fame_spalte == LIVE_FAME_SPALTE)

    for row in df_active.itertuples(index=False):
        raw_role = str(getattr(row, "player_role", "unknown") or "unknown").strip().lower()
        if raw_role == "unknown":
            continue

        name = getattr(row, "player_name", "Unbekannt") or "Unbekannt"
        role_de = role_map.get(raw_role, (raw_role.capitalize(), raw_role.capitalize()))[0]
        is_urlaub = name.lower() in urlauber_liste_lower

        wars_with_participation = int(getattr(row, "player_contribution_count", 0) or 0)
        wars_in_history_window  = int(getattr(row, "player_participating_count", 0) or 0)
        decks_total             = int(getattr(row, "player_total_decks_used", 0) or 0)
        donations               = int(getattr(row, "player_donations", 0) or 0)
        donations_received      = int(getattr(row, "player_donations_received", 0) or 0)
        aktueller_trophy        = int(getattr(row, "player_trophies", 0) or 0)
        total_boat_attacks      = int(getattr(row, "player_total_boat_attacks", 0) or 0)

        # Spieler-Profil (wenn vorhanden)
        player_tag = str(getattr(row, "player_tag", "") or "")
        profile = _player_profiles.get(player_tag, {})

        # Deck-Vollstaendigkeit ueber die abgeschlossenen Kriege, chronologisch
        # (aeltester zuerst), damit bewerte_deck_quote den Beitrittskrieg erkennt.
        _kriege_chrono = []
        for fame_col in reversed([c for c in fame_columns_all if LIVE_RACE_ID not in c]):
            decks_col = fame_col.replace("_fame", "_decks_used")
            in_clan_col = fame_col.replace("_fame", "_in_clan")
            _roh = getattr(row, in_clan_col, None)
            # Aeltere CSV-Staende ohne _in_clan-Spalte: 0 Decks + 0 Fame als "nicht im Clan"
            if _roh is None or pd.isna(_roh):
                _im_clan = not (int(getattr(row, decks_col, 0) or 0) == 0
                                and int(getattr(row, fame_col, 0) or 0) == 0)
            else:
                _im_clan = bool(int(_roh))
            _kriege_chrono.append({"decks": int(getattr(row, decks_col, 0) or 0),
                                   "im_clan": _im_clan})
        deck_quote = bewerte_deck_quote(_kriege_chrono)

        # Gibt es ueberhaupt einen wertbaren Krieg? Wer nur im Beitrittskrieg
        # dabei war - oder nach einer Pause nur im Rueckkehrkrieg - hatte nie
        # 16 Decks zur Verfuegung. Ein Score waere dann keine Leistungsaussage,
        # sondern ein Artefakt des Eintrittszeitpunkts: gemessen zog ein
        # Neuling, der beide verfuegbaren Decks gespielt hatte, den
        # Clan-Schnitt von 93,33 % auf 56,66 % und die Bewertung von STARK auf
        # KRITISCH. Der Welpenschutz deckt das nicht ab, denn der haengt an
        # wars_in_history_window - ein Rueckkehrer hat davon mehrere.
        score_bewertbar = deck_quote["moeglich"] > 0

        # Score-Logik. Welches Modell gilt, entscheidet SCORE_MODELL_ERFUELLUNG,
        # die Gewichte stehen in config.py (SCORE_GEWICHT_*). Hier keine Prozent-
        # werte nennen - sonst driftet der Kommentar von der Rechnung weg.
        #   Erfuellung: gespielte Decks / (Kriege im Clan x 16). Ein verpasster
        #               Krieg zaehlt als 0 von 16, die Anwesenheit steckt darin.
        #   Qualitaet : Normierter Ø Fame/Deck-Wert (75 = min, 225 = max)
        # anwesenheits_rate wird im alten Modell gebraucht und bleibt deshalb.
        anwesenheits_rate = (wars_with_participation / wars_in_history_window) if wars_in_history_window > 0 else 0.0
        max_moegliche_decks   = wars_with_participation * 16
        deck_vollstaendigkeit = (decks_total / max_moegliche_decks) if max_moegliche_decks > 0 else 0.0

        total_war_points   = sum(int(getattr(row, col, 0) or 0) for col in fame_columns_all)
        aktueller_fame     = int(getattr(row, fame_spalte, 0) or 0)
        aktueller_decks    = int(getattr(row, aktueller_decks_spalte, 0) or 0)

        # Ø Punkte: rollierender Schnitt ueber die letzten 3-4 Kriege.
        # Glaettet Ausreisser durch Pech beim Matchmaking für ein faireres Bild.
        rolling_fame  = sum(int(getattr(row, c, 0) or 0) for c in fame_cols_rolling)
        rolling_decks = sum(int(getattr(row, c, 0) or 0) for c in decks_cols_rolling)
        fame_per_deck = round(rolling_fame / rolling_decks) if rolling_decks > 0 else 0
        _fame_tip = t(
            f"{rolling_fame:,} Fame aus {rolling_decks} Decks".replace(",", ".")
            + f" ({_fame_zeitraum_de.replace('Ø ', '')}). Der laufende Krieg zählt nicht mit.",
            f"{rolling_fame:,} fame from {rolling_decks} decks"
            + f" ({_fame_zeitraum_en.replace('Avg ', '')}). The running war is not counted."
        )

        # Score-Berechnung: Gewichte stehen in config.py (SCORE_GEWICHT_*)
        qualitaet = max(0.0, min(1.0, (fame_per_deck - 75) / 150)) if fame_per_deck > 0 else 0.0

        if SCORE_MODELL_ERFUELLUNG:
            # Alternatives Modell: ein einziger Leistungswert statt zwei.
            # Erfuellung misst gegen ALLE Kriege im Clan, nicht nur gegen die
            # mit Teilnahme. Ein komplett verpasster Krieg zaehlt damit als 0 von 16,
            # statt wie bisher aus dem Nenner zu fallen und die Quote zu verbessern.
            # Die Anwesenheit ist dadurch implizit enthalten und entfaellt als
            # eigener Posten - heute schenkt sie 30 der 50 noetigen Punkte.
            # Gleicher Massstab wie bewerte_deck_quote: Ein angebrochener
            # Beitritts- oder Rueckkehrkrieg zaehlt nicht mit. Vorher rechnete der
            # Score mit 16 moeglichen Decks fuer einen Krieg, in dem der Spieler
            # gar nicht 16 spielen KONNTE - waehrend die Deck-Quote denselben
            # Krieg aussparte. Zwei Zahlen, ein Spieler, zwei Urteile: Wer mit 2
            # Decks einstieg und danach 16 von 16 spielte, stand bei Quote 100%
            # und Score 48,33 - unter der Warngrenze, trotz perfekter Nutzung.
            # Der Welpenschutz faengt das nicht ab, der deckt nur den ersten Krieg.
            if deck_quote["moeglich"] > 0:
                max_moegliche_decks   = deck_quote["moeglich"]
                decks_gewertet        = deck_quote["decks"]
            else:
                # Kein wertbarer Krieg im Fenster. Die alte Rechnung bleibt nur,
                # damit die Zahl definiert ist - gewertet wird sie nirgends mehr:
                # score_bewertbar ist hier False, der Spieler liegt in der Stufe
                # "Noch nicht bewertbar" und faellt aus Clan-Schnitt, Ampel,
                # Verlauf und Massnahmen heraus. (Der frueher hier behauptete
                # Welpenschutz deckt den Fall NICHT ab: er haengt an
                # wars_in_history_window, und ein Rueckkehrer hat davon mehrere.)
                max_moegliche_decks   = wars_in_history_window * 16
                decks_gewertet        = decks_total
            deck_vollstaendigkeit = (decks_gewertet / max_moegliche_decks) if max_moegliche_decks > 0 else 0.0
            score = round(
                SCORE_GEWICHT_ERFUELLUNG * deck_vollstaendigkeit +
                SCORE_GEWICHT_QUALITAET * qualitaet,
                2
            )
        else:
            score = round(
                SCORE_ALT_GEWICHT_DECKS * deck_vollstaendigkeit +
                SCORE_ALT_GEWICHT_ANWESENHEIT * anwesenheits_rate +
                SCORE_GEWICHT_QUALITAET * qualitaet,
                2
            )

        leecher_warnung = ""
        if 0 < fame_per_deck < APP_CONFIG["DROPPER_THRESHOLD"]:
            _low_tip = t(
                "Auffällig niedriger Ertrag pro Deck (Schnitt der letzten 3–4 Kriege, bitte Spielweise prüfen)",
                "Notably low points per deck (average of the last 3–4 wars, please review your play style)"
            )
            leecher_warnung = (
                " <span class='custom-tooltip'>⚠️"
                f"<span class='tooltip-text'>{_low_tip}</span></span>"
            )

        historie_spieler = df_history[df_history["player_name"] == name].copy()
        historie_spieler = historie_spieler.sort_values("date")
        vergangene_scores = historie_spieler.tail(5)["score"].tolist()  # 5 vergangene + aktuelle = 6 Punkte im Trend

        past_trophy = aktueller_trophy
        if not historie_spieler.empty and "trophies" in historie_spieler.columns:
            try:
                past_trophy = int(historie_spieler.tail(1)["trophies"].values[0])
            except Exception:
                past_trophy = aktueller_trophy

        trophy_push = aktueller_trophy - past_trophy
        delta = round(score - vergangene_scores[-1], 2) if vergangene_scores else 0.0

        if donations > records.setdefault("donations", {"name": "-", "val": 0})["val"]:
            records["donations"] = {"name": name, "val": donations}
        if delta > records.setdefault("delta", {"name": "-", "val": 0})["val"]:
            records["delta"] = {"name": name, "val": delta}
        if aktueller_trophy > records.setdefault("trophies", {"name": "-", "val": 0})["val"]:
            records["trophies"] = {"name": name, "val": aktueller_trophy}


        # Wer offiziell im Urlaub ist, wird laut Regelwerk aus beiden Clan-Werten
        # herausgenommen – dann darf er auch hier nicht als auffaellig gelten.
        # Sonst stuende ein angemeldeter Urlauber oeffentlich unter "Offene Decks",
        # obwohl er sich genau so verhalten hat, wie er sollte.
        if is_urlaub:
            deck_quote = dict(deck_quote, auffaellig=False)

        quote_warnung = ""
        if deck_quote["auffaellig"]:
            _qtip = t(
                f"Nur {deck_quote['quote']:.0%} der möglichen Decks gespielt "
                f"({deck_quote['decks']} von {deck_quote['moeglich']} in {deck_quote['kriege']} Kriegen, "
                f"{deck_quote['fehlend']} liegengelassen). Der Beitrittskrieg zählt hier nicht mit.",
                f"Only {deck_quote['quote']:.0%} of possible decks played "
                f"({deck_quote['decks']} of {deck_quote['moeglich']} across {deck_quote['kriege']} wars, "
                f"{deck_quote['fehlend']} left unplayed). The joining war is not counted here."
            )
            quote_warnung = (
                " <span class='custom-tooltip' style='font-size: 0.9em;'>🎯"
                f"<span class='tooltip-text'>{_qtip}</span></span>"
            )

        # Trend basiert auf echten Kriegsdaten (Decks gespielt pro Krieg)
        # Spalten: s_DATUM_fame / s_DATUM_decks_used, sortiert absteigend (neueste zuerst)
        # Nur abgeschlossene Kriege: der laufende Krieg (zzzcurrent) zaehlt wie beim Score nicht mit,
        # sonst stuende dort fuer alle ein roter Punkt, solange der Kriegstag laeuft.
        trend_dots = []
        for fame_col in [c for c in fame_columns_all if LIVE_RACE_ID not in c][:6]:
            decks_col = fame_col.replace("_fame", "_decks_used")
            in_clan_col = fame_col.replace("_fame", "_in_clan")
            w_decks = int(getattr(row, decks_col, 0) or 0)
            w_fame  = int(getattr(row, fame_col,  0) or 0)
            # Bei aelteren CSV-Staenden ohne _in_clan-Spalte: auf das alte Verhalten zurueckfallen
            # und 0/0 als "war nicht im Clan" werten.
            _in_clan_raw = getattr(row, in_clan_col, None)
            was_in_clan = -1 if _in_clan_raw is None or pd.isna(_in_clan_raw) else int(_in_clan_raw)
            if was_in_clan == -1:
                if w_decks == 0 and w_fame == 0:
                    continue
            elif was_in_clan == 0:
                continue  # Spieler war in diesem Krieg noch nicht im Clan → kein Punkt
            # Ab hier: Spieler war im Clan. 0 Decks ist damit ein bewusst verpasster Krieg
            # und bekommt einen roten Punkt statt wie bisher zu verschwinden.
            ratio = w_decks / 16
            # Dieselben Grenzen wie die Deck-Spalte. Die Punkte nahmen vorher
            # 0.50 als Gelbgrenze, die Spalte 0.70 - gleiche Groesse, gleiche
            # Tabellenzeile, und nur die Spalte stand in der Legende.
            if ratio >= DECK_QUOTE_GUT:
                trend_dots.append("🟢")
            elif ratio >= DECK_QUOTE_SOLIDE:
                trend_dots.append("🟡")
            else:
                trend_dots.append("🔴")
        trend_dots.reverse()  # ältester links, neuester rechts
        trend_str = "".join(trend_dots) if trend_dots else "🔴"

        trend_scores = vergangene_scores + [score]

        # Streak: in JEDEM gewerteten Krieg alle 16 Decks gespielt, mind. 3 Kriege.
        # Grundlage ist bewerte_deck_quote, derselbe Massstab wie bei Score und
        # Tabelle - sonst haette ein Spieler, der mitten im Krieg beitrat und
        # danach alles spielte, keinen Streak, obwohl er nichts ausgelassen hat.
        # "decks == moeglich" schliesst einen verpassten Krieg automatisch aus:
        # der ist gewertet und steht mit 0 Decks drin.
        #
        # Diese Zahl wird exportiert und von der API uebernommen. Vorher zaehlte
        # app/services.py::compute_streak Wochen mit Score >= 100 - erreicht hat
        # das nie jemand (Hoechstwert ueber 278 Eintraege: 94,67; fuer 100 waeren
        # 225 Fame/Deck noetig). Auf der Website trugen 33 Spieler das Abzeichen,
        # in der API hatte keiner einen Streak.
        streak_kriege = deck_quote["kriege"] if (
            deck_quote["moeglich"] > 0 and deck_quote["decks"] == deck_quote["moeglich"]
        ) else 0
        streak_badge = ""
        if streak_kriege >= STREAK_MIN_KRIEGE:
            _streak_tip = t(
                f"{streak_kriege}x alle Decks gespielt – ohne Ausnahme!",
                f"{streak_kriege}x played every deck – without exception!"
            )
            streak_badge = (
                f" <span class='custom-tooltip align-left' style='font-size: 0.9em;'>🔥 {streak_kriege}"
                f"<span class='tooltip-text'>{_streak_tip}</span></span>"
            )

        # Verwarnungen erst ab dem 2. Krieg der Clan-Zugehoerigkeit und nicht im Urlaub.
        # Bewusst wars_in_history_window (wie lange im Clan) statt wars_with_participation
        # (wie oft gespielt) – sonst schuetzt gerade dauerhafte Inaktivitaet vor der Verwarnung.
        # Schluessel ist der Spieler-Tag (stabil), mit Rueckfall auf den Namen, falls
        # die Zeile ausnahmsweise keinen Tag mitbringt.
        strike_key = normalize_player_tag(player_tag) or name

        if apply_strikes_now:
            # score_bewertbar zusaetzlich zum Welpenschutz: Ein Rueckkehrer kann
            # mehrere Kriege im Fenster haben (also keinen Welpenschutz) und
            # trotzdem keinen einzigen wertbaren Krieg.
            if (not is_urlaub and score_bewertbar
                    and wars_in_history_window > APP_CONFIG["MIN_PARTICIPATION"]):
                if score < APP_CONFIG["STRIKE_THRESHOLD"]:
                    strikes[strike_key] = strikes.get(strike_key, 0) + 1
                else:
                    if strikes.get(strike_key, 0) > 0:
                        strikes[strike_key] -= 1

        strike_val = strikes.get(strike_key, 0)

        if apply_strikes_now:
            # Gemeinsame Regel, siehe app/verwarnung.py::massnahme_fuer. Vorher
            # pruefte dieser Block nur not is_urlaub, waehrend der Zaehler oben
            # zusaetzlich score_bewertbar und den Welpenschutz beachtet - ein
            # Strike aus einer frueheren Woche konnte also noch zuschlagen,
            # nachdem der Spieler unbewertbar geworden war. Und commander_mode
            # entschied ueber denselben Rauswurf nach einer anderen Grenze.
            _massnahme = massnahme_fuer(
                role=raw_role, score=score, strikes=strike_val,
                is_urlaub=is_urlaub, score_bewertbar=score_bewertbar,
                wars_in_window=wars_in_history_window,
            )
            if _massnahme == "degradierung":
                strikes_data.setdefault("demoted_this_week", []).append(name)
                strikes[strike_key] = 0
            elif _massnahme == "rauswurf":
                strikes_data.setdefault("kicked_this_week", []).append(name)
                kicked_players[name] = heute_datum
                strikes[strike_key] = 1

        # Hinweis: strike_badge wird berechnet und in player_stats mitgefuehrt, aber bewusst
        # NICHT in die oeffentliche Tabelle gerendert – eine Verwarnung ist eine interne
        # Massnahme und gehoert nicht neben den Namen auf eine oeffentliche Seite.
        # Die Symbol-Legende erklaert das Zeichen weiterhin fuer die Clanleitung.
        strike_badge = ""
        if name in strikes_data.get("demoted_this_week", []):
            _stip = t("Wurde degradiert! Bewährungschance aktiv.", "Demoted – probation period active.")
            strike_badge = (
                " <span class='custom-tooltip align-left' style='font-size: 0.9em;'>❌ 1/1"
                f"<span class='tooltip-text'>{_stip}</span></span>"
            )
        elif name in strikes_data.get("kicked_this_week", []):
            _stip = t("1 interner Hinweis: interne Maßnahme erfolgt.", "1 internal flag: internal action taken.")
            strike_badge = (
                " <span class='custom-tooltip align-left' style='font-size: 0.9em;'>❌ 1/1"
                f"<span class='tooltip-text'>{_stip}</span></span>"
            )
        elif strike_val > 0:
            _stip = t("Interner Hinweis. Bei 1/1 folgen interne Maßnahmen.", "Internal flag. At 1/1 internal action follows.")
            strike_badge = (
                f" <span class='custom-tooltip align-left' style='font-size: 0.9em;'>❌ {strike_val}/1"
                f"<span class='tooltip-text'>{_stip}</span></span>"
            )

        # Welpenschutz-Logik
        # Massgeblich ist die Clan-Zugehoerigkeit (wars_in_history_window), NICHT die Zahl der
        # Kriege mit Teilnahme. Sonst gilt jemand, der in 10 Kriegen nur einmal spielt, dauerhaft
        # als "neu dabei" und ist damit dauerhaft vor Verwarnungen geschuetzt.
        is_welpenschutz = wars_in_history_window <= APP_CONFIG["MIN_PARTICIPATION"] and not is_urlaub
        welpenschutz_badge = ""
        if is_welpenschutz:
            _wtip = t(
                "Erster Clankrieg – Welpenschutz aktiv. Ab dem 2. Krieg volle Bewertung.",
                "First clan war – pup protection active. Full scoring from the 2nd war on."
            )
            welpenschutz_badge = (
                " <span class='custom-tooltip align-left' style='opacity:0.8;'>🌱"
                f"<span class='tooltip-text'>{_wtip}</span></span>"
            )
            # trend_str wurde bereits oben aus echten Kriegsdaten berechnet – kein Override nötig

        focus_label, focus_color = get_player_focus(
            score=score,
            fame_per_deck=fame_per_deck,
            donations=donations,
            is_welpenschutz=is_welpenschutz,
            current_decks=aktueller_decks
        )
        focus_badge = (
            f"<span class='focus-pill' style='background:{focus_color}22; color:{focus_color}; border:1px solid {focus_color}55;'>{focus_label}</span>"
            if focus_label else
            "<span style='color:#64748b;'>-</span>"
        )

        if is_urlaub:
            status_html = "🏖️ " + t("Urlaub", "Vacation")
            tier = "🏖️ " + t("Abgemeldet / Im Urlaub (Pausiert)", "Logged Off / On Vacation (Paused)")
        else:
            # Gemeinsame Regel, siehe app/promotion.py: Fame im laufenden Krieg
            # UND keine aktive Verwarnung. Vorher stand hier nur die Fame -
            # dieselbe Person bekam gleichzeitig "BEFÖRDERN" und eine
            # Verwarnung angezeigt, und am Trainingstag zaehlte die Fame des
            # vergangenen Krieges als aktuelle Leistung.
            status_html = (
                f"{role_de} <span class='badge-ja'>➔ BEFÖRDERN</span>"
                if ist_befoerderungsreif(aktueller_fame, strike_val, raw_role, _krieg_laeuft)
                else role_de
            )

            if not score_bewertbar:
                # Praefix muss zeichengleich zur tiers-Liste weiter unten sein,
                # sonst findet der Block die Zeile nicht und der Spieler fehlt
                # still in der Tabelle (siehe test_jeder_spieler_hat_einen_block).
                tier = "⏳ " + t("Noch nicht bewertbar", "Not yet rated")
            elif score >= APP_CONFIG["TIER_SEHR_STARK"]:
                tier = t("Sehr stark", "Very Strong")
            elif score >= APP_CONFIG["TIER_SOLIDE"]:
                tier = t("Solide Basis", "Solid Base")
            elif score >= APP_CONFIG["STRIKE_THRESHOLD"]:
                tier = t("Mehr drin", "Underperforming")
            else:
                tier = t("Ausbaufaehig", "Room to Grow")

        player_stats.append({
            "name": name,
            "status": status_html,
            "score": score,
            "delta": delta,
            "teilnahme": f"{wars_with_participation}/{wars_in_history_window}",
            "teilnahme_int": wars_with_participation,
            "fame": aktueller_fame,
            "current_decks": aktueller_decks,
            "war_points_total": total_war_points,
            "donations": donations,
            "donations_received": donations_received,
            "tier": tier,
            "is_urlaub": is_urlaub,
            "is_welpenschutz": is_welpenschutz,
            "score_bewertbar": score_bewertbar,
            "trend_str": trend_str,
            "fame_per_deck": fame_per_deck,
            "leecher_warnung": leecher_warnung,
            "trophy_push": trophy_push,
            "trophies": aktueller_trophy,
            "streak_badge": streak_badge,
            "streak": streak_kriege if streak_kriege >= STREAK_MIN_KRIEGE else 0,
            "strike_badge": strike_badge,
            "welpenschutz_badge": welpenschutz_badge,
            "focus_badge": focus_badge,
            "raw_role": raw_role,
            "boat_attacks": total_boat_attacks,
            "exp_level": profile.get("exp_level", 0),
            "best_trophies": profile.get("best_trophies", 0),
            "win_rate": profile.get("win_rate", 0),
            "challenge_max_wins": profile.get("challenge_max_wins", 0),
            "war_day_wins": profile.get("war_day_wins", 0),
            "favourite_card": profile.get("favourite_card", ""),
            "tag": player_tag,
            # Zeigt die gewerteten Decks, nicht die rohen - sonst widerspricht die
            # Spalte dem Score, der seit 12/2026 denselben Massstab nutzt.
            "total_decks": decks_gewertet if SCORE_MODELL_ERFUELLUNG else decks_total,
            "total_decks_roh": decks_total,
            "deck_vollstaendigkeit": deck_vollstaendigkeit,
            "quote_warnung": quote_warnung,
            "fame_tip": _fame_tip,
            "deck_quote": deck_quote,
            "max_moegliche_decks": max_moegliche_decks,
            "wars_in_window": wars_in_history_window,
            # Fuer die Massnahmen-Empfehlung im Leitungsbereich: der Zaehler und
            # die Kampfqualitaet, aus denen sich "noch N Decks" zurueckrechnen
            # laesst (app/verwarnung.py::decks_bis_zur_grenze).
            "strikes": strike_val,
            "qualitaet": qualitaet,
            # Schon uebersetzt (i18n-Markup) - dieselbe Quelle wie die Rollenspalte.
            "role_de": role_de,
        })

        if is_weekly_run and score_bewertbar:
            # Nur schreiben wenn für diesen Spieler noch kein Eintrag mit diesem Datum existiert.
            # Verhindert Doppeleinträge falls der Weekly-Run versehentlich mehrfach läuft.
            # score_bewertbar: Ohne wertbaren Krieg waere der Eintrag ein
            # Artefakt des Eintrittszeitpunkts - und weil der Verlauf die
            # Trend-Deltas speist, wuerde daraus naechste Woche ein erfundener
            # Aufwaertstrend ("+30") statt eines ersten echten Werts.
            already_written = (
                (df_history["player_name"] == name) & (df_history["date"] == heute_datum)
            ).any()
            if not already_written:
                df_history = pd.concat([
                    df_history,
                    pd.DataFrame([{
                        "player_name": name,
                        "score": score,
                        "date": heute_datum,
                        "trophies": aktueller_trophy
                    }])
                ], ignore_index=True)

    player_stats_path = BASE_DIR / "player_stats.json"
    with open(player_stats_path, "w", encoding="utf-8") as f:
        json.dump([
            {
                "tag": p["tag"],
                "name": p["name"],
                "role": p["raw_role"],
                "score": p["score"],
                "trophies": p["trophies"],
                # Fame im laufenden Krieg – Grundlage der Beförderung (PROMOTION_FAME_MIN).
                # Wird von app/services.py fuer Badge und Kandidatenliste gebraucht.
                "fame": p["fame"],
                "fame_per_deck": p["fame_per_deck"],
                "participation_count": p["teilnahme_int"],
                "total_decks": p["total_decks"],
                "wars_in_window": p["wars_in_window"],
                # Eine Definition fuer Website und API (siehe Streak-Block oben).
                "streak": p["streak"],
                # Beides, damit die API dieselben Schutzregeln anwenden kann wie
                # der Batch (app/verwarnung.py). Ohne sie standen Urlauber,
                # Welpenschutz-Neulinge und Rueckkehrer in der
                # API-Verwarnungsliste – und ueber _prefetch.json in full_auto.
                "score_bewertbar": p["score_bewertbar"],
                "is_urlaub": p["is_urlaub"],
                # Damit die API "noch N Decks" genauso zurueckrechnen kann wie
                # die Leitungskarte im Bericht (decks_bis_zur_grenze). Ohne
                # diese drei blieb das Feld in /massnahmen-status None.
                "deck_quote": {"decks": p["deck_quote"]["decks"],
                               "moeglich": p["deck_quote"]["moeglich"],
                               "kriege": p["deck_quote"]["kriege"]},
                "qualitaet": round(p["qualitaet"], 4),
                "war_points_total": p["war_points_total"],
                "donations": p["donations"],
                "donations_received": p["donations_received"],
            }
            for p in player_stats
        ], f, ensure_ascii=False, indent=2)

    aktive_spieler = [p for p in player_stats if not p["is_urlaub"]]
    # Score-Aggregate zaehlen nur Spieler mit mindestens einem wertbaren Krieg.
    # Wer nur im Beitritts- oder Rueckkehrkrieg dabei war, hatte nie 16 Decks
    # zur Verfuegung; sein Score ist ein Artefakt des Eintrittszeitpunkts.
    # Gemessen: ein einziger solcher Neuling zog den Clan-Schnitt von 93,33 %
    # auf 56,66 % und die Bewertung von STARK auf KRITISCH - obwohl er jedes
    # verfuegbare Deck gespielt hatte.
    # Fame und Decks des LAUFENDEN Kriegs bleiben drin: die werden gepoolt,
    # nicht pro Person gewertet, und wer jetzt spielt, traegt jetzt bei.
    bewertbare_spieler = [p for p in aktive_spieler if p["score_bewertbar"]]

    # Einen Durchlauf für alle Clan-Aggregate
    _score_sum = _fame_sum = _decks_sum = 0
    quality_green = quality_yellow = quality_red = 0
    wf_gruen = wf_gelb = wf_rot = 0
    _n = len(bewertbare_spieler)
    for _p in aktive_spieler:
        if _p["score_bewertbar"]:
            _score_sum += _p["score"]
        if _p["current_decks"] > 0:
            _fame_sum  += _p["fame"]
            _decks_sum += _p["current_decks"]
            _fpd = _p["fame_per_deck"]
            if   _fpd >= QUALITAET_SPIELER_GUT:    quality_green  += 1
            elif _fpd >= QUALITAET_SPIELER_SOLIDE: quality_yellow += 1
            elif _fpd >  0:             quality_red    += 1
        if _p["score_bewertbar"]:
            _s = _p["score"]
            if   _s >= TIER_SOLIDE:         wf_gruen += 1
            elif _s >= STRIKE_THRESHOLD:    wf_gelb  += 1
            else:                           wf_rot   += 1

    clan_avg              = round(_score_sum / _n, 2) if _n else 0
    clan_total_fame       = _fame_sum
    clan_total_decks      = _decks_sum
    clan_avg_points_per_deck = round(clan_total_fame / clan_total_decks) if clan_total_decks > 0 else 0
    clan_teamplay, teamplay_details = calculate_teamplay_score(aktive_spieler)

    # Clan-Kennzahlen fuer die API exportieren, statt sie dort ein zweites Mal
    # zu definieren. Die API bildete die Kampfqualitaet bisher als Mittel der
    # einzelnen fame_per_deck-Werte ueber die Historie, die Website als
    # Summe Fame / Summe Decks des angezeigten Kriegs. Zwei Rechenwege, zwei
    # Zeitraeume, ein Name - und zwei verschiedene Zahlen fuer dieselbe Frage.
    _kennzahlen_pfad = BASE_DIR / "clan_kennzahlen.json"
    try:
        _kennzahlen_pfad.write_text(json.dumps({
            "stand": heute_datum,
            # Die API hat keinen eigenen Zugriff auf den Kriegszustand, braucht
            # ihn aber fuer die Beförderungsregel: fame in player_stats.json
            # stammt immer aus dem letzten Lauf.
            "race_state": race_state_de,
            "krieg_laeuft": _krieg_laeuft,
            "avg_points_per_deck": clan_avg_points_per_deck,
            "total_fame": clan_total_fame,
            "total_decks": clan_total_decks,
            "avg_score_pct": clan_avg,
            "aktive_spieler": len(aktive_spieler),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as e:
        print(f"⚠️ clan_kennzahlen.json nicht schreibbar, die API rechnet dann selbst. ({e})")

    # --- KAMPFQUALITÄT: Verteilung & Trend ---

    prev_quality = records.get("clan_quality", {}).get("val", 0)
    quality_delta = clan_avg_points_per_deck - prev_quality if prev_quality > 0 else None

    if is_weekly_run:
        records["clan_quality"] = {"val": clan_avg_points_per_deck}

    # --- HISTORIE CLEANUP (Nur aktive behalten & max. die letzten 6 Wochen) ---
    aktive_namen_set = set(df_active["player_name"].tolist())
    df_history = df_history[df_history["player_name"].isin(aktive_namen_set)]
    df_history = df_history.groupby("player_name").tail(6).reset_index(drop=True)

    top_performers_list = heapq.nlargest(3, aktive_spieler,
        key=lambda x: (x["score"], x["teilnahme_int"], x["fame"], x["donations"]))

    top_aufsteiger_list = heapq.nlargest(3,
        (p for p in aktive_spieler if p["delta"] > 0),
        key=lambda x: x["delta"])

    top_spender_list = heapq.nlargest(3,
        (p for p in aktive_spieler if p["donations"] > 0),
        key=lambda x: x["donations"])

    top_leecher_list = heapq.nlargest(3,
        (p for p in aktive_spieler if p.get("wars_in_window", 0) > MIN_PARTICIPATION and p["donations"] == 0 and p["donations_received"] > 0),
        key=lambda x: x["donations_received"])

    top_performers_html = "".join([f"<li><b>{esc(p['name'])}</b> ({p['score']}%)</li>" for p in top_performers_list])
    top_aufsteiger_html = "".join([f"<li><b>{esc(p['name'])}</b> (+{p['delta']}%)</li>" for p in top_aufsteiger_list]) if top_aufsteiger_list else f"<li>{t('Keine Verbesserungen', 'No improvements')}</li>"
    top_spender_html = "".join([f"<li><b>{esc(p['name'])}</b> ({p['donations']})</li>" for p in top_spender_list]) if top_spender_list else f"<li>{t('Keine Spenden', 'No donations')}</li>"
    # Spenden-Auffaelligkeiten: nur noch im Admin-Bereich hinter dem 📊-Button, nicht mehr
    # oeffentlich in der Uebersicht. Deshalb hier vollstaendig (nicht nur Top 3) und inklusive
    # der "spendet 0, fordert 0"-Gruppe, die vorher am Namen als 💤 haftete.
    leecher_alle = sorted(
        (p for p in aktive_spieler
         if p.get("wars_in_window", 0) > MIN_PARTICIPATION and p["donations"] == 0 and p["donations_received"] > 0),
        key=lambda x: x["donations_received"], reverse=True)
    sleeper_alle = sorted(
        (p for p in aktive_spieler
         if p.get("wars_in_window", 0) > MIN_PARTICIPATION and p["donations"] == 0 and p["donations_received"] == 0),
        key=lambda x: x["name"].lower())

    _leecher_zeilen = "".join(
        f"<li>📦 <b>{esc(p['name'])}</b> ({p['donations']} {t('gesp.', 'donated')} / {p['donations_received']} {t('empf.', 'received')})</li>"
        for p in leecher_alle)
    _sleeper_zeilen = "".join(
        f"<li>💤 <b>{esc(p['name'])}</b> ({t('spendet 0, fordert 0', 'donates 0, requests 0')})</li>"
        for p in sleeper_alle)
    top_leecher_html = (_leecher_zeilen + _sleeper_zeilen) or f"<li>{t('Keine Auffälligkeiten', 'No issues')} 🎉</li>"

    reliability_state, reliability_color = get_signal_state(clan_avg, APP_CONFIG["CLAN_RELIABLE_GREEN"], APP_CONFIG["CLAN_RELIABLE_YELLOW"])
    quality_state, quality_color = get_signal_state(clan_avg_points_per_deck, APP_CONFIG["BADGE_STARK_FAME"], APP_CONFIG["BADGE_STABIL_FAME"])
    teamplay_state, teamplay_color = get_signal_state(clan_teamplay, 60, 35)

    _signal_label = {"stark": t("STARK", "STRONG"), "okay": "OKAY", "kritisch": t("KRITISCH", "CRITICAL")}
    reliability_label = _signal_label.get(reliability_state, reliability_state.upper())
    teamplay_label    = _signal_label.get(teamplay_state,    teamplay_state.upper())

    if quality_delta is None:
        quality_trend_html = ""
    elif quality_delta > 0:
        quality_trend_html = f"<div style='color:#10b981; font-size:0.88em; margin-top:2px;'>▲ +{quality_delta} {t('zur Vorwoche', 'vs last week')}</div>"
    elif quality_delta < 0:
        quality_trend_html = f"<div style='color:#ef4444; font-size:0.88em; margin-top:2px;'>▼ {quality_delta} {t('zur Vorwoche', 'vs last week')}</div>"
    else:
        quality_trend_html = f"<div style='color:#94a3b8; font-size:0.88em; margin-top:2px;'>→ {t('unverändert', 'unchanged')}</div>"

    quality_dist_html = f"<div style='font-size:0.88em; margin-top:6px; letter-spacing:1px;'>🟢 {quality_green}&nbsp;&nbsp;🟡 {quality_yellow}&nbsp;&nbsp;🔴 {quality_red}</div>"

    clan_ampel_html = f"""
    <div class='signal-board'>
        <div class='signal-card'>
            <h4>📈 {t('Zuverlässigkeit', 'Reliability')}</h4>
            <div class='signal-value' style='color:{reliability_color};'>{reliability_label}</div>
            <div style='color:#94a3b8; font-size:0.92em;'>{t('Bewertung des Clan-Durchschnitts', 'Assessment of clan average')}</div>
            <div class='signal-state' style='color:{reliability_color};'>{reliability_state.upper()}</div>
        </div>
        <div class='signal-card'>
            <h4>⚔️ {t('Kampfqualität', 'Battle Quality')}</h4>
            <div class='signal-value' style='color:{quality_color};'>{clan_avg_points_per_deck}</div>
            {quality_trend_html}
            {quality_dist_html}
            <div style='color:#94a3b8; font-size:0.8em; margin-top:4px;'>{t('Ø Punkte pro Deck', 'Avg points per deck')}</div>
        </div>
        <div class='signal-card'>
            <h4>🤝 {t('Teamplay', 'Teamplay')}</h4>
            <div class='signal-value' style='color:{teamplay_color};'>{teamplay_label}</div>
            <div style='color:#94a3b8; font-size:0.92em;'>{teamplay_details['donors']} {t('von', 'of')} {len(aktive_spieler)} {t('Aktiven spenden mit', 'active members donate')}</div>
            <div class='signal-state' style='color:{teamplay_color};'>{teamplay_label}</div>
        </div>
    </div>
    """

    summary_lines = []

    # 1. Zuverlässigkeit
    if clan_avg >= APP_CONFIG["CLAN_RELIABLE_GREEN"]:
        summary_lines.append(t("Der Clan spielt seine Decks sehr zuverlässig aus.", "The clan plays its decks very reliably."))
    elif clan_avg >= APP_CONFIG["CLAN_RELIABLE_YELLOW"]:
        summary_lines.append(t("Die Zuverlässigkeit ist okay, aber es bleiben noch zu viele Decks liegen.", "Reliability is okay, but too many decks are still left unplayed."))
    else:
        summary_lines.append(t("Beim Ausspielen der Decks verlieren wir aktuell zu viel Boden.", "We are losing too much ground on deck usage right now."))

    # 2. Kampfqualität + Trend
    if clan_avg_points_per_deck >= APP_CONFIG["BADGE_STARK_FAME"]:
        quality_text = t("Die Kampfqualität ist stark – der Clan gewinnt deutlich mehr als er verliert.", "Battle quality is strong – the clan wins significantly more than it loses.")
    elif clan_avg_points_per_deck >= APP_CONFIG["BADGE_STABIL_FAME"]:
        quality_text = t("Die Kampfqualität ist solide, hat aber noch Luft nach oben.", "Battle quality is solid but still has room to grow.")
    else:
        quality_text = t("Die Kämpfe bringen aktuell zu wenig Ertrag pro Deck – mehr normale Kämpfe und Duelle helfen.", "Battles currently yield too little per deck – more normal battles and duels help.")
    if quality_delta is not None and quality_delta > 0:
        quality_text += f" <span style='color:#10b981;'>▲ +{quality_delta} {t('zur Vorwoche', 'vs last week')}.</span>"
    elif quality_delta is not None and quality_delta < 0:
        quality_text += f" <span style='color:#ef4444;'>▼ {quality_delta} {t('zur Vorwoche', 'vs last week')}.</span>"
    summary_lines.append(quality_text)

    # 3. Teamplay
    if teamplay_state == "kritisch":
        summary_lines.append(t("Beim Spenden und Unterstützen im Clan ist gerade noch Luft nach oben.", "There is still room to improve donations and clan support."))
    elif teamplay_state == "okay":
        summary_lines.append(t("Beim Teamplay ist schon was da, aber noch nicht jeder zieht mit.", "Some teamplay is there, but not everyone is pulling their weight yet."))
    else:
        summary_lines.append(t("Auch beim Teamplay wirkt der Clan im Moment sehr geschlossen.", "Teamplay-wise the clan currently looks very tight-knit."))

    # 4. Tier-Verteilung (wf_gruen/gelb/rot aus dem Aggregations-Loop oben)
    summary_lines.append(f"📊 {t('Tier-Verteilung:', 'Tier distribution:')} 🟢 {wf_gruen} {t('stark', 'strong')} &nbsp; 🟡 {wf_gelb} {t('solide', 'solid')} &nbsp; 🔴 {wf_rot} {t('auffällig', 'notable')}.")

    # 5. Deutschland-Ranking
    if clan_overview:
        current_rank = clan_overview.get("local_rank")
        if current_rank:
            prev_rank = records.get("clan_war_rank", {}).get("rank")
            if prev_rank and prev_rank > 0:
                rank_delta = prev_rank - current_rank  # positiv = aufgestiegen
                if rank_delta > 0:
                    summary_lines.append(f"🏅 {t('Deutschland-Ranking:', 'Germany ranking:')} <b>{t('Platz', 'Rank')} #{current_rank}</b> — <span style='color:#10b981;'>↑ {rank_delta} {t('Plätze besser als letzte Woche!', 'places better than last week!')}</span>")
                elif rank_delta < 0:
                    summary_lines.append(f"🏅 {t('Deutschland-Ranking:', 'Germany ranking:')} <b>{t('Platz', 'Rank')} #{current_rank}</b> — <span style='color:#ef4444;'>↓ {abs(rank_delta)} {t('Plätze schlechter als letzte Woche.', 'places worse than last week.')}</span>")
                else:
                    summary_lines.append(f"🏅 {t('Deutschland-Ranking:', 'Germany ranking:')} <b>{t('Platz', 'Rank')} #{current_rank}</b> — {t('unverändert zur Vorwoche.', 'unchanged from last week.')}")
            else:
                summary_lines.append(f"🏅 {t('Deutschland-Ranking:', 'Germany ranking:')} <b>{t('Platz', 'Rank')} #{current_rank}</b>")

    # 6. Aufsteiger (top 3 mit delta > 0)
    if top_aufsteiger_list:
        names_str = ", ".join(f"<b>{esc(p['name'])}</b> <span style='color:#10b981;'>(+{p['delta']}%)</span>" for p in top_aufsteiger_list)
        summary_lines.append(f"🚀 {t('Stärkste Verbesserung:', 'Biggest improvement:')} {names_str}")

    # 6. Absteiger (top 3 mit delta < 0, keine Neulinge)
    top_absteiger_list = sorted(
        [p for p in aktive_spieler if p["delta"] < 0 and not p["is_welpenschutz"]],
        key=lambda x: x["delta"]
    )[:3]
    if top_absteiger_list:
        names_str = ", ".join(f"<b>{esc(p['name'])}</b> <span style='color:#ef4444;'>({p['delta']}%)</span>" for p in top_absteiger_list)
        summary_lines.append(f"⚠️ {t('Stärkster Rückgang:', 'Biggest decline:')} {names_str}")

    # 7+8. Nur an Kampftagen (nicht Trainingstag, da dort bereits in Coach-Ecke)
    if race_state_de in KAMPFTAG_ZUSTAENDE:
        streak_players = sorted(
            [p for p in aktive_spieler if p.get("streak_badge") and not p["is_welpenschutz"]],
            key=lambda x: x["score"], reverse=True
        )[:3]
        if streak_players:
            names_str = ", ".join(f"<b>{esc(p['name'])}</b>" for p in streak_players)
            summary_lines.append(f"🔥 {t('Konstant stark:', 'Consistently strong:')} {names_str}")

        kurz_vor_aufstieg = sorted(
            [p for p in bewertbare_spieler
             if not p["is_welpenschutz"] and not p["is_urlaub"]
             and p["score"] < APP_CONFIG["TIER_SOLIDE"]
             and p["score"] >= APP_CONFIG["TIER_SOLIDE"] - AUFSTIEG_BAND],
            key=lambda x: x["score"], reverse=True
        )
        if kurz_vor_aufstieg:
            names_str = ", ".join(f"<b>{esc(p['name'])}</b> ({p['score']}%)" for p in kurz_vor_aufstieg)
            summary_lines.append(f"⚡ {t('Fast im grünen Bereich:', 'Almost in the green zone:')} {names_str} – {t('noch ein paar Kämpfe!', 'a few more battles!')}")

    weekly_summary_html = f"<div class='info-box' style='border-left-color: #fbbf24;'><h3 style='margin-top:0; color:#fbbf24;'>🧭 {t('Wochenfazit', 'Weekly Summary')}</h3><ul style='margin:0;'>" + "".join([f"<li>{line}</li>" for line in summary_lines]) + "</ul></div>"

    aktive_namen_set = set(df_active["player_name"].tolist())
    preliminary_open_decks = sum(
        m["offen"]
        for m in (raw_mahnwache or [])
        if m["name"].lower() not in urlauber_liste_lower and m["name"] in aktive_namen_set
    )

    coach_items = []
    low_quality_count = sum(1 for p in aktive_spieler if p["current_decks"] > 0 and p["fame_per_deck"] < APP_CONFIG["DROPPER_THRESHOLD"])
    # Nur bewertbare Spieler: ein Beitrittskrieg-Neuling ist kein Problemfall.
    low_score_count = sum(1 for p in bewertbare_spieler if p["score"] < APP_CONFIG["TIER_SOLIDE"])
    newbie_count = sum(1 for p in aktive_spieler if p["is_welpenschutz"])

    # ── Trainingstag: motivierende Coach-Ecke ────────────────────────────────
    if race_state_de == "Trainingstag":
        training_items = []

        # Clan-Gesamtstärke
        if clan_avg >= APP_CONFIG["CLAN_RELIABLE_GREEN"]:
            training_items.append(
                f"<li><b>💪 {t('Starke Clan-Performance!', 'Strong clan performance!')}</b> {t('Unser Clan-Durchschnitt liegt bei', 'Our clan average is')} <b>{clan_avg}%</b> {t('— das ist ein richtig solides Fundament. Weiter so!', '— that is a really solid foundation. Keep it up!')}</li>"
            )
        elif clan_avg >= APP_CONFIG["CLAN_RELIABLE_YELLOW"]:
            training_items.append(
                f"<li><b>📈 {t('Auf gutem Kurs!', 'On track!')}</b> {t('Clan-Schnitt:', 'Clan average:')} <b>{clan_avg}%</b>. {t('Noch ein Schritt und wir sind auf Top-Niveau — der nächste Krieg ist unsere Chance.', 'One more step and we are at top level — the next war is our chance.')}</li>"
            )
        else:
            training_items.append(
                f"<li><b>🔥 {t('Jetzt angreifen!', 'Time to push!')}</b> {t('Clan-Schnitt liegt bei', 'Clan average is')} <b>{clan_avg}%</b>. {t('Der Trainingstag ist die perfekte Zeit, neue Decks zu testen und sich für den nächsten Krieg bereit zu machen.', 'Training day is the perfect time to test new decks and get ready for the next war.')}</li>"
            )

        # Aufsteiger shoutout
        aufsteiger = sorted(
            [p for p in aktive_spieler if p["delta"] > 0],
            key=lambda x: x["delta"], reverse=True
        )[:3]
        if aufsteiger:
            names_str = ", ".join(
                f"<b>{esc(p['name'])}</b> <span style='color:#10b981;'>+{p['delta']}%</span>"
                for p in aufsteiger
            )
            training_items.append(
                f"<li><b>🚀 {t('Shoutout an unsere Aufsteiger!', 'Shoutout to our top risers!')}</b> {names_str} {t('— diese Spieler haben sich zuletzt besonders verbessert. Top!', '— these players improved the most recently. Top!')}</li>"
            )

        # Streak-Highlights (3+ grüne Kriege)
        streak_players = sorted(
            [p for p in aktive_spieler if p.get("streak_badge") and not p["is_welpenschutz"]],
            key=lambda x: x["score"], reverse=True
        )[:3]
        if streak_players:
            names_str = ", ".join(f"<b>{esc(p['name'])}</b>" for p in streak_players)
            training_items.append(
                f"<li><b>🔥 {t('Konstanz zahlt sich aus!', 'Consistency pays off!')}</b> {names_str} {t('liefern Krieg für Krieg ab — genau das trägt den Clan nach vorne.', 'deliver war after war — that is exactly what moves the clan forward.')}</li>"
            )

        # Spieler kurz vor Tier-Aufstieg
        kurz_vor_aufstieg = sorted(
            [p for p in bewertbare_spieler
             if not p["is_welpenschutz"] and not p["is_urlaub"]
             and p["score"] < APP_CONFIG["TIER_SOLIDE"]
             and p["score"] >= APP_CONFIG["TIER_SOLIDE"] - AUFSTIEG_BAND],
            key=lambda x: x["score"], reverse=True
        )
        if kurz_vor_aufstieg:
            names_str = ", ".join(
                f"<b>{esc(p['name'])}</b> ({p['score']}%)"
                for p in kurz_vor_aufstieg[:3]
            )
            grenze = APP_CONFIG["TIER_SOLIDE"]
            training_items.append(
                f"<li><b>⚡ {t('Fast da!', 'Almost there!')}</b> {names_str} {t('stehen kurz vor dem Sprung in die', 'are close to reaching')} <i>{t('Solide Basis', 'Solid Base')}</i> ({t('ab', 'from')} {grenze}%). {t('Noch ein guter Krieg reicht!', 'One more good war is all it takes!')}</li>"
            )

        # Neulinge willkommen
        neulinge = [p for p in aktive_spieler if p["is_welpenschutz"]]
        if neulinge:
            namen = ", ".join(f"<b>{esc(p['name'])}</b>" for p in neulinge[:4])
            training_items.append(
                f"<li><b>👋 {t('Willkommen im Team!', 'Welcome to the team!')}</b> {namen} {t('— schön, euch dabei zu haben. Einfach Decks spielen, ausprobieren, Spaß haben. Der Rest kommt von alleine.', '— great to have you here. Just play your decks, experiment and have fun. The rest will follow.')}</li>"
            )

        # Allgemeiner Motivations-Abschluss
        training_items.append(
            f"<li><b>🎯 {t('Trainingstag-Tipp:', 'Training Day Tip:')}</b> {t('Jetzt ist der beste Moment, neue Deck-Ideen auszuprobieren — ohne Druck, ohne Konsequenzen. Wer den nächsten Krieg stark starten will, nutzt diese Zeit zum Testen.', 'Now is the best time to try out new deck ideas — no pressure, no consequences. If you want to start the next war strong, use this time to experiment.')}</li>"
        )

        coach_html = (
            "<div class='info-box' style='border-left-color: #a78bfa;'>"
            f"<h3 style='margin-top:0; color:#a78bfa;'>🧠 {t('Coach-Ecke', 'Coach Corner')}</h3>"
            f"<p style='margin-top:0;'>{t('Trainingstag — Zeit zum Durchatmen, Ausprobieren und Vorbereiten:', 'Training day — time to breathe, experiment and prepare:')}</p>"
            "<ul style='margin-bottom:0;'>" + "".join(training_items[:6]) + "</ul>"
            "</div>"
        )
    else:
        # ── Sieg-Prognose aus Radar-Daten ─────────────────────────────────────
        if race_state_de in KAMPFTAG_ZUSTAENDE and len(radar_clans) >= 2:
            us = next((c for c in radar_clans if c["is_us"]), None)
            if us:
                def get_eff(c):
                    mh = c.get("medals_heute")
                    if mh is not None and c["decks_used"] > 0:
                        return round(mh / c["decks_used"])
                    if c["decks_used"] > 0:
                        return round(c["medals"] / c["decks_used"])
                    return None

                played = [c for c in radar_clans if c["decks_used"] > 0]
                eff_values = [get_eff(c) for c in played if get_eff(c) is not None]
                fallback_eff = (round(sum(eff_values) / len(eff_values)) if eff_values
                                else PROGNOSE_EFF_RUECKFALL)
                fallback_eff = max(PROGNOSE_EFF_MIN, min(PROGNOSE_EFF_MAX, fallback_eff))

                def project_rank_asymmetric(clans, our_eff: int):
                    results = []
                    for c in clans:
                        remaining = max(0, c["max_decks"] - c["decks_used"])
                        if c["is_us"]:
                            eff = max(75, min(250, our_eff))
                        else:
                            eff = get_eff(c) or fallback_eff
                            eff = max(75, min(250, eff))
                        projected = c["medals"] + remaining * eff
                        results.append({"name": c["name"], "is_us": c["is_us"],
                                        "projected": int(projected), "remaining": remaining, "eff": eff})
                    results.sort(key=lambda x: x["projected"], reverse=True)
                    our_entry = next(r for r in results if r["is_us"])
                    rank = results.index(our_entry) + 1
                    return rank, int(our_entry["projected"])

                real_projections = []
                for c in radar_clans:
                    eff = get_eff(c) or fallback_eff
                    eff = max(75, min(250, eff))
                    remaining = max(0, c["max_decks"] - c["decks_used"])
                    real_projections.append({"name": c["name"], "is_us": c["is_us"],
                                             "projected": int(c["medals"] + remaining * eff),
                                             "remaining": remaining, "eff": eff})
                real_projections.sort(key=lambda x: x["projected"], reverse=True)
                our_real = next(r for r in real_projections if r["is_us"])
                rank_real = real_projections.index(our_real) + 1

                rank_worst, medals_worst = project_rank_asymmetric(radar_clans, 75)
                rank_best,  medals_best  = project_rank_asymmetric(radar_clans, 200)
                medals_real = our_real["projected"]

                def rank_badge_de(r):
                    return {1: "🥇 Platz 1", 2: "🥈 Platz 2", 3: "🥉 Platz 3"}.get(r, f"Platz {r}")

                def rank_badge_en(r):
                    return {1: "🥇 Place 1", 2: "🥈 Place 2", 3: "🥉 Place 3"}.get(r, f"Place {r}")

                row_worst = t(
                    f"🔴 Worst Case <i>(wir 75/Deck, Gegner ihr Schnitt)</i>: <b>{rank_badge_de(rank_worst)}</b> — ~{medals_worst:,} Punkte",
                    f"🔴 Worst Case <i>(us 75/deck, opponents their avg)</i>: <b>{rank_badge_en(rank_worst)}</b> — ~{medals_worst:,} pts"
                )
                row_real = t(
                    f"🟡 Realistisch <i>(alle auf aktuellem Schnitt, wir ~{our_real['eff']}/Deck)</i>: <b>{rank_badge_de(rank_real)}</b> — ~{medals_real:,} Punkte",
                    f"🟡 Realistic <i>(all at current avg, us ~{our_real['eff']}/deck)</i>: <b>{rank_badge_en(rank_real)}</b> — ~{medals_real:,} pts"
                )
                row_best = t(
                    f"🟢 Best Case <i>(wir 200/Deck, Gegner ihr Schnitt)</i>: <b>{rank_badge_de(rank_best)}</b> — ~{medals_best:,} Punkte",
                    f"🟢 Best Case <i>(us 200/deck, opponents their avg)</i>: <b>{rank_badge_en(rank_best)}</b> — ~{medals_best:,} pts"
                )

                if rank_worst == 1:
                    fazit = t("Selbst wenn wir alle Decks verlieren, halten wir <b>Platz 1</b>. Einfach alle Decks spielen!",
                              "Even if we lose all decks, we hold <b>Place 1</b>. Just play all decks!")
                elif rank_best == 1 and rank_worst <= 2:
                    fazit = t(f"Zwischen <b>Platz {rank_worst}</b> und <b>Platz 1</b> – unsere Kampfqualität entscheidet!",
                              f"Between <b>Place {rank_worst}</b> and <b>Place 1</b> – our battle quality decides!")
                elif rank_best == 1:
                    fazit = t("Platz 1 ist möglich – aber nur wenn wir deutlich besser kämpfen als aktuell. Alle Siege zählen!",
                              "Place 1 is possible – but only if we fight significantly better than now. Every win counts!")
                elif rank_real == 1 and rank_worst >= 2:
                    fazit = t(f"Realistisch <b>Platz 1</b>, aber bei schlechten Kämpfen droht <b>Platz {rank_worst}</b>. Qualität halten!",
                              f"Realistically <b>Place 1</b>, but poor battles risk <b>Place {rank_worst}</b>. Keep up the quality!")
                elif rank_best <= 2:
                    fazit = t(f"<b>Platz {rank_best}</b> ist das beste erreichbare Ergebnis heute. Alle Decks spielen!",
                              f"<b>Place {rank_best}</b> is the best achievable result today. Play all decks!")
                else:
                    fazit = t("Platz 1 oder 2 ist heute nicht mehr erreichbar. Alle Decks spielen für maximale Trophäen.",
                              "Place 1 or 2 is no longer reachable today. Play all decks for maximum trophies.")

                prognose_item = (
                    f"<li><b>📊 {t('Sieg-Prognose – 3 Szenarien', 'Victory Forecast – 3 Scenarios')}</b> ({us['decks_used']}/{us['max_decks']} {t('Decks gespielt heute', 'decks played today')}):"
                    f"<ul style='margin: 6px 0 4px 0; padding-left: 18px; font-size: 0.95em;'>"
                    f"<li>{row_worst}</li><li>{row_real}</li><li>{row_best}</li>"
                    f"</ul><span style='color:#94a3b8; font-size:0.9em;'>→ {fazit}</span></li>"
                )
                coach_items.append(prognose_item)

        if preliminary_open_decks > 0:
            open_de = f"Heute sind noch <b>{preliminary_open_decks}</b> Decks offen. Konstanz bringt uns im Moment am schnellsten nach vorne."
            open_en = f"<b>{preliminary_open_decks}</b> decks still open today. Consistency moves us forward fastest right now."
            coach_items.append(f"<li><b>{t('Offene Decks zuerst dicht machen:', 'Close out open decks first:')}</b> {t(open_de, open_en)}</li>")
        if low_quality_count > 0:
            dropper = APP_CONFIG["DROPPER_THRESHOLD"]
            quality_de = f"Bei <b>{low_quality_count}</b> Spielern liegt der Ø-Wert unter {dropper}. Lieber normale Kämpfe als Bootsangriffe verschwenden."
            quality_en = f"<b>{low_quality_count}</b> players have an average below {dropper}. Prefer normal battles over wasting boat attacks."
            coach_items.append(f"<li><b>{t('Kämpfe sauber ausspielen:', 'Play battles cleanly:')}</b> {t(quality_de, quality_en)}</li>")
        if teamplay_details["leecher"] > 0 or teamplay_details["sleeper"] > 0:
            leecher_n = teamplay_details["leecher"]
            sleeper_n = teamplay_details["sleeper"]
            team_de = f"Aktuell haben wir <b>{leecher_n}</b> Spieler mit auffaelligem Spendenverhalten und <b>{sleeper_n}</b> spendeninaktive Spieler. Ein paar Spenden mehr machen den Clan direkt runder."
            team_en = f"We currently have <b>{leecher_n}</b> players with notable donation behavior and <b>{sleeper_n}</b> donation-inactive players. A few more donations make the clan instantly more rounded."
            coach_items.append(f"<li><b>{t('Mehr Teamplay hilft sofort:', 'More teamplay helps immediately:')}</b> {t(team_de, team_en)}</li>")
        if newbie_count > 0 or low_score_count > 0:
            coach_items.append(f"<li><b>{t('Sauber statt kompliziert:', 'Clean instead of complicated:')}</b> {t('Auch mit Erfahrung bringen im Krieg oft klar aufgebaute, verlaesslich spielbare Decks mehr Konstanz als sehr spezielle Listen. Erst sauber ausspielen, dann experimentieren.', 'Even with experience, clearly built, reliably playable decks often bring more consistency in war than very special lists. Play cleanly first, then experiment.')}</li>")

        coach_html = ""
        if coach_items:
            coach_html = f"<div class='info-box' style='border-left-color: #10b981;'><h3 style='margin-top:0; color:#10b981;'>🧠 {t('Coach-Ecke', 'Coach Corner')}</h3><p style='margin-top:0;'>{t('Hinweise und Prognose für den aktuellen Stand:', 'Notes and forecast for the current state:')}</p><ul style='margin-bottom:0;'>" + "".join(coach_items[:6]) + "</ul></div>"

    kandidaten_demote = strikes_data.get("demoted_this_week", [])
    kandidaten_kick = strikes_data.get("kicked_this_week", [])

    top_pusher_list = sorted(
        [p for p in aktive_spieler if p["trophy_push"] > 0],
        key=lambda x: x["trophy_push"],
        reverse=True
    )[:3]
    if top_pusher_list:
        pusher_html = "".join([f"<li><b>{esc(p['name'])}</b> (+{p['trophy_push']} 🏆)</li>" for p in top_pusher_list])
        pusher_chat = f"🚀 Top-Pusher: {top_pusher_list[0]['name']} (+{top_pusher_list[0]['trophy_push']}🏆)"
    else:
        pusher_html = f"<li>{t('Niemand', 'Nobody')}</li>"
        pusher_chat = ""

    urlaub_html = f"<li>{t('Niemand', 'Nobody')}</li>"
    if urlauber_liste:
        urlaub_html = "".join([f"<li>🏖️ <b>{esc(u)}</b></li>" for u in urlauber_liste])

    radar_html = ""
    # Die Teilnahme-Bilanz liest NUR die abgelegten Tageswerte, nicht die
    # Live-Liste: sie soll das ganze Rennen zeigen, nicht den heutigen Tag.
    teilnahme_html = baue_teilnahme_html(load_kriegstage(), t, _krieg_laeuft)
    if radar_clans:
        _state_i18n = {
            "Clankrieg":   t("Clankrieg",   "Clan War"),
            "Colosseum":   "Colosseum",
            "Trainingstag": t("Trainingstag", "Training Day"),
            KRIEGSPHASE_UNBEKANNT: t("Unbekannt", "Unknown"),
        }
        radar_hint = f" <span style='font-size:0.8em; opacity:0.8; font-weight:normal;'>(Status: {_state_i18n.get(race_state_de, race_state_de)})</span>"
        radar_html = f"<div class='info-box' style='border-left-color: #f43f5e; background: rgba(159, 18, 57, 0.15); margin-bottom: 25px;'><h3 style='margin-top: 0; color: #f43f5e; margin-bottom: 12px; font-size: 1.2em;'>📡 {t('Live Kriegs-Radar', 'Live War Radar')}{radar_hint}</h3>"
        radar_html += "<div style='overflow-x: auto;'><table class='radar-table' style='width: 100%; border-collapse: collapse; font-size: 0.95em; table-layout: fixed;'>"
        radar_html += "<colgroup><col style='width:30%'><col style='width:14%'><col style='width:18%'><col style='width:18%'><col style='width:20%'></colgroup>"
        radar_html += f"<tr style='border-bottom: 1px solid rgba(255,255,255,0.1); color: #94a3b8; font-weight: 600; text-align: left;'><td style='padding-bottom: 8px; border: none; text-align: left;'>{t('Clan', 'Clan')}</td><td style='padding-bottom: 8px; border: none; text-align: center;'>⛵ {t('Boot', 'Boat')}</td><td style='padding-bottom: 8px; border: none; text-align: center;'>🥇 {t('Medaille', 'Medal')}</td><td style='padding-bottom: 8px; border: none; text-align: center;'>⚡ {t('Effizienz', 'Efficiency')}</td><td style='padding-bottom: 8px; border: none; text-align: center;'>🏆 {t('Trophäe', 'Trophy')}</td></tr>"

        for idx, c in enumerate(radar_clans):
            bold_name = f"<b style='color:#fff;'>{esc(c['name'])} {t('(WIR)', '(US)')}</b>" if c["is_us"] else esc(c["name"])
            bg_color = "rgba(255,255,255,0.05)" if idx % 2 == 0 else "transparent"
            medals_heute = c.get("medals_heute")
            if medals_heute is not None and c['decks_used'] > 0:
                effizienz = round(medals_heute / c['decks_used'])
                effizienz_str = str(effizienz)
            elif medals_heute is None and c['decks_used'] > 0:
                effizienz_str = "<span style='color:#64748b; font-size:0.85em;'>~</span>"
            else:
                effizienz_str = "–"
            radar_html += f"<tr style='background: {bg_color}; border-bottom: 1px solid rgba(255,255,255,0.02);'>"
            radar_html += f"<td style='padding: 10px 5px;'>{bold_name}<br><span style='font-size: 0.8em; color: #cbd5e1;'>🃏 {c['decks_used']} / {c.get('max_decks', 200)} Decks</span></td>"
            radar_html += f"<td style='text-align: center; font-weight: bold; color: #f8fafc;'>{c['boat_attacks']}</td>"
            radar_html += f"<td style='text-align: center; font-weight: bold; color: #fbbf24;'>{c['medals']}</td>"
            radar_html += f"<td style='text-align: center; font-weight: bold; color: #22d3ee;'>{effizienz_str}</td>"
            radar_html += f"<td style='text-align: center; font-weight: bold; color: #c084fc;'>{c['trophies']}</td>"
            radar_html += "</tr>"
        radar_html += "</table></div></div>"

    mahnwache_html = ""
    ist_kampftag = race_state_de in KAMPFTAG_ZUSTAENDE
    # None heisst: keine Teilnehmerdaten. Dann gibt es weder offene Decks noch
    # eine Entwarnung zu melden. Frueher war die leere Liste eines
    # ausgefallenen Abrufs von "niemand hat offene Decks" nicht zu
    # unterscheiden - reproduziert: niemand hatte gespielt, die Seite meldete
    # "Alle aktiven Spieler haben ihre Decks für heute gespielt!" und
    # 8 / 8 Decks (100 %).
    mahnwache_daten = raw_mahnwache is not None

    total_active_players = len(aktive_spieler)
    total_decks_today = total_active_players * 4
    total_open_decks = 0
    hype_balken_html = ""

    if ist_kampftag and mahnwache_daten:
        aktive_namen_list = df_active["player_name"].tolist()
        raw_mahnwache.sort(key=lambda x: x["offen"], reverse=True)
        gefilterte_mahnwache = []
        mahnwache_colors = MAHNWACHE_COLORS
        mahnwache_idx = 0
        for m in raw_mahnwache:
            if m["name"].lower() not in urlauber_liste_lower and m["name"] in aktive_namen_list:
                name_color = mahnwache_colors[mahnwache_idx % len(mahnwache_colors)]
                offen_label = t(f"({m['offen']} offen)", f"({m['offen']} open)")
                gefilterte_mahnwache.append(
                    f"<span style='color:{name_color}; font-weight:800;'>{esc(m['name'])}</span> "
                    f"<span style='color:#ffffff;'>{offen_label}</span>"
                )
                mahnwache_idx += 1
                total_open_decks += m["offen"]

        if gefilterte_mahnwache:
            mahnwache_html = f"<div class='info-box' style='border-left-color: #ef4444; background: rgba(239, 68, 68, 0.15); padding: 15px 25px; margin-bottom: 40px;'><h4 style='margin-top: 0; color: #ef4444; margin-bottom: 8px;'>⏰ {t('Mahnwache (Noch offene Decks heute):', 'Vigil (Decks still open today):')}</h4><p style='margin: 0; font-size: 0.95em;'>{', '.join(gefilterte_mahnwache)}</p></div>"
        else:
            mahnwache_html = f"<div class='info-box' style='border-left-color: #10b981; background: rgba(16, 185, 129, 0.15); padding: 15px 25px; margin-bottom: 40px;'><h4 style='margin-top: 0; color: #10b981; margin-bottom: 0;'>✅ {t('Alle aktiven Spieler haben ihre Decks für heute gespielt!', 'All active players have played their decks for today!')}</h4></div>"

        played_decks_today = total_decks_today - total_open_decks
        hype_percentage = int((played_decks_today / total_decks_today) * 100) if total_decks_today > 0 else 0
        hype_color = "#ef4444" if hype_percentage < 50 else "#fbbf24" if hype_percentage < 90 else "#10b981"

        tagesziel_titel = ("🎯 " + t("Tagesziel: Trainings-Kämpfe", "Daily Goal: Training Battles")) if "Training" in race_state_de else ("🎯 " + t("Tagesziel: Clan-Kriegs Kämpfe", "Daily Goal: Clan War Battles"))

        hype_balken_html = f"""
        <div style='background: rgba(30, 41, 59, 0.8); border-radius: 12px; padding: 20px; margin-bottom: 25px; border: 1px solid rgba(255,255,255,0.1); box-shadow: 0 4px 15px rgba(0,0,0,0.2);'>
            <div style='display: flex; justify-content: space-between; margin-bottom: 10px; align-items: baseline;'>
                <h3 style='margin: 0; color: #f8fafc; font-size: 1.1em;'>{tagesziel_titel}</h3>
                <span style='font-weight: bold; color: {hype_color}; font-size: 1.1em;'>{played_decks_today} / {total_decks_today} {t('Decks', 'decks')} ({hype_percentage}%)</span>
            </div>
            <div style='background: rgba(0,0,0,0.5); border-radius: 8px; height: 14px; width: 100%; overflow: hidden;'>
                <div style='background: {hype_color}; width: {hype_percentage}%; height: 100%; border-radius: 8px; transition: width 1s ease-in-out;'></div>
            </div>
        </div>
        """

    elif ist_kampftag or race_state_de == KRIEGSPHASE_UNBEKANNT:
        # Eine fehlende Grundlage ist eine Aussage, kein Anlass fuer einen
        # Ersatzwert (Regel 18). Neutral in Gelb: kein Erfolg, kein Alarm.
        mahnwache_html = (
            "<div class='info-box' style='border-left-color: #fbbf24; "
            "background: rgba(251, 191, 36, 0.10); padding: 15px 25px; margin-bottom: 40px;'>"
            f"<h4 style='margin-top: 0; color: #fbbf24; margin-bottom: 6px;'>⚠️ "
            f"{t('Live-Kriegsdaten gerade nicht abrufbar', 'Live war data currently unavailable')}</h4>"
            f"<p style='margin: 0; font-size: 0.95em;'>"
            f"{t('Offene Decks und Tagesziel erscheinen wieder mit dem nächsten Lauf.', 'Open decks and the daily goal will return with the next run.')}"
            "</p></div>"
        )

    cr_top_names = ", ".join([p["name"] for p in top_performers_list])
    top_spender_names = ", ".join([p["name"] for p in top_spender_list][:2])
    echte_leecher = [p for p in top_leecher_list if p["donations"] == 0 and p["donations_received"] > 0]
    leecher_names = ", ".join([p["name"] for p in echte_leecher][:2]) if echte_leecher else ""

    chat_blocks = []

    for chunk in chunk_list(echte_neulinge, 3):
        names_str = ", ".join(chunk)
        welcome_vars = {
            "Sachlich": f"👋 Moin {names_str}, willkommen bei uns im Clan. Alles Wichtige findet ihr unter {CLAN_URL}",
            "Motivierend": f"🎉 Moin {names_str}, herzlich willkommen in der {CLAN_NAME}-Family! Alles Wichtige findet ihr unter {CLAN_URL}",
            "Kurz & Knackig": f"👋 Moin {names_str}, willkommen im Clan! Alles Wichtige: {CLAN_URL}"
        }
        chat_blocks.append(welcome_vars)

    for chunk in chunk_list(rueckkehrer, 3):
        names_str = ", ".join(chunk)
        rueckkehrer_vars = {
            "Sachlich": f"👋 Moin {names_str}, willkommen zurück. Schön, dass ihr wieder da seid.",
            "Motivierend": f"🎉 Moin {names_str}, nice dass ihr wieder am Start seid! Willkommen zurück in der HAMBURG-Family.",
            "Kurz & Knackig": f"👋 Willkommen zurück {names_str}! Schön, euch wieder im Clan zu haben."
        }
        chat_blocks.append(rueckkehrer_vars)

    for chunk in chunk_list(warn_rueckkehrer, 3):
        names_str = ", ".join(chunk)
        rueckkehrer_vars = {
            "Sachlich": f"⚠️ Info an die Vizes: {names_str} ist wieder da. Bitte die Aktivität in den nächsten Wochen etwas im Blick behalten.",
            "Motivierend": f"👀 {names_str} ist wieder am Start. Geben wir der Sache eine faire neue Chance und schauen auf die Aktivität.",
            "Kurz & Knackig": f"⚠️ Hinweis: {names_str} ist wieder da. Aktivität bitte im Auge behalten."
        }
        chat_blocks.append(rueckkehrer_vars)

    msg_1_vars = {
        "Sachlich": f"📊 Clan-Ø: {clan_avg}%. MVPs: {cr_top_names} 🏆 {pusher_chat}",
        "Motivierend": f"🔥 Super Leistung! Clan-Ø: {clan_avg}%. Ein dickes Danke an unsere MVPs: {cr_top_names}! {pusher_chat}",
        "Kurz & Knackig": f"⚔️ Auswertung da! Schnitt: {clan_avg}%. Top 3: {cr_top_names}. {pusher_chat}"
    }
    chat_blocks.append(msg_1_vars)

    msg_2_sachlich = f"🃏 Ein Lob an unsere Top-Spender: {top_spender_names}! 🤝" if top_spender_list else "🃏 Kaum Spenden diese Woche. Ein Clan lebt vom Geben UND Nehmen! 🤝"
    if echte_leecher:
        msg_2_sachlich += f" | 📦 Spenden auffällig: {leecher_names}."
    msg_2_motiv = f"💚 Wahnsinn, was ihr spendet! Top-Supporter: {top_spender_names}. Danke fürs Karten teilen!" if top_spender_list else "💚 Vergesst das Spenden nicht, Team! Jeder braucht mal Karten."
    msg_2_streng = f"⚠️ Spenden-Check: Danke an {top_spender_names}." if top_spender_list else "⚠️ Null Spenden-Moral diese Woche!"
    if echte_leecher:
        msg_2_streng += f" Spenden auffällig: {leecher_names}. Bitte wieder etwas mehr mitgeben."

    msg_2_vars = {
        "Sachlich": msg_2_sachlich,
        "Motivierend": msg_2_motiv,
        "Kurz & Knackig": msg_2_streng
    }
    chat_blocks.append(msg_2_vars)

    dropper_names = [
        p["name"] for p in aktive_spieler
        if 0 < p["fame_per_deck"] < APP_CONFIG["DROPPER_THRESHOLD"] and not p["is_urlaub"]
    ]
    if dropper_names:
        names_str = ", ".join(dropper_names)
        dropper_vars = {
            "Sachlich": f"⚠️ Hinweis an {names_str}: Euer Punkteschnitt pro Deck ist aktuell auffällig niedrig (<{APP_CONFIG['DROPPER_THRESHOLD']}). Bitte setzt eure Decks möglichst in normalen Kämpfen oder Duellen ein. Jeder Punkt hilft dem Clan. ⚔️",
            "Motivierend": f"💡 Kleiner Tipp an {names_str}: Normale Kämpfe oder Duelle bringen dem Clan meist deutlich mehr als Spezialangriffe. Spielt eure Decks am besten sauber in den Standard-Modi aus. 💪",
            "Kurz & Knackig": f"⚠️ Hinweis an {names_str}: Bitte Decks möglichst in normalen Kämpfen oder Duellen ausspielen. Das bringt dem Clan meist mehr Punkte."
        }
        chat_blocks.append(dropper_vars)

    for chunk in chunk_list(kandidaten_demote, 4):
        names_str = ", ".join(chunk)
        demote_vars = {
            "Sachlich": f"👇 Interne Maßnahme: {names_str}. Grund: über längere Zeit zu wenig Kriegsaktivität. Jetzt gilt eine neue Bewährungsphase. ⚔️",
            "Motivierend": f"👇 Bei {names_str} ziehen wir intern eine Stufe nach unten, damit wieder mehr Verlässlichkeit reinkommt. Jetzt zählt die nächste Phase. ⚔️",
            "Kurz & Knackig": f"👇 Interner Hinweis: {names_str} werden intern eine Stufe tiefer eingeordnet. ⚔️"
        }
        chat_blocks.append(demote_vars)

    for chunk in chunk_list(kandidaten_kick, 4):
        names_str = ", ".join(chunk)
        kick_vars = {
            "Sachlich": f"👋 Verabschiedung: {names_str}. Grund: über längere Zeit zu wenig Kriegsaktivität. Wir wünschen euch alles Gute! ✌️",
            "Motivierend": f"👋 Wir verabschieden {names_str} und wünschen alles Gute. Danke für die gemeinsame Zeit! ✌️",
            "Kurz & Knackig": f"👋 Verabschiedung: {names_str}. Alles Gute! ✌️"
        }
        chat_blocks.append(kick_vars)

    if not kandidaten_demote and not kandidaten_kick:
        nokick_vars = {
            "Sachlich": "🛡️ Info: Keine Kicks oder Degradierungen! Alle haben zuverlässig gekämpft oder sich fair abgemeldet. Starkes Team! 💪",
            "Motivierend": "🌟 Großartig! Niemand auf der Kick-Liste diese Woche. Danke für eure Disziplin und Zuverlässigkeit! 💪",
            "Kurz & Knackig": "🛡️ Alles sauber: Keine Kicks diese Woche! 💪"
        }
        chat_blocks.append(nokick_vars)

    total_msgs = len(chat_blocks)
    colors = CHAT_COLORS
    chat_boxes_html = ""

    for i, block_vars in enumerate(chat_blocks):
        color = colors[i % len(colors)]
        options_html = ""
        prefix = f"{i + 1}/{total_msgs} "
        for style_name, text_content in block_vars.items():
            final_text = enforce_chat_limit(text_content, prefix=prefix)
            safe_text = escape_for_html(final_text)
            options_html += f'<option value="{safe_text}">{esc(style_name)}</option>'

        # Auch der Vorgabetext muss escaped werden: er steht als Textknoten im <textarea>
        # und enthaelt Spielernamen (z. B. ">MRK<").
        default_text = escape_for_html(enforce_chat_limit(list(block_vars.values())[0], prefix=prefix))
        teil_label = t(f"Teil {i+1}/{total_msgs}", f"Part {i+1}/{total_msgs}")
        # aria-label ist ein Attribut – dort darf kein i18n-Markup stehen (siehe
        # uebersetzeAttribute im Seiten-Script), deshalb reiner Text per data-Attribut.
        select_de = esc(f"Tonfall für Teil {i+1}")
        select_en = esc(f"Tone for part {i+1}")

        chat_boxes_html += f"""
        <div style="margin-bottom: 15px;">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 5px;">
                <label for="chatbox_{i}" style="color: {color}; font-weight: bold; font-size: 0.9em;">💬 {teil_label}:</label>
                <select data-i18n-attr="aria-label" data-i18n-de="{select_de}" data-i18n-en="{select_en}" aria-label="{select_de}" onchange="document.getElementById('chatbox_{i}').value = this.value" style="background: rgba(30, 41, 59, 0.9); color: #cbd5e1; border: 1px solid rgba(255,255,255,0.2); border-radius: 4px; padding: 2px 6px; font-family: inherit; font-size: 0.85em; cursor: pointer;">
                    {options_html}
                </select>
            </div>
            <textarea id="chatbox_{i}" readonly style="width: 100%; height: 50px; background: rgba(0,0,0,0.4); color: #fff; border: 1px solid rgba(255,255,255,0.2); border-radius: 6px; padding: 8px; font-family: inherit; font-size: 0.95em; resize: none;">{default_text}</textarea>
            <button type="button" class="chat-copy-btn" data-target="chatbox_{i}" style="margin-top: 6px; background: rgba(56,189,248,0.15); color: #38bdf8; border: 1px solid rgba(56,189,248,0.35); border-radius: 6px; padding: 6px 12px; font-family: inherit; font-weight: 700; font-size: 0.85em; cursor: pointer;">📋 {t('Kopieren', 'Copy')}</button>
        </div>
        """

    # ── Massnahmen-Empfehlung (Gegenstueck zur Befoerderungsempfehlung) ────────
    # Bewusst NUR hier im verschluesselten Leitungsbereich: "➔ BEFÖRDERN" steht
    # oeffentlich an der Rolle, weil es ein Lob ist. Eine Verabschiedungs- oder
    # Degradierungsempfehlung ist das Gegenteil und faellt unter CLAUDE.md
    # Regel 15 - sie gehoert nicht neben den Namen auf eine oeffentliche Seite.
    #
    # Die Regel kommt aus app/verwarnung.py, damit Empfehlung und Wochenlauf
    # nicht wieder auseinanderlaufen: genau dieser Widerspruch stand bis
    # 12/2026 zwischen Batch (ab STRIKE_THRESHOLD) und commander_mode (ab
    # KICK_THRESHOLD, ohne jede Schutzregel).
    _faellig, _vorwarnung, _geschuetzt = [], [], []
    for _p in player_stats:
        _d = massnahmen_details(
            role=_p["raw_role"], score=_p["score"], strikes=_p.get("strikes", 0),
            is_urlaub=_p["is_urlaub"], score_bewertbar=_p["score_bewertbar"],
            wars_in_window=_p["wars_in_window"],
            decks=_p["deck_quote"]["decks"], moeglich=_p["deck_quote"]["moeglich"],
            qualitaet=_p.get("qualitaet", 0.0),
        )
        if _d["faellig"]:
            _faellig.append((_p, _d))
        elif _d["vorwarnung"]:
            _vorwarnung.append((_p, _d))
        elif _d["geschuetzt_durch"] and _d["abstand_zur_grenze"] < 0:
            # Nur wer ohne den Schutz tatsaechlich dran waere - sonst stuende
            # hier die halbe Urlaubsliste ohne jede Aussage.
            _geschuetzt.append((_p, _d))

    def _massnahme_label(art):
        if art == "degradierung":
            return t("Degradierung", "Demotion")
        if art == "rauswurf":
            return t("Verabschiedung", "Farewell")
        return t("keine", "none")

    def _zeile_faellig(eintrag):
        _p, _d = eintrag
        _fehlt = _d["fehlende_decks"]
        _decks = (f" – {_fehlt} {t('Decks fehlen bis zur Grenze', 'decks short of the line')}"
                  if _fehlt else "")
        _warn = f" · {_d['strikes']}× {t('verwarnt', 'warned')}" if _d["strikes"] else ""
        return (f"<li><b>{esc(_p['name'])}</b> ({_p['role_de']}) – "
                f"Score {_d['score']} "
                f"({abs(_d['abstand_zur_grenze'])} {t('unter', 'below')} {_d['grenze']})"
                f"{_decks}{_warn} → <b>{_massnahme_label(_d['massnahme'])}</b></li>")

    def _zeile_vorwarnung(eintrag):
        _p, _d = eintrag
        return (f"<li><b>{esc(_p['name'])}</b> – Score {_d['score']}, "
                f"{t('nur', 'only')} {_d['abstand_zur_grenze']} "
                f"{t('über der Grenze', 'above the line')} {_d['grenze']} → "
                f"{t('ansprechen, bevor es greift', 'talk to them before it bites')} "
                f"({_massnahme_label(_d['folge_bei_massnahme'])})</li>")

    def _zeile_geschuetzt(eintrag):
        _p, _d = eintrag
        return (f"<li><b>{esc(_p['name'])}</b> – Score {_d['score']}, "
                f"{t('wäre', 'would be')} {_massnahme_label(_d['folge_bei_massnahme'])} – "
                f"{t('geschützt durch', 'protected by')} "
                f"{esc(', '.join(_d['geschuetzt_durch']))}</li>")

    _mass_abschnitte = ""
    for _titel, _farbe, _liste, _zeile in (
        (f"⚠️ {t('Jetzt fällig', 'Due now')}", "#ef4444", _faellig, _zeile_faellig),
        (f"👀 {t('Knapp über der Grenze', 'Just above the line')}", "#fbbf24", _vorwarnung, _zeile_vorwarnung),
        (f"🛡️ {t('Geschützt – keine Maßnahme', 'Protected – no measure')}", "#38bdf8", _geschuetzt, _zeile_geschuetzt),
    ):
        if not _liste:
            continue
        _sortiert = sorted(_liste, key=lambda e: e[1]["score"])
        _mass_abschnitte += (
            f"<p style='margin:0 0 4px; color:{_farbe}; font-weight:700;'>"
            f"{_titel} ({len(_sortiert)})</p><ul style='margin:0 0 12px;'>"
            + "".join(_zeile(_e) for _e in _sortiert) + "</ul>")
    if not _mass_abschnitte:
        _mass_abschnitte = (f"<ul><li>{t('Niemand in der Nähe einer Maßnahme', 'Nobody near a measure')}"
                            f" 🎉</li></ul>")

    _karenz_an, _karenz_bis = karenzzeit_aktiv()
    _karenz_hinweis = (
        f"<p style='margin:8px 0 0; color:#38bdf8; font-size:0.85em;'>🕊️ "
        f"{t(f'Karenzzeit bis {_karenz_bis}: Bewertung wird angezeigt, aber keine Maßnahme ausgeführt.', f'Grace period until {_karenz_bis}: ratings are shown, but no measure is applied.')}"
        f"</p>") if _karenz_an else ""

    massnahmen_card_html = f"""
        <div class="card massnahmen" style="width: 100%; flex: 100%; margin-bottom: 20px; border-left: 4px solid #ef4444;">
            <h3>⚖️ {t('Maßnahmen-Empfehlung', 'Measure Recommendation')}</h3>
            <p style="font-size: 0.85em; color: #cbd5e1; margin-top: 0;">
                {t(f'Dieselbe Regel, die der Wochenlauf anwendet (Grenze {STRIKE_THRESHOLD}). Ältester und höher werden degradiert, Mitglieder verabschiedet.', f'The same rule the weekly run applies (line {STRIKE_THRESHOLD}). Elders and above are demoted, members are let go.')}
            </p>
            {_mass_abschnitte}
            {_karenz_hinweis}
        </div>
    """

    # ── Leitungs-Bereich zusammenbauen und verschluesseln ───────────────────────
    # Alles hier drin (Spenden-Auffaelligkeiten mit Namen, Chat- und Abschiedstexte)
    # darf NICHT im Klartext in die oeffentliche index.html: das Repo ist oeffentlich
    # und der Cron committet die Datei. Der Block wird verschluesselt eingebettet und
    # erst nach Passworteingabe im Browser entschluesselt.
    admin_inner_html = f"""
        {massnahmen_card_html}
        <div class="card leecher" style="width: 100%; flex: 100%; margin-bottom: 20px;">
            <h3>📦 {t('Spenden auffällig', 'Notable Donations')}</h3>
            <ul>{top_leecher_html}</ul>
        </div>
        <div class="card messenger">
            <h3 style="color: #f1c40f; margin-bottom: 10px;">🎮 {t('Chat-Hilfe', 'Chat Helper')} ({total_msgs}-{t('Teiler', 'parts')})</h3>
            <p style="font-size: 0.9em; color: #cbd5e1; margin-top: 0; margin-bottom: 15px;">{t('Wähle den passenden Tonfall und kopiere dann die', 'Pick the matching tone, then copy the')} {total_msgs} {t('Texte nacheinander in den Chat.', 'texts one by one into the chat.')}</p>
            {chat_boxes_html}
        </div>
    """

    admin_blob = encrypt_admin_block(admin_inner_html, ADMIN_PASSPHRASE)
    if admin_blob is None:
        print("⚠️ ADMIN_PASSPHRASE nicht gesetzt – Leitungs-Bereich wird weggelassen "
              "(niemals unverschlüsselt ausliefern!).")
        admin_blob_json = "null"
    else:
        admin_blob_json = json.dumps(admin_blob, ensure_ascii=False).replace("</", "<\\/")
        print(f"🔒 Leitungs-Bereich verschlüsselt eingebettet "
              f"({len(admin_blob['data'])} Zeichen Chiffretext).")

    deck_html = ""
    deck_sections = build_deck_sections(top_decks_data)
    has_any_decks = any(section["decks"] for section in deck_sections)

    if not has_any_decks:
        deck_html = f"<div class='info-box' style='border-left-color: #64748b;'><p style='margin: 0;'><b>Noch nicht genug Daten gesammelt.</b><br>Das System wertet Kriegs-Decks aus den letzten {DECK_LOOKBACK_DAYS} Tagen aus. Schau in ein paar Tagen wieder vorbei, dann füllen sich hier Meta-, solide und einsteigerfreundliche Decks.</p></div>"
    else:
        for section in deck_sections:
            if not section["decks"]:
                continue

            section_cards_html = ""
            for idx, d in enumerate(section["decks"], start=1):
                players_str = ", ".join(d["players"][:3]) + ("..." if len(d["players"]) > 3 else "")
                api_names = sorted([
                    unicodedata.normalize("NFKD", c["name"]).encode("ascii", "ignore").decode().lower().replace(".", "").replace("'", "").replace(" ", "-")
                    for c in d["cards"]
                ])
                royaleapi_link = f"https://royaleapi.com/decks/stats/{','.join(api_names)}"

                images_html = "".join([
                    # Groesse kommt aus .deck-images img – inline stand hier nur die
                    # Breite, was die Karten verzerrt hat. width/height bleiben als
                    # Attribut erhalten: Sie reservieren den Platz schon vor dem CSS.
                    f"<img src=\"{esc(c['icon'])}\" loading='lazy' decoding='async' width='300' height='360' alt=\"{esc(c['name'])}\" title=\"{esc(c['name'])}\">"
                    for c in d["cards"]
                ])

                section_cards_html += f"""
                <div class="deck-card">
                    <div class="archetype-badge">{d['archetype']}</div>
                    <div class="deck-header">
                        <h3 style="margin: 0; color: #f97316; font-size: 1.1em; font-weight: 800;">{section['title']} #{idx}</h3>
                        <span class="winrate">🔥 {d['winrate']}% {t('aus', 'from')} {d['total_matches']} {t('Spielen', 'games')}</span>
                    </div>
                    <div class="deck-images">
                        {images_html}
                    </div>
                    <p style="font-size: 0.85em; color: #94a3b8; margin: 10px 0;">{d['wins']} {t('Siege', 'wins')} / {d['losses']} {t('Niederlagen', 'losses')}<br><span style="color:#e2e8f0; font-weight:bold;">{t('Oft gewonnen von:', 'Often won by:')} {players_str}</span></p>
                    <div style="margin-top: auto; display: flex; flex-direction: column; gap: 8px;">
                        <a href="{royaleapi_link}" class="copy-btn" style="background: #38bdf8; color: #0f172a;" target="_blank">🔗 {t('Auf RoyaleAPI öffnen & kopieren', 'Open & copy on RoyaleAPI')}</a>
                    </div>
                </div>
                """

            deck_html += f"""
            <div style="margin-bottom: 30px;">
                <h3 style="color: #f8fafc; margin-bottom: 8px; font-size: 1.3em;">{section['title']}</h3>
                <p style="color: #94a3b8; margin-top: 0; margin-bottom: 18px; font-size: 0.95em;">{section['description']}</p>
                <div class="deck-slider">
                    {section_cards_html}
                </div>
            </div>
            """


    # (Slug, Anzeigename). Der Slug ist sprachunabhaengig und landet als data-tier
    # am Block – die Filterknoepfe im Browser koennen sich sonst an nichts festhalten,
    # weil der Anzeigename i18n-Markup enthaelt und beim Umschalten wechselt.
    tiers = [
        ("sehr-stark",   t("Sehr stark", "Very Strong")),
        ("solide-basis", t("Solide Basis", "Solid Base")),
        ("mehr-drin",    t("Mehr drin", "Underperforming")),
        ("ausbaufaehig", t("Ausbaufaehig", "Room to Grow")),
        ("noch-nicht-bewertbar", "⏳ " + t("Noch nicht bewertbar", "Not yet rated")),
        ("urlaub",       "🏖️ " + t("Abgemeldet / Im Urlaub (Pausiert)", "Logged Off / On Vacation (Paused)")),
    ]

    table_html = ""
    for tier_slug, tier_name in tiers:
        players_in_tier = sorted(
            [p for p in player_stats if p["tier"] == tier_name],
            key=lambda x: (x["teilnahme_int"], x["fame_per_deck"], x["war_points_total"]),
            reverse=True
        )
        if players_in_tier:
            table_html += f"<div class='tier-section' data-tier='{tier_slug}' data-anzahl='{len(players_in_tier)}'>"
            table_html += f"<div class='tier-title'>{tier_name}</div>"
            table_html += """<table>
                <thead>
                <tr>
                    <th><span class="i18n-de">Spieler</span><span class="i18n-en">Player</span></th>
                    <th><span class="i18n-de">Check</span><span class="i18n-en">Check</span></th>
                    <th><span class="i18n-de">Status</span><span class="i18n-en">Status</span></th>
                    <th><span class="i18n-de">Dabei</span><span class="i18n-en">Present</span></th>
                    <th><span class="i18n-de">Deck-Nutzung</span><span class="i18n-en">Deck Usage</span></th>
                    <th><span class="i18n-de">Ø Fame/Deck</span><span class="i18n-en">Avg Fame/Deck</span></th>
                    <th><span class="i18n-de">Fame gesamt</span><span class="i18n-en">Total Fame</span></th>
                    <th><span class="i18n-de">Trend</span><span class="i18n-en">Trend</span></th>
                    <th>🃏 <span class="i18n-de">Spenden</span><span class="i18n-en">Donations</span></th>
                </tr>
                </thead>
                <tbody>"""

            for p in players_in_tier:
                # Bewusst keine 📦/💤-Markierung mehr neben dem Namen: das hat einzelne
                # Mitglieder oeffentlich als "Spenden auffällig" ausgewiesen. Die nackten
                # Spendenzahlen bleiben sichtbar, die Bewertung sieht nur die Clanleitung
                # im Admin-Bereich hinter dem 📊-Button.
                _spenden_tip = t(
                    f"Gespendet: {p['donations']} | Empfangen: {p['donations_received']}",
                    f"Donated: {p['donations']} | Received: {p['donations_received']}"
                )
                spenden_block = f"<span class='custom-tooltip dotted'>{p['donations']}<span class='tooltip-text'>{_spenden_tip}</span></span>"

                # Boot-Angriff-Badge
                boat_badge = ""
                if p.get("boat_attacks", 0) > 0:
                    _boat_tip = t(f"Boot-Angriffe: {p['boat_attacks']}", f"Boat attacks: {p['boat_attacks']}")
                    boat_badge = f" <span class='custom-tooltip' style='font-size: 0.9em;'>⛵<span class='tooltip-text'>{_boat_tip}</span></span>"

                # Spieler-Profil-Tooltip
                profile_tooltip = ""
                if p.get("win_rate", 0) > 0 or p.get("best_trophies", 0) > 0:
                    tt_parts = []
                    if p.get("exp_level", 0) > 0:
                        tt_parts.append(t(f"Level: {p['exp_level']}", f"Level: {p['exp_level']}"))
                    if p.get("best_trophies", 0) > 0:
                        tt_parts.append(t(f"Best: {p['best_trophies']} 🏆", f"Best: {p['best_trophies']} 🏆"))
                    if p.get("win_rate", 0) > 0:
                        tt_parts.append(t(f"Winrate: {p['win_rate']}%", f"Win rate: {p['win_rate']}%"))
                    if p.get("challenge_max_wins", 0) > 0:
                        tt_parts.append(t(f"Challenge-Max: {p['challenge_max_wins']}", f"Challenge max: {p['challenge_max_wins']}"))
                    if p.get("war_day_wins", 0) > 0:
                        tt_parts.append(t(f"Kriegssiege: {p['war_day_wins']}", f"War day wins: {p['war_day_wins']}"))
                    if p.get("favourite_card"):
                        _fav = esc(p["favourite_card"])
                        tt_parts.append(t(f"Lieblingskarte: {_fav}", f"Favorite card: {_fav}"))
                    if tt_parts:
                        profile_tooltip = f" <span class='custom-tooltip' style='font-size: 0.85em; cursor: help;'>ℹ️<span class='tooltip-text'>{'<br>'.join(tt_parts)}</span></span>"

                name_cell = f"{esc(p['name'])}{p['welpenschutz_badge']}{p['streak_badge']}{boat_badge}{profile_tooltip}"

                # Dabei-Farbe: grün wenn volle Teilnahme, gelb wenn ok, rot wenn wenig
                dabei_wars  = p["teilnahme_int"]
                dabei_total = p["wars_in_window"]
                dabei_rate  = (dabei_wars / dabei_total) if dabei_total > 0 else 0
                dabei_color = "#10b981" if dabei_rate >= 0.8 else "#fbbf24" if dabei_rate >= 0.5 else "#ef4444"
                if p["is_welpenschutz"]:
                    dabei_color = "#60a5fa"

                # Ø Fame/Deck Farbe
                fpd = p["fame_per_deck"]
                # Spieler-Skala, dieselbe wie die Verteilungsampel unter der Tabelle.
                # Vorher BADGE_STARK_FAME (185) hier und 162 dort: 162-184 Punkte
                # ergaben eine gelbe Zelle und direkt darunter einen gruenen Punkt.
                # Der Rueckfall ".get(..., 162)" bestritt obendrein die Konstante.
                fpd_color = ("#10b981" if fpd >= QUALITAET_SPIELER_GUT
                             else "#fbbf24" if fpd >= QUALITAET_SPIELER_SOLIDE
                             else "#ef4444")

                # Fame gesamt formatiert
                fame_total = p.get("war_points_total", 0)
                fame_total_str = f"{fame_total:,}".replace(",", ".")

                # Deck-Nutzung: gespielt / maximum | Farbe: >=90%=grün, >=70%=gelb, sonst rot
                deck_vollst = p.get("deck_vollstaendigkeit", 0.0)
                max_decks = p.get("max_moegliche_decks", 0)
                total_decks_played = p.get("total_decks", 0)
                deck_color = ("#10b981" if deck_vollst >= DECK_QUOTE_GUT
                              else "#fbbf24" if deck_vollst >= DECK_QUOTE_SOLIDE
                              else "#ef4444")
                deck_label = "Decksets" if max_decks > 0 else "-"

                table_html += (
                    # data-name traegt den reinen Spielernamen fuer die Suche. Ueber den
                    # Zellinhalt zu suchen waere falsch: dort stecken auch Tooltip-Texte
                    # ("Level: 69", "Best: 14000"), man wuerde also Unsinn mitfinden.
                    # data-offen markiert Spieler mit dauerhaft unvollstaendigen Decks.
                    # Bewusst am <tr> und nicht am Tier-Block: Die Auffaelligkeit geht
                    # quer durch alle Stufen – auch ein "Sehr stark" kann Decks liegen
                    # lassen. Ein eigener Abschnitt wuerde die Score-Reihenfolge zerreissen.
                    f"<tr class='player-row' tabindex='0' role='button' aria-expanded='false' "
                    f"data-offen=\"{'1' if p.get('deck_quote', {}).get('auffaellig') else '0'}\" "
                    f"data-tag=\"{esc(p['tag'])}\" data-name=\"{esc(p['name'])}\">"
                    f"<td class='name-col'><span class='name-inline'>{name_cell}</span></td>"
                    f"<td>{p['focus_badge']}</td>"
                    f"<td>{p['status']}</td>"
                    f"<td style='white-space:nowrap;'>"
                    f"<span style='font-weight:800; color:{dabei_color};'>{dabei_wars}/{dabei_total}</span>"
                    f"<br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Kriege aktiv</span><span class='i18n-en'>Wars active</span></span>"
                    f"</td>"
                    f"<td style='white-space:nowrap;'>"
                    f"<span style='font-weight:800; color:{deck_color};'>{total_decks_played}/{max_decks}</span>{p.get('quote_warnung', '')}"
                    f"<br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>Decks gespielt</span><span class='i18n-en'>Decks played</span></span>"
                    f"</td>"
                    f"<td style='white-space:nowrap;'>"
                    f"<span class='custom-tooltip dotted' style='font-weight:800; color:{fpd_color};'>{fpd}"
                    f"<span class='tooltip-text'>{p.get('fame_tip', '')}</span></span>{p['leecher_warnung']}"
                    f"<br><span style='font-size:0.75em; color:#64748b;'>{t(_fame_zeitraum_de, _fame_zeitraum_en)}</span>"
                    f"</td>"
                    f"<td style='white-space:nowrap;'>"
                    f"<span style='font-weight:700; color:#c4b5fd;'>{fame_total_str}</span>"
                    f"<br><span style='font-size:0.75em; color:#64748b;'><span class='i18n-de'>30 Tage</span><span class='i18n-en'>30 days</span></span>"
                    f"</td>"
                    f"<td class='trend-cell'>{p['trend_str']}</td>"
                    f"<td style='color:#38bdf8; font-weight:bold;'>{spenden_block}</td>"
                    f"</tr>"
                )

            table_html += "</tbody></table></div>"

    # Verwarnungen von Spielern aufraeumen, die nicht mehr im Clan sind. Der Schluessel ist
    # inzwischen der Tag; alte Namensschluessel werden ueber aktive_namen_set mit abgedeckt,
    # damit beim Umstieg nichts stehen bleibt.
    aktive_tags_set = {normalize_player_tag(tg) for tg in df_active["player_tag"].tolist()}
    keys_to_delete = [
        k for k in strikes.keys()
        if k not in aktive_tags_set and k not in aktive_namen_set
    ]
    for k in keys_to_delete:
        del strikes[k]

    impressum_html, datenschutz_html = build_legal_pages()

    # ── Clan-Steckbrief (clan_overview_html) ──
    clan_overview_html = ""
    if clan_overview:
        co = clan_overview

        # Ranking-Trend berechnen
        local_rank = co.get("local_rank")
        prev_rank_data = records.get("clan_war_rank", {})
        prev_rank = prev_rank_data.get("rank")
        rank_html = ""
        if local_rank:
            rank_trend = ""
            if prev_rank and prev_rank > 0:
                rank_delta = prev_rank - local_rank  # positiv = aufgestiegen
                if rank_delta > 0:
                    rank_trend = f"<div style='color: #10b981; font-size: 0.8em;'>↑ +{rank_delta} {t('Plätze', 'places')}</div>"
                elif rank_delta < 0:
                    rank_trend = f"<div style='color: #ef4444; font-size: 0.8em;'>↓ {rank_delta} {t('Plätze', 'places')}</div>"
                else:
                    rank_trend = f"<div style='color: #94a3b8; font-size: 0.8em;'>→ {t('unverändert', 'unchanged')}</div>"
            rank_html = f"""
                <div style="text-align: center;">
                    <div style="font-size: 1.6em; font-weight: 800; color: #c084fc;">#{local_rank}</div>
                    <div style="color: #94a3b8; font-size: 0.85em;">🏅 {t('Rang (DE)', 'Rank (DE)')}</div>
                    {rank_trend}
                </div>"""

        # Liga-Anzeige
        league_name = co.get("war_league_name", "")
        league_html = ""
        if league_name:
            league_html = f"""
                <div style="text-align: center;">
                    <div style="font-size: 1.2em; font-weight: 700; color: #fbbf24;">{league_name}</div>
                    <div style="color: #94a3b8; font-size: 0.85em;">Kriegsliga</div>
                </div>"""

        # Ranking beim Weekly Run speichern
        if is_weekly_run and local_rank:
            records["clan_war_rank"] = {"rank": local_rank, "trophies": co.get("clan_war_trophies", 0)}

        clan_overview_html = f"""
        <div class="info-box" style="border-left-color: #c084fc; background: rgba(192, 132, 252, 0.08); margin-bottom: 25px; padding: 20px 25px;">
            <h3 style="margin-top: 0; color: #c084fc; margin-bottom: 15px; font-size: 1.2em;">🏰 {t('Clan-Steckbrief', 'Clan Profile')}</h3>
            <div style="display: grid; grid-template-columns: repeat({'4' if local_rank else '3'}, 1fr); gap: 12px;">
                <div style="text-align: center;">
                    <div style="font-size: 1.6em; font-weight: 800; color: #f97316;">{co.get('clan_war_trophies', 0)}</div>
                    <div style="color: #94a3b8; font-size: 0.85em;">{t('Kriegstrophäen', 'War Trophies')}</div>
                </div>
                <div style="text-align: center;">
                    <div style="font-size: 1.6em; font-weight: 800; color: #38bdf8;">{co.get('donations_per_week', 0)}</div>
                    <div style="color: #94a3b8; font-size: 0.85em;">{t('Spenden/Woche', 'Donations/week')}</div>
                </div>
                <div style="text-align: center;">
                    <div style="font-size: 1.6em; font-weight: 800; color: #10b981;">{co.get('member_count', 0)}/50</div>
                    <div style="color: #94a3b8; font-size: 0.85em;">{t('Mitglieder', 'Members')}</div>
                </div>
                {rank_html}
            </div>
            <div style="margin-top: 12px; display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px;">
                <div style="text-align: center;">
                    <div style="font-size: 1.2em; font-weight: 700; color: #e2e8f0;">{co.get('clan_score', 0)}</div>
                    <div style="color: #94a3b8; font-size: 0.85em;">{t('Clan-Score', 'Clan Score')}</div>
                </div>
                <div style="text-align: center;">
                    <div style="font-size: 1.2em; font-weight: 700; color: #e2e8f0;">{co.get('required_trophies', 0)} 🏆</div>
                    <div style="color: #94a3b8; font-size: 0.85em;">{t('Min. Trophäen', 'Min. Trophies')}</div>
                </div>
                {league_html}
            </div>
        </div>
        """

    # ── Konsequenzen sichtbar machen (Zahlen, keine Namen) ─────────────────────
    # Die engagierten Mitglieder erleben sonst nie, dass ueberhaupt etwas passiert –
    # das ist ein haeufiger Grund, warum gute Spieler still den Clan verlassen.
    # Bewusst nur Zahlen: Namen gehoeren in den Leitungsbereich, nicht auf die
    # oeffentliche Seite (dieselbe Linie wie bei den Spenden-Auffaelligkeiten).
    # ── Erklaertext zur Score-Formel ──────────────────────────────────────────
    # Die Gewichte kommen aus config.py und werden NICHT noch einmal in den Text
    # geschrieben. Vorher stand "50% Deck-Nutzung, 30% Anwesenheit, 20% Kampf-
    # qualitaet" fest im Template. Nach der Umstellung auf SCORE_MODELL_ERFUELLUNG
    # am 22.09.2026 erklaerte die Regelseite dadurch fast drei Monate lang eine
    # Formel, die es nicht mehr gab - gerechnet wurde laengst anders.
    if SCORE_MODELL_ERFUELLUNG:
        score_gewichte_kurz = t(
            f"{SCORE_GEWICHT_ERFUELLUNG}% Erfüllung, {SCORE_GEWICHT_QUALITAET}% Kampfqualität",
            f"{SCORE_GEWICHT_ERFUELLUNG}% fulfilment, {SCORE_GEWICHT_QUALITAET}% battle quality",
        )
        score_erklaerung = t(
            f"Im Hintergrund läuft ein gewichtetes Bewertungs-System aus zwei Faktoren: "
            f"<b>{SCORE_GEWICHT_ERFUELLUNG}% Erfüllung</b> (wie viele deiner möglichen Decks hast du gespielt? "
            f"Ein ausgelassener Krieg zählt als 0 von 16) und "
            f"<b>{SCORE_GEWICHT_QUALITAET}% Qualität</b> (wie viele Punkte pro Deck?). "
            f"Die Anwesenheit steckt in der Erfüllung und wird nicht extra belohnt – "
            f"wer immer auftaucht, aber kaum spielt, kommt damit nicht mehr durch. "
            f"Dieser Score ist die Grundlage für Verwarnungen. Für eine Beförderung "
            f"zählt etwas anderes: mindestens {PROMOTION_FAME_MIN} Fame im <b>laufenden</b> "
f"Krieg und keine offene Verwarnung.",
            f"Behind the scenes a weighted scoring system runs on two factors: "
            f"<b>{SCORE_GEWICHT_ERFUELLUNG}% fulfilment</b> (how many of your possible decks did you play? "
            f"A war you sat out counts as 0 out of 16) and "
            f"<b>{SCORE_GEWICHT_QUALITAET}% quality</b> (how many points per deck?). "
            f"Attendance is part of fulfilment and is no longer rewarded separately – "
            f"showing up without playing is not enough any more. "
            f"This score is the basis for warnings. A promotion depends on something "
            f"else: at least {PROMOTION_FAME_MIN} fame in the <b>running</b> war and no "
f"open warning.",
        )
    else:
        _rest = max(0, 100 - SCORE_GEWICHT_QUALITAET)
        score_gewichte_kurz = t(
            f"{_rest}% Deck-Nutzung und Anwesenheit, {SCORE_GEWICHT_QUALITAET}% Kampfqualität",
            f"{_rest}% deck usage and attendance, {SCORE_GEWICHT_QUALITAET}% battle quality",
        )
        score_erklaerung = t(
            f"Im Hintergrund läuft ein gewichtetes Bewertungs-System: "
            f"<b>{_rest}% Deck-Nutzung und Anwesenheit</b> und "
            f"<b>{SCORE_GEWICHT_QUALITAET}% Qualität</b> (wie viele Punkte pro Deck?). "
            f"Dieser Score ist die Grundlage für Verwarnungen. Für eine Beförderung "
            f"zählt etwas anderes: mindestens {PROMOTION_FAME_MIN} Fame im <b>laufenden</b> "
f"Krieg und keine offene Verwarnung.",
            f"Behind the scenes a weighted scoring system runs: "
            f"<b>{_rest}% deck usage and attendance</b> and "
            f"<b>{SCORE_GEWICHT_QUALITAET}% quality</b> (how many points per deck?). "
            f"This score is the basis for warnings. A promotion depends on something "
            f"else: at least {PROMOTION_FAME_MIN} fame in the <b>running</b> war and no "
f"open warning.",
        )

    # Der Abschnitt "Deck-Nutzung" nannte beides von Hand: den Anteil am Score
    # ("50% des Scores") und die Formel fuer den Nenner ("Kriege, in denen du
    # dabei warst x 16"). Beides war nach der Umstellung falsch - der Anteil,
    # weil er aus dem alten Modell stammte, die Formel, weil seitdem gegen die
    # Kriege IM CLAN gerechnet wird. Ein voll gespielter und ein verpasster
    # Krieg ergeben dadurch 16/32, nicht 16/16. Beide Saetze kommen jetzt aus
    # config.py beziehungsweise beschreiben die Rechnung, die wirklich laeuft.
    _deck_anteil = SCORE_GEWICHT_ERFUELLUNG if SCORE_MODELL_ERFUELLUNG else SCORE_ALT_GEWICHT_DECKS
    deck_anteil_satz = t(
        f"({_deck_anteil}% des Scores).",
        f"({_deck_anteil}% of the score).",
    )
    if SCORE_MODELL_ERFUELLUNG:
        deck_nenner_satz = t(
            "Y = Anzahl der <b>gewerteten</b> Kriege × 16 (= 4 Decks pro Tag × 4 Kriegstage). "
            "Gewertet ist ein Krieg, wenn du schon beim Start im Clan warst. "
            "Ein komplett ausgelassener Krieg bleibt dabei im Nenner und zählt als "
            "0 von 16 – er fällt nicht heraus. Nicht mitgezählt werden Kriege vor "
            "deinem Beitritt und der Krieg, in dem du beigetreten bist: Dort konntest "
            "du gar nicht alle 16 Decks spielen. Dasselbe gilt nach einer Pause.",
            "Y = number of <b>countable</b> wars × 16 (= 4 decks per day × 4 war days). "
            "A war counts once you were already in the clan when it started. "
            "A war you sat out completely stays in the denominator and counts as "
            "0 out of 16 – it is not dropped. Not counted are wars before you joined "
            "and the war you joined during: you could not have played all 16 decks "
            "there. The same applies after a break.",
        )
    else:
        deck_nenner_satz = t(
            "Y = Anzahl der Kriege, in denen du dabei warst × 16 "
            "(= 4 Decks pro Tag × 4 Kriegstage).",
            "Y = number of wars you participated in × 16 "
            "(= 4 decks per day × 4 war days).",
        )

    konsequenzen_html = ""
    if ZEIGE_KONSEQUENZEN_BLOCK:
        _demoted = len(strikes_data.get("demoted_this_week", []))
        _kicked = len(strikes_data.get("kicked_this_week", []))
        _hinweise = sum(1 for v in strikes.values() if isinstance(v, int) and v > 0)
        _passiert = _demoted + _kicked + _hinweise

        if karenz_aktiv:
            # Waehrend der Karenzzeit ist "keine Maßnahmen" kein Lob, sondern eine
            # Ansage: Die Bewertung gilt schon, die Konsequenzen noch nicht.
            _inhalt = (
                f"<p style='margin:0 0 8px 0;'><b>{t('Neue Bewertung aktiv – Schonfrist bis', 'New scoring active – grace period until')} {karenz_bis}.</b></p>"
                f"<p style='margin:0; color:#cbd5e1;'>"
                f"{t('Die Kriege zählen jetzt anders: Ein ausgelassener Krieg senkt deine Deck-Quote, statt wie bisher aus der Rechnung zu fallen. Bis zum Stichtag gibt es dafür keine Verwarnungen, Degradierungen oder Ausschlüsse – schau dir deinen neuen Wert in Ruhe an.', 'Wars now count differently: a war you sat out lowers your deck rate instead of dropping out of the calculation as before. Until the deadline there are no warnings, demotions or removals – take your time to look at your new value.')}"
                f"</p>"
            )
        elif _passiert == 0:
            _inhalt = (
                f"<p style='margin:0; color:#94a3b8;'>"
                f"{t('Diese Woche waren keine Maßnahmen nötig – alle sind im Rahmen geblieben. 👍', 'No action was needed this week – everyone stayed on track. 👍')}"
                f"</p>"
            )
        else:
            _teile = []
            if _hinweise:
                _teile.append(f"<li><b>{_hinweise}</b> {t('interner Hinweis wegen zu wenig Kriegsaktivität', 'internal flag for low war activity') if _hinweise == 1 else t('interne Hinweise wegen zu wenig Kriegsaktivität', 'internal flags for low war activity')}</li>")
            if _demoted:
                _teile.append(f"<li><b>{_demoted}</b> {t('Degradierung als Bewährungschance', 'demotion as a probation chance') if _demoted == 1 else t('Degradierungen als Bewährungschance', 'demotions as probation chances')}</li>")
            if _kicked:
                _teile.append(f"<li><b>{_kicked}</b> {t('Verabschiedung aus dem Clan', 'departure from the clan') if _kicked == 1 else t('Verabschiedungen aus dem Clan', 'departures from the clan')}</li>")
            _inhalt = "<ul style='margin:0; padding-left:20px;'>" + "".join(_teile) + "</ul>"

        _k_farbe = "#38bdf8" if karenz_aktiv else "#f97316"
        _k_bg = "rgba(56, 189, 248, 0.08)" if karenz_aktiv else "rgba(249, 115, 22, 0.08)"
        _k_titel = (f"🕊️ {t('Umstellung der Bewertung', 'Scoring change')}" if karenz_aktiv
                    else f"⚖️ {t('Was diese Woche passiert ist', 'What happened this week')}")
        konsequenzen_html = f"""
        <div class='info-box' style='border-left-color: {_k_farbe}; background: {_k_bg}; margin-bottom: 25px;'>
            <h3 style='margin-top:0; color:{_k_farbe}; margin-bottom:10px;'>{_k_titel}</h3>
            {_inhalt}
            <p style='margin:10px 0 0 0; font-size:0.85em; color:#64748b;'>
                {'' if karenz_aktiv else t('Bewusst ohne Namen – wer betroffen ist, erfährt es persönlich von der Clanleitung.', 'Deliberately without names – anyone affected hears it personally from the clan leadership.')}
            </p>
        </div>
        """

    # ── Anerkennung: alle, die vollständig liefern ─────────────────────────────
    # Das System ist sonst fast nur auf Fehlersuche ausgerichtet. Bewusst KEINE
    # Top-3-Liste, sondern jede und jeder, der die Erwartung erfuellt – damit
    # Anerkennung nicht auf drei Plaetze begrenzt ist.
    leistungstraeger_html = ""
    if ZEIGE_LEISTUNGSTRAEGER:
        _traeger = [
            p for p in aktive_spieler
            if p.get("max_moegliche_decks", 0) > 0
            and (p.get("total_decks", 0) / p["max_moegliche_decks"]) >= LEISTUNGSTRAEGER_QUOTE
            and not p.get("is_welpenschutz")
        ]
        _traeger.sort(key=lambda x: (-(x["total_decks"] / x["max_moegliche_decks"]), x["name"].lower()))
        if _traeger:
            _namen = " · ".join(f"<b>{esc(p['name'])}</b>" for p in _traeger)
            _anteil = len(_traeger) / len(aktive_spieler) if aktive_spieler else 0
            leistungstraeger_html = f"""
        <div class='info-box' style='border-left-color: #10b981; background: rgba(16, 185, 129, 0.08); margin-bottom: 25px;'>
            <h3 style='margin-top:0; color:#10b981; margin-bottom:10px;'>🏅 {t('Leistungsträger', 'Backbone of the clan')}
                <span style='font-size:0.75em; font-weight:normal; opacity:0.85;'>({len(_traeger)} {t('von', 'of')} {len(aktive_spieler)}, {_anteil:.0%})</span></h3>
            <p style='margin:0 0 8px 0; font-size:0.95em;'>{t('Diese Mitglieder haben mindestens', 'These members played at least')} <b>{LEISTUNGSTRAEGER_QUOTE:.0%}</b> {t('ihrer möglichen Decks gespielt. Sie tragen den Clan – danke dafür!', 'of their possible decks. They carry the clan – thank you!')}</p>
            <p style='margin:0; line-height:1.9;'>{_namen}</p>
        </div>
            """

    # ── Beitritts-Hinweis für Interessenten ──
    # Erstes Ziel der Seite: Interessenten sollen sofort sehen, wie sie zu uns finden
    # und was von ihnen erwartet wird – ohne dafür die Regelseite durchlesen zu müssen.
    _co_join = clan_overview or {}
    _min_trophies = _co_join.get("required_trophies", 0)
    _min_trophies_line = (
        f"<li>{t('Mindest-Trophäen', 'Minimum trophies')}: <b>{_min_trophies}</b> 🏆</li>"
        if _min_trophies else ""
    )
    # Konkrete Zahl statt vager Formulierung: "verlässlich spielen" laesst offen,
    # ob 12 von 16 reichen. Wer die Erwartung vorher kennt, tritt entweder passend
    # bei oder gar nicht – das ist fairer als eine Korrektur Wochen spaeter.
    erwartung_zeile = ""
    if ZEIGE_ERWARTUNG_BEITRITT:
        _schnitt = ""
        if aktive_spieler:
            _q = [p["total_decks"] / p["max_moegliche_decks"]
                  for p in aktive_spieler if p.get("max_moegliche_decks", 0) > 0]
            if _q:
                _schnitt = t(
                    f" Unser Clan-Schnitt liegt aktuell bei {sum(_q)/len(_q)*16:.0f} von 16.",
                    f" Our clan average is currently {sum(_q)/len(_q)*16:.0f} out of 16."
                )
        erwartung_zeile = (
            f"<li>{t('Konkret heißt das im Schnitt', 'Concretely that means on average')} "
            f"<b>{ERWARTUNG_DECKS_PRO_KRIEG} {t('von 16 Decks pro Krieg', 'of 16 decks per war')}</b>. "
            f"{t('Wer dauerhaft deutlich darunter bleibt, wird von der Clanleitung angesprochen.', 'Anyone consistently well below that is approached by the clan leadership.')}"
            f"{_schnitt}</li>"
        )

    _clan_tag_readable = CLAN_TAG.replace("%23", "#")
    join_cta_html = f"""
        <div class="info-box" style="border-left-color: #10b981; background: rgba(16, 185, 129, 0.10); margin-bottom: 30px;">
            <h3 style="margin-top: 0; color: #10b981; margin-bottom: 10px; font-size: 1.2em;">🤝 {t('Du willst zu uns?', 'Want to join us?')}</h3>
            <p style="margin: 0 0 10px 0;">{t('Suche im Spiel unter <b>Clan beitreten</b> nach unserem Clan-Tag – oder tippe ihn direkt ein:', 'In the game, go to <b>Join clan</b> and search for our clan tag – or type it in directly:')}</p>
            <p style="margin: 0 0 12px 0;"><code style="background: rgba(0,0,0,0.45); padding: 6px 12px; border-radius: 6px; font-size: 1.15em; font-weight: 800; color: #38bdf8; letter-spacing: 1px;">{esc(_clan_tag_readable)}</code></p>
            <ul style="margin: 0; padding-left: 20px;">
                {_min_trophies_line}
                <li>{t('Erwartung: an Kriegstagen deine 4 Decks spielen – oder vorher kurz abmelden.', 'Expectation: play your 4 decks on war days – or let us know in advance.')}</li>
                {erwartung_zeile}
                <li>{t('Dein erster Clankrieg zählt als Eingewöhnung (Welpenschutz 🌱).', 'Your first clan war counts as settling in (pup protection 🌱).')}</li>
                <li>{t('Alle Regeln im Detail: Reiter <b>📖 Regeln &amp; System</b>. Fragen? Kontakt steht im <b>Impressum</b>.', 'All rules in detail: tab <b>📖 Rules &amp; System</b>. Questions? Contact details are in the <b>Imprint</b>.')}</li>
            </ul>
        </div>
    """

    # ── Gegner-Decks gegen die wir am häufigsten verlieren ──
    opponent_meta_html = ""
    top_opp = build_top_opponent_decks(opponent_decks, top_n=10)
    if top_opp:
        rank_medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        opp_decks_html = ""
        for opp in top_opp:
            medal = rank_medals.get(opp["rank"], f"#{opp['rank']}")
            images_html = "".join([
                # Groesse kommt aus .deck-images img (siehe dort) – der Container
                # heisst hier genauso, die Regel greift also mit.
                f"<img src=\"{esc(c['icon'])}\" loading='lazy' decoding='async' width='300' height='360' alt=\"{esc(c['name'])}\" title=\"{esc(c['name'])}\">"
                for c in opp["cards"]
            ])
            api_names = [c["name"].lower().replace(".", "").replace(" ", "-") for c in opp["cards"]]
            royaleapi_link = f"https://royaleapi.com/decks/stats/{','.join(api_names)}"
            opp_decks_html += f"""
            <div style="margin-bottom: 30px; border-left: 3px solid #ef4444; padding-left: 16px;">
                <h4 style="color: #fca5a5; margin: 0 0 4px 0; font-size: 1.1em;">{medal} {t('Platz', 'Rank')} {opp['rank']} <span style="color:#64748b; font-weight:400; font-size:0.9em;">— {opp['losses']} {t('Niederlagen', 'losses')} / {opp['seen']} {t('Kämpfe', 'battles')} ({opp['loss_rate']}% {t('Verlustrate', 'loss rate')})</span></h4>
                <div class="deck-slider">
                    <div class="deck-card">
                        <div class="archetype-badge">{opp['archetype']}</div>
                        <div class="deck-header">
                            <h3 style="margin: 0; color: #ef4444; font-size: 1.1em; font-weight: 800;">{t('Gegner-Deck', 'Opponent Deck')} #{opp['rank']}</h3>
                            <span class="winrate" style="background: rgba(239,68,68,0.15); color: #fca5a5;">💀 {opp['loss_rate']}% Loss</span>
                        </div>
                        <div class="deck-images">{images_html}</div>
                        <p style="font-size: 0.85em; color: #94a3b8; margin: 10px 0;">{opp['losses']} {t('Niederlagen', 'losses')} / {opp['seen']} {t('Kämpfe gegen dieses Deck', 'battles vs this deck')}</p>
                        <div style="margin-top: auto;">
                            <a href="{royaleapi_link}" class="copy-btn" style="background: #ef4444; color: #fff;" target="_blank">🔗 {t('Auf RoyaleAPI öffnen', 'Open on RoyaleAPI')}</a>
                        </div>
                    </div>
                </div>
            </div>
            """
        opponent_meta_html = f"""
        <div style="margin-bottom: 30px;">
            <h3 style="color: #fca5a5; margin-bottom: 8px; font-size: 1.3em;">🛡️ {t('Top 10 Gegner-Decks', 'Top 10 Opponent Decks')}</h3>
            <p style="color: #94a3b8; margin-top: 0; margin-bottom: 18px; font-size: 0.95em;">
                {t('Gegner-Decks gegen die unser Clan im Krieg am häufigsten verliert. Nutzt das als Hinweis, um eure Decks gezielt anzupassen.', 'Opponent decks our clan loses to most often in war. Use as a hint to adjust your decks accordingly.')}
            </p>
            {opp_decks_html}
        </div>
        """

    # Stand-Zeitpunkt in beiden Sprachen: "Uhr" ist deutsch und hat in der englischen
    # Ansicht nichts zu suchen. Monatsname statt Ziffern, damit 08.09. nicht als
    # 8. September oder September 8 missverstanden wird. Zeitzone dazu, weil englisch-
    # sprachige Mitglieder nicht zwangslaeufig in Mitteleuropa sitzen.
    _MONATE_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    _stand = datetime.now(ZoneInfo("Europe/Berlin"))
    anzeige_stand = t(
        _stand.strftime("%d.%m.%Y, %H:%M Uhr"),
        f"{_MONATE_EN[_stand.month - 1]} {_stand.day}, {_stand.year}, "
        f"{_stand.strftime('%H:%M')} {_stand.strftime('%Z')}"
    )

    # Uebergebener Verlauf hat Vorrang - sonst waere der Kriegsverlauf nur mit
    # der echten warlog_cache.json im Repo pruefbar, und genau deshalb hat zwei
    # Monate lang kein Test gemerkt, dass sie fuer alle Spieler leer war.
    warlog_cache_path = BASE_DIR / "warlog_cache.json"
    if warlog_data is None and warlog_cache_path.exists():
        warlog_data = json.loads(warlog_cache_path.read_text(encoding="utf-8"))
        warlog_data.pop("_meta", None)
    elif warlog_data is None:
        warlog_data = {}
        print("⚠️ warlog_cache.json fehlt – Kriegsverlauf bleibt leer. "
              "Die Datei entsteht in Schritt 2 aus dem riverracelog; "
              "wenn sie fehlt, ist der Abruf dort fehlgeschlagen.")

    # Zweite Schranke: eingebettet wird nur, wer auch eine Tabellenzeile hat.
    # baue_warlog_cache filtert schon an der Quelle, aber die Datei im Repo
    # kann aelter sein als dieser Lauf - beim ersten Mal standen 83 Spieler
    # darin, 33 davon ohne Zeile. Was hier durchrutscht, steht dauerhaft in
    # der oeffentlichen index.html und in der Git-Historie (Regeln 11, 12).
    _zeilen_tags = {normalize_player_tag(p["tag"]) for p in player_stats if p.get("tag")}
    _vorher = len(warlog_data)
    warlog_data = {tag: wars for tag, wars in warlog_data.items()
                   if normalize_player_tag(tag) in _zeilen_tags}
    if _vorher > len(warlog_data):
        print(f"ℹ️ Kriegsverlauf: {_vorher - len(warlog_data)} Einträge ohne Tabellenzeile "
              f"nicht eingebettet (Ehemalige oder Opt-out).")

    html = render_html_template(
        clan_name=CLAN_NAME,
        heute_datum=anzeige_stand,
        header_img_src=header_img_src,
        hype_balken_html=hype_balken_html,
        radar_html=radar_html,
        teilnahme_html=teilnahme_html,
        mahnwache_html=mahnwache_html,
        clan_ampel_html=clan_ampel_html,
        weekly_summary_html=weekly_summary_html,
        coach_html=coach_html,
        clan_avg=clan_avg,
        clan_avg_points_per_deck=clan_avg_points_per_deck,
        top_performers=top_performers_html,
        top_spender=top_spender_html,
        pusher_html=pusher_html,
        pusher_chat=pusher_chat,
        records=records,
        urlaub_html=urlaub_html,
        top_aufsteiger=top_aufsteiger_html,
        admin_blob_json=admin_blob_json,
        table_html=table_html,
        deck_html=deck_html,
        impressum_html=impressum_html,
        datenschutz_html=datenschutz_html,
        clan_overview_html=clan_overview_html,
        konsequenzen_html=konsequenzen_html,
        leistungstraeger_html=leistungstraeger_html,
        fame_zeitraum=t(_fame_zeitraum_de, _fame_zeitraum_en),
        score_erklaerung=score_erklaerung,
        score_gewichte_kurz=score_gewichte_kurz,
        deck_anteil_satz=deck_anteil_satz,
        deck_nenner_satz=deck_nenner_satz,
        opponent_meta_html=opponent_meta_html,
        warlog_data=warlog_data,
        join_cta_html=join_cta_html
    )

    default_mail_texts = [list(block.values())[0] for block in chat_blocks]
    mail_chat_text = "\n\n".join([
        enforce_chat_limit(text, prefix=f"{i + 1}/{total_msgs} ")
        for i, text in enumerate(default_mail_texts)
    ])

    strikes_data["players"] = strikes
    return html, df_history, mail_chat_text, records, strikes_data, kicked_players

def write_static_legal_pages(impressumhtml: str, datenschutzhtml: str) -> None:
    def wrap_legal_page(title: str, body_html: str) -> str:
        return f"""<!doctype html>
<html lang="de">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <style>
    body {{
      margin: 0;
      padding: 24px;
      font-family: Arial, sans-serif;
      background: #0f172a;
      color: #e2e8f0;
      line-height: 1.7;
    }}
    .container {{
      max-width: 900px;
      margin: 0 auto;
      background: rgba(15, 23, 42, 0.92);
      border: 1px solid rgba(255,255,255,0.08);
      border-radius: 12px;
      padding: 28px;
      box-sizing: border-box;
    }}
    .legal-page {{
      background: transparent;
      padding: 0;
      border: 0;
      border-radius: 0;
      color: #e2e8f0;
    }}
    .legal-page h2 {{
      margin-top: 0;
      color: #f8fafc;
    }}
    .legal-page h3 {{
      color: #38bdf8;
    }}
    .legal-page a {{
      color: #38bdf8;
    }}
    .legal-section {{
      margin-top: 24px;
    }}
    .legal-warning {{
      background: rgba(251, 191, 36, 0.12);
      border-left: 4px solid #fbbf24;
      color: #fde68a;
      padding: 14px 16px;
      border-radius: 8px;
      margin-bottom: 20px;
    }}
  </style>
</head>
<body>
  <main class="container">
    {body_html}
  </main>
</body>
</html>"""

    impressum_path = BASE_DIR / "impressum.html"
    datenschutz_path = BASE_DIR / "datenschutz.html"

    with impressum_path.open("w", encoding="utf-8") as f:
        f.write(wrap_legal_page("Impressum", impressumhtml))

    with datenschutz_path.open("w", encoding="utf-8") as f:
        f.write(wrap_legal_page("Datenschutzerklärung", datenschutzhtml))


def speichere_html_bericht(
    html_content: str,
    df_history: pd.DataFrame,
    records: dict,
    strikes_data: dict,
    file_suffix: str,
    top_decks_data: dict,
    kicked_players: dict,
    impressumhtml: str,
    datenschutzhtml: str,
    player_war_decks: dict = None
) -> Path:
    html_path = output_folder / f"auswertung_{file_suffix}.html"
    with html_path.open("w", encoding="utf-8") as f:
        f.write(html_content)

    index_path = BASE_DIR / "index.html"
    with index_path.open("w", encoding="utf-8") as f:
        f.write(html_content)

    df_history.to_csv(score_history_path, index=False)

    with open(records_path, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=4)

    with open(strikes_path, "w", encoding="utf-8") as f:
        json.dump(strikes_data, f, ensure_ascii=False, indent=4)

    with open(top_decks_path, "w", encoding="utf-8") as f:
        json.dump(top_decks_data, f, ensure_ascii=False, indent=4)

    if player_war_decks is not None:
        with open(player_war_decks_path, "w", encoding="utf-8") as f:
            json.dump(player_war_decks, f, ensure_ascii=False, indent=4)

    with open(kicked_players_path, "w", encoding="utf-8") as f:
        json.dump(kicked_players, f, ensure_ascii=False, indent=4)

    write_static_legal_pages(impressumhtml, datenschutzhtml)

    return html_path


def archiviere_alte_auswertungen(output_dir: Path, anzahl: int = 2, max_archiv: int = 10):
    archiv_output = output_dir / "archiv"
    archiv_output.mkdir(exist_ok=True, parents=True)
    alte_htmls = sorted(output_dir.glob("auswertung_*.html"), key=os.path.getctime)
    for file in alte_htmls[:-anzahl]:
        shutil.move(str(file), archiv_output / file.name)

    # --- ARCHIV CLEANUP (Physisch löschen) ---
    archiv_dateien = sorted(archiv_output.glob("auswertung_*.html"), key=os.path.getctime)
    for datei in archiv_dateien[:-max_archiv]:
        try:
            datei.unlink()
        except Exception:
            pass


def sende_bericht_per_mail(
    absender: str,
    empfaenger: str,
    smtp_server: str,
    port: int,
    passwort: str,
    html_path: Path,
    all_chat_texts: str
):
    pass


def main():
    upload_folder.mkdir(parents=True, exist_ok=True)
    archiv_folder.mkdir(parents=True, exist_ok=True)
    output_folder.mkdir(parents=True, exist_ok=True)
    run_mode = os.environ.get("RUN_MODE", "radar").strip().lower()
    is_weekly_run = run_mode == "weekly"

    print("=== STARTE CLAN-DATEN ABRUF ===")
    # currentriverrace genau EINMAL: CSV-Export (Live-Fame, krieg_laeuft) und
    # Radar (Phase, Mahnwache, Kriegstag-Ablage) lesen dieselbe Antwort.
    rennen = lade_aktuelles_rennen()
    success, current_members = fetch_and_build_player_csv(rennen)
    if not success:
        return

    _, opted_out_tags, opted_out_names = load_website_opt_outs()

    kicked_players = lade_zustandsdatei(kicked_players_path, {})

    member_memory = load_member_memory()
    current_known_players = member_memory.get("current_players", {})
    ever_seen_players = member_memory.get("ever_seen_players", {})
    pending_events = member_memory.get("pending_events", [])
    now_utc = datetime.now(timezone.utc)
    pending_cutoff = now_utc - timedelta(hours=JOIN_EVENT_TTL_HOURS)

    neue_tags = [tag for tag in current_members.keys() if tag not in current_known_players]
    pending_event_keys = {
        (event.get("tag"), event.get("type"))
        for event in pending_events
        if isinstance(event, dict)
    }

    fresh_pending_events = []
    for event in pending_events:
        if not isinstance(event, dict):
            continue
        event_tag = event.get("tag")
        event_type = event.get("type")
        detected_at = event.get("detected_at")
        if event_tag not in current_members or event_type not in {"new", "returning", "warn_returning"}:
            continue
        try:
            detected_dt = datetime.strptime(detected_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if detected_dt >= pending_cutoff:
            fresh_pending_events.append({
                "tag": event_tag,
                "name": current_members[event_tag]["name"],
                "type": event_type,
                "detected_at": detected_at
            })

    echte_neulinge = []
    rueckkehrer = []
    warn_rueckkehrer = []
    for event in fresh_pending_events:
        player_name = event["name"]
        if event["type"] == "warn_returning":
            warn_rueckkehrer.append(player_name)
        elif event["type"] == "returning":
            rueckkehrer.append(player_name)
        elif event["type"] == "new":
            echte_neulinge.append(player_name)

    for tag in neue_tags:
        player_name = current_members[tag]["name"]
        if player_name in kicked_players:
            if (tag, "warn_returning") not in pending_event_keys:
                fresh_pending_events.append({
                    "tag": tag,
                    "name": player_name,
                    "type": "warn_returning",
                    "detected_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                })
            warn_rueckkehrer.append(player_name)
        elif tag in ever_seen_players:
            if (tag, "returning") not in pending_event_keys:
                fresh_pending_events.append({
                    "tag": tag,
                    "name": player_name,
                    "type": "returning",
                    "detected_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                })
            rueckkehrer.append(player_name)
        else:
            if (tag, "new") not in pending_event_keys:
                fresh_pending_events.append({
                    "tag": tag,
                    "name": player_name,
                    "type": "new",
                    "detected_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                })
            echte_neulinge.append(player_name)

    updated_current_players = {}
    updated_ever_seen_players = dict(ever_seen_players)
    for tag, data in current_members.items():
        previous_entry = current_known_players.get(tag, ever_seen_players.get(tag, {}))
        player_entry = {
            "name": data["name"],
            "last_seen": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "first_seen": previous_entry.get("first_seen", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        }
        updated_current_players[tag] = player_entry
        updated_ever_seen_players[tag] = player_entry

    save_member_memory({
        "current_players": updated_current_players,
        "ever_seen_players": updated_ever_seen_players,
        "pending_events": fresh_pending_events
    })

    print("Schritt 3: Werte Live-Radar (Current River Race) aus...")
    radar_clans = []
    # Phase aus DERSELBEN Antwort wie Live-Fame und Mahnwache - ohne Daten
    # "Unbekannt", nicht aus dem Wochentag geraten.
    race_state_de = kriegsphase_de(rennen)
    # None = keine Daten ueber unsere Teilnehmer, [] = Daten da, niemand offen.
    # Genau diese Unterscheidung fehlte: Die leere Liste eines ausgefallenen
    # Abrufs las die Seite als "Alle aktiven Spieler haben gespielt".
    raw_mahnwache = None
    current_war_participants = {}  # tag → decksUsedToday

    try:
        headers = {"Authorization": f"Bearer {API_TOKEN}", "Accept": "application/json"}
        if rennen is not None:
            data = rennen
            period_type = data.get("periodType", "")

            clans_in_race = data.get("clans", [])
            # Kriegstag (10:00 UTC), NICHT das Kalenderdatum: periodPoints
            # setzt um 10:00 UTC zurueck. Mit einer Basis von Mitternacht
            # stand die Effizienz-Spalte nach dem Reset auf 0, bis
            # periodPoints die alte Basis ueberholt hatte - also fast den
            # ganzen Kriegstag. Gemessen am 13.12.2026: 4 von 5 Clans auf 0,
            # richtig waeren 152 bis 174 Medaillen pro Deck gewesen.
            today_str = kriegstag_schluessel()
            radar_cache = load_war_radar_cache()
            new_radar_cache = {}

            for c in clans_in_race:
                is_us = c.get("tag") == CLAN_TAG.replace("%23", "#")
                clan_tag_raw = c.get("tag", "")

                trophies = c.get("clanScore", 0)
                participants = c.get("participants", [])
                # Colosseum: periodPoints ist immer 0, Fame steckt in participants[].fame
                # Regulärer Clankrieg: periodPoints = Punkte des aktuellen Tages (setzt täglich zurück)
                period_points = c.get("periodPoints", 0)
                if period_type == "colosseum" and period_points == 0:
                    medals = sum(p.get("fame", 0) for p in participants)
                else:
                    medals = period_points
                boat_attacks = sum(p.get("boatAttacks", 0) for p in participants)
                decks_used = sum(p.get("decksUsedToday", 0) for p in participants)

                medals_heute, new_radar_cache[clan_tag_raw] = tages_medaillen(
                    period_type, medals, radar_cache.get(clan_tag_raw, {}), today_str)

                if is_us:
                    member_count = len(current_members)
                else:
                    try:
                        clan_tag_encoded = clan_tag_raw.replace("#", "%23")
                        clan_resp = requests.get(f"{BASE_URL}/clans/{clan_tag_encoded}", headers=headers, timeout=15)
                        if clan_resp.status_code == 200:
                            # Kein Rueckfall auf 50: eine erfundene Mitgliederzahl sieht
                            # aus wie eine gemessene. Fehlt das Feld, zaehlen wir die
                            # gelieferte Liste.
                            _clan_json = clan_resp.json()
                            member_count = _clan_json.get("members")
                            if member_count is None:
                                member_count = len(_clan_json.get("memberList") or [])
                        else:
                            member_count = min(len(participants), 50)
                    except Exception:
                        member_count = min(len(participants), 50)
                radar_clans.append({
                    "name": c.get("name", ""),
                    "tag": clan_tag_raw,
                    "is_us": is_us,
                    "trophies": trophies,
                    "medals": medals,
                    "medals_heute": medals_heute,
                    "boat_attacks": boat_attacks,
                    "decks_used": decks_used,
                    "max_decks": member_count * 4,
                    # Medaillen DIESES Kriegstags - derselbe Wert, den die
                    # Effizienz-Spalte benutzt. Frueher stand hier im Kolosseum
                    # eine harte 0 fuer ALLE Clans; das Fazit sortierte dann
                    # nach lauter Nullen und meldete den Clan mit den meisten
                    # Decks als Fuehrenden. tages_medaillen() liefert in beiden
                    # Phasen den Tageswert, beim ersten Lauf eines Kriegstags
                    # noch None - dann 0, und max() traegt es spaeter nach.
                    "medals_tag": medals_heute or 0,
                })

                if is_us:
                    raw_mahnwache = []
                    for p in participants:
                        decks_today = p.get("decksUsedToday", 0)
                        if decks_today < 4:
                            raw_mahnwache.append({"name": p.get("name"), "offen": 4 - decks_today})
                        ptag = p.get("tag", "").lstrip("#")
                        if ptag and decks_today > 0:
                            current_war_participants[ptag] = decks_today

            save_war_radar_cache(new_radar_cache)

            # Tageswerte fortschreiben: decksUsedToday ist nur der heutige
            # Stand, der Verlauf ueber das Rennen entsteht erst durch Ablage.
            # NUR an Kampftagen: an einem Trainingstag laeuft dieselbe
            # Schleife, und ohne diese Bedingung waere der Trainingstag als
            # fuenfter Kriegstag in der Bilanz gelandet.
            if radar_clans and period_type in KAMPF_PERIOD_TYPES:
                _kriegstag = kriegstag_schluessel()
                kriegstage_daten = merke_kriegstag(load_kriegstage(), _kriegstag, radar_clans)
                save_kriegstage(kriegstage_daten)

            radar_clans.sort(key=lambda x: (x["medals"], x["boat_attacks"], x["trophies"]), reverse=True)
    except Exception as e:
        print(f"Warnung: Radar konnte nicht geladen werden ({e})")

    top_decks_data = lade_zustandsdatei(top_decks_path, {})
    player_war_decks = lade_zustandsdatei(player_war_decks_path, {})

    top_decks_data, opponent_decks, player_war_decks = update_top_decks(current_members, top_decks_data, player_war_decks)

    print("Schritt 5.5: Rufe Clan-Gesamtdaten und Spieler-Profile ab...")
    clan_overview = fetch_clan_overview()
    player_profiles = fetch_player_profiles(current_members)

    records = {"donations": {"name": "-", "val": 0}, "delta": {"name": "-", "val": 0}, "trophies": {"name": "-", "val": 0}}
    records.update(lade_zustandsdatei(records_path, {}))

    strikes_data = {
        "last_strike_week": 0,
        "players": {},
        "demoted_this_week": [],
        "kicked_this_week": []
    }
    # Kaputt heisst Abbruch, nicht Nullstand: der Nullstand loeschte die
    # Verwarnungen und loeste mit last_strike_week = 0 einen zweiten
    # Wochenlauf in derselben Woche aus.
    loaded_strikes = lade_zustandsdatei(strikes_path, {})
    if "players" in loaded_strikes:
        strikes_data.update(loaded_strikes)
    elif loaded_strikes:
        strikes_data["players"] = loaded_strikes

    # Nachholen eines ausgefallenen Wochenlaufs. Erst hier moeglich, weil die
    # Entscheidung strikes.json braucht (last_strike_week). Begruendung siehe
    # wochenlauf_faellig().
    if not is_weekly_run:
        _nachholen, _wann = wochenlauf_faellig(strikes_data)
        if _nachholen:
            is_weekly_run = True
            run_mode = "weekly"
            print(f"🗓️ Kein Wochenlauf für diese Kalenderwoche gebucht – wird nachgeholt ({_wann}).")
            # Damit die Commit-Nachricht des Workflows den Lauf richtig benennt.
            # Ohne das stuende ein nachgeholter Wochenlauf als "Automatische
            # Clan-Auswertung" in der Historie - und genau an diesen Nachrichten
            # liess sich der Ausfall ueberhaupt erst nachweisen.
            _gh_env = os.environ.get("GITHUB_ENV")
            if _gh_env:
                try:
                    with open(_gh_env, "a", encoding="utf-8") as f:
                        f.write("RUN_MODE_EFFEKTIV=weekly\n")
                except OSError as e:
                    print(f"⚠️ GITHUB_ENV nicht schreibbar, Commit-Nachricht bleibt radar. ({e})")

    print("=== STARTE AUSWERTUNG ===")
    archiviere_alte_dateien(upload_folder, archiv_folder)

    try:
        csv_path = finde_neueste_csv(upload_folder)
        df = pd.read_csv(csv_path)
    except Exception as e:
        print(f"❌ Fehler beim CSV lesen: {e}")
        return

    is_current_mask = df["player_is_current_member"].astype(str).str.strip().str.lower().isin(["true", "1", "yes"])
    df_active = df[is_current_mask].copy()
    if not df_active.empty:
        visible_mask = ~df_active.apply(
            lambda row: is_player_opted_out(
                tag=row.get("player_tag", ""),
                name=row.get("player_name", ""),
                opted_out_tags=opted_out_tags,
                opted_out_names=opted_out_names
            ),
            axis=1
        )
        df_active = df_active[visible_mask].copy()

    fame_columns = sorted([col for col in df.columns if col.startswith("s_") and col.endswith("_fame")], reverse=True)
    if not fame_columns:
        print("❌ Keine Fame-Spalten gefunden.")
        return
    fame_spalte = fame_columns[0]

    if raw_mahnwache is not None:
        raw_mahnwache = [
            item for item in raw_mahnwache
            if not is_player_opted_out(name=item.get("name", ""), opted_out_tags=opted_out_tags, opted_out_names=opted_out_names)
        ]

    echte_neulinge = [name for name in echte_neulinge if not is_player_opted_out(name=name, opted_out_tags=opted_out_tags, opted_out_names=opted_out_names)]
    rueckkehrer = [name for name in rueckkehrer if not is_player_opted_out(name=name, opted_out_tags=opted_out_tags, opted_out_names=opted_out_names)]
    warn_rueckkehrer = [name for name in warn_rueckkehrer if not is_player_opted_out(name=name, opted_out_tags=opted_out_tags, opted_out_names=opted_out_names)]

    top_decks_data = sanitize_top_decks_for_website(top_decks_data, opted_out_tags, opted_out_names)

    if score_history_path.exists():
        df_history = pd.read_csv(score_history_path)
        if "trophies" not in df_history.columns:
            df_history["trophies"] = 0
    else:
        df_history = pd.DataFrame(columns=["player_name", "score", "date", "trophies"])

    heute_datum = datetime.today().strftime("%Y-%m-%d")
    jetzt_datei = datetime.today().strftime("%Y-%m-%d_%H-%M-%S")
    encoded_header_img = get_encoded_header_image(HEADER_IMAGE_PATH)

    html_bericht, df_history, mail_chat_text, updated_records, updated_strikes_data, updated_kicked = generate_html_report(
        df_active=df_active,
        df_history=df_history,
        fame_spalte=fame_spalte,
        heute_datum=heute_datum,
        header_img_src=encoded_header_img,
        radar_clans=radar_clans,
        records=records,
        strikes_data=strikes_data,
        race_state_de=race_state_de,
        raw_mahnwache=raw_mahnwache,
        top_decks_data=top_decks_data,
        echte_neulinge=echte_neulinge,
        rueckkehrer=rueckkehrer,
        warn_rueckkehrer=warn_rueckkehrer,
        kicked_players=kicked_players,
        is_weekly_run=is_weekly_run,
        clan_overview=clan_overview,
        player_profiles=player_profiles,
        opponent_decks=opponent_decks,
        player_war_decks=player_war_decks,
        current_war_participants=current_war_participants,
    )

    impressumhtml, datenschutzhtml = build_legal_pages()

    html_path = speichere_html_bericht(
        html_content=html_bericht,
        df_history=df_history,
        records=updated_records,
        strikes_data=updated_strikes_data,
        file_suffix=jetzt_datei,
        top_decks_data=top_decks_data,
        kicked_players=updated_kicked,
        impressumhtml=impressumhtml,
        datenschutzhtml=datenschutzhtml,
        player_war_decks=player_war_decks,
    )
    archiviere_alte_auswertungen(output_folder)

    sender_mail = os.environ.get("EMAIL_SENDER")
    receiver_mail = os.environ.get("EMAIL_RECEIVER")
    email_pass = os.environ.get("EMAIL_PASS")

    if sender_mail and receiver_mail and email_pass:
        if is_weekly_run:
            print("=== BERICHT WURDE GENERIERT ===")
            print("💡 Testmodus aktiv: HTML und Layout wurden erfolgreich erstellt, E-Mail-Versand ist vorerst deaktiviert.")
            print(f"HTML-Bericht gespeichert unter: {html_path}")
            # NICHT den Text selbst: er enthaelt die Verabschiedungs- und
            # Degradierungsnachrichten mit Spielernamen, und der Actions-Log
            # eines oeffentlichen Repos ist oeffentlich lesbar. Genau der
            # Grund, aus dem der Leitungsbereich verschluesselt wird (Regel 16)
            # - nur dass es hier am Verschluesseln vorbeilief.
            _zeilen = len(mail_chat_text.splitlines())
            print(f"Chat-Text vorbereitet: {_zeilen} Zeilen "
                  f"(Inhalt bleibt im verschlüsselten Leitungs-Bereich der Seite).")
        else:
            print("\n💡 Info: Radar aktualisiert. Wochenhistorie und E-Mail-Versand wurden im Radar-Modus übersprungen.")
    else:
        print("\n⚠️ HINWEIS: E-Mail-Secrets fehlen, Versand nicht möglich.")

    print("\n=== ALLES ERFOLGREICH ABGESCHLOSSEN ===")


if __name__ == "__main__":
    try:
        main()
    except ZustandsdateiDefekt as e:
        print(f"\n❌ ZUSTANDSDATEI DEFEKT: {e}")
        print("   Lauf abgebrochen, damit kein Nullstand gespeichert und nichts")
        print("   veröffentlicht wird. Die Seite behält den letzten guten Stand.")
        print("   Reparieren: Datei korrigieren oder den letzten guten Stand")
        print("   aus der Git-Historie holen (git log -- <datei>).")
        sys.exit(1)
    except Exception:
        print("\n❌ EIN KRITISCHER FEHLER IST AUFGETRETEN:")
        traceback.print_exc()
        sys.exit(1) 
 
