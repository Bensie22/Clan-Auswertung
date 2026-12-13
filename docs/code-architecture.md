# Code Architecture

Reference map for Clan-Auswertung. Read before adding endpoints, mode scripts, state files, or external-system integrations.

## Repo layout

```
Clan-Auswertung/
├── api.py                          FastAPI factory, OpenAPI override, /config, static pages
├── Master_Auswertung_GitHub.py     Monolithic cron batch: fetch + state mutation + HTML report + email
├── config.py                       Single threshold source — STRIKE/KICK/PROMOTION/badge/tier/ampel
├── app/
│   ├── cr_api.py                   Live Supercell client via RoyaleAPI proxy (CR_API_KEY)
│   ├── data.py                     Central JSON/CSV loader for repo-root state files
│   ├── services.py                 Score → badge / focus / trend / promotion-status logic
│   ├── utils.py                    normalize_tag, normalize_name, parse_int/float
│   └── routes/                     FastAPI routers
│       ├── clan.py                 /summary, /players, /warnings, /promotions, /strikes, /records, /kicked, /clan/live
│       ├── player.py               /player/{tag}, /player/{tag}/{history,warlog,decks,focus,streak,promotion-status,stats,battlelog,live}
│       ├── war.py                  /warlog, /warlog/current, /war/{mahnwache,radar,prognose,status,history,live-participants}
│       ├── analytics.py            /analytics/{teamplay,clan-quality}, /players/{leaderboard,trends,streaks,comebacks,activity,search,inaktiv,donations,meta}, /compare
│       └── coaching.py             /coaching/{tips,messages}, /promotions/progress, /player/{tag}/coaching
├── prefetch.py                     Calls deployed API → _prefetch.json (leaderboard, warnings, promotions)
├── full_auto.py                    _prefetch.json → full_auto_output.json (event prioritization)
├── smart_mode.py                   _prefetch.json → smart_output.json (RISIKO/OK/STARK)
├── coaching_mode.py                _prefetch.json → coaching_output.json (tip per player)
├── commander_mode.py               _prefetch.json → commander_output.json (kick + promote review lists)
├── merge_outputs.py                *_output.json → dashboard_data.json
├── run_pipeline.py                 Local orchestrator (prefetch → modes → merge)
├── api_client.py                   Shared HTTP GET wrapper (used by pipeline scripts)
├── index.html / datenschutz.html / impressum.html   Static frontend + legal
├── fonts/                          Selbst gehostetes Nunito (Variable Font, woff2 + OFL.txt).
│                                   (Verschlüsselter Leitungs-Bereich: siehe Abschnitt unten.)
│                                   Bewusst kein Google-Fonts-CDN: sonst geht die Besucher-IP
│                                   an einen Dritten. Eingebunden per @font-face in
│                                   Master_Auswertung_GitHub.py::render_html_template.
├── .github/workflows/main.yml      Cron every 10 min: master → prefetch → modes → merge → commit + push
└── docs/                           you are here
```

## Two cooperating runtimes

```
                      ┌─────────────────────────────────────┐
                      │  GitHub Actions (cron, every 10m)   │
                      │   RUN_MODE=radar                    │
                      └────────────────┬────────────────────┘
                                       │
                  ┌────────────────────▼────────────────────────────────┐
                  │  Master_Auswertung_GitHub.py                        │
                  │  - fetch_and_build_player_csv (Supercell)           │
                  │  - update_top_decks, fetch_player_profiles          │
                  │  - mutate member_memory / donations / strikes /     │
                  │    records / score_history / top_decks / …          │
                  │  - if RUN_MODE=weekly: render HTML + send email     │
                  └────────────────┬─────────────────┬──────────────────┘
                                   │ writes          │ writes
                       ┌───────────▼─────────┐  ┌────▼──────────────────┐
                       │ Repo-root state     │  │ output/auswertung_*   │
                       │  *.json / *.csv     │  │ + email (weekly only) │
                       └───────────┬─────────┘  └───────────────────────┘
                                   │ reads
                  ┌────────────────▼──────────────────────────────┐
                  │  FastAPI (Render: clan-gpt-api.onrender.com)  │
                  │  api.py → routers in app/routes/              │
                  │   • Reads via app/data.py                     │
                  │   • Live Supercell via app/cr_api.py          │
                  │   • Re-exports config.py at /config           │
                  └────────────────┬──────────────────────────────┘
                                   │ called by
                  ┌────────────────▼───────────────────────────┐
                  │  Pipeline (cron continues)                 │
                  │  prefetch.py → _prefetch.json              │
                  │  full_auto / smart / coaching / commander  │
                  │   → *_output.json                          │
                  │  merge_outputs.py → dashboard_data.json    │
                  └────────────────┬───────────────────────────┘
                                   │ stays on the runner – NOT committed
                                   │ (.gitignore; nobody reads it)
                  ┌────────────────▼──────────────────┐
                  │  Static frontend (GitHub Pages)   │
                  │  index.html – built by the batch, │
                  │  does not read dashboard_data     │
                  └───────────────────────────────────┘
```

## Layer responsibilities

| Layer | Owns | Does NOT |
|-------|------|----------|
| **`config.py`** | All numeric thresholds (strike / kick / promotion / badges / tiers / ampel / smart / coaching). | Contain logic. |
| **`app/utils.py`** | Pure helpers: tag/name normalization, parse_int / parse_float. | Touch I/O. |
| **`app/data.py`** | Centralized JSON/CSV loaders + path constants. Safe fallbacks via `load_json(path, default)`. | Hold business rules. |
| **`app/cr_api.py`** | RoyaleAPI proxy client. `cr_api_get` raises `HTTPException` with proper status codes. | Persist state. |
| **`app/services.py`** | Composes data loaders into enriched player views; encodes score → badge / focus / trend / promotion-status / streak rules. | Talk to Supercell / HTTP. |
| **`app/promotion.py`** | The promotion rule, once: fame in the running war + no active warning. Imported by `Master_Auswertung_GitHub.py`, `app/services.py`, `full_auto.py`, `commander_mode.py`. | Hold any other rule, import FastAPI, or read state files. |
| **`kriegstage.json`** | Deckzahlen je Clan und Kriegstag des laufenden Rennens. Grundlage der Teilnahme-Bilanz; wird vom Radar-Block fortgeschrieben und beim Rennwechsel (Donnerstag) geleert. |
| **`app/verwarnung.py`** | The warning rule and the measure recommendation *with* their protections (vacation, pup protection, `score_bewertbar`, `is_urlaub`, grace period) and `karenzzeit_aktiv`. Imported by `Master_Auswertung_GitHub.py` and `app/services.py`. Reads `config.STRIKES_AUSGESETZT_BIS` at call time so there is one place to set it. | Import FastAPI or read state files — the caller passes the player's fields in. |
| **`config.py::APP_CONFIG`** | The one threshold dict, exported by `/config`. Imported by `api.py` and `Master_Auswertung_GitHub.py`. | Be rebuilt by hand in either of them — that is how the batch came to know only 12 of 16 keys. |
| **`app/routes/*`** | URL → service call → JSON shape. Thin. | Read state files directly; encode business rules. |
| **`Master_Auswertung_GitHub.py`** | Cron-driven Supercell fetch + every state-file mutation + HTML report rendering + email. | Be imported elsewhere. |
| **Pipeline scripts** | Pure transforms over `_prefetch.json`, each producing one `*_output.json`. | Reach the DB / Supercell directly (always call the deployed API). |

## State files (repo-root JSON/CSV)

| File | Written by | Read by | Holds |
|------|------------|---------|-------|
| `member_memory.json` | Master | Master, `/players` paths | `current_players`, `ever_seen_players`, `pending_events` (24h TTL join detection) |
| `donations_memory.json` | Master | `app/data.py::load_donations_map` | Spenden-Verlauf pro Spieler |
| `strikes.json` | Master | `/strikes`, services | Verwarnungen + Demoted/Kicked this week. **`players` ist seit 08/2026 nach Spieler-Tag indiziert** (vorher Ingame-Name — ein Namenswechsel hat den Verwarnungsstand still zurückgesetzt). `Master_Auswertung_GitHub.py::migrate_strikes_to_tags` schlüsselt Altbestände beim ersten Lauf um; `app/data.py::strikes_for_player` liest beide Formate. |
| `records.json` | Master | `/records` | Clan-Bestmarken |
| `kicked_players.json` | Master | `/kicked`, Master (returning detection) | Liste gekickter Spieler |
| `score_history.csv` | Master | services (trend, streak) | Wöchentlicher Score pro Spieler |
| `player_stats.json` | Master | `/player/{tag}/stats`, services | Aggregierte Statistik je Spielertag |
| `top_decks.json` (~4 MB) | Master | `/players/meta`, frontend | Top-Decks der Klanmitglieder |
| `player_war_decks.json` (~4 MB) | Master | `/player/{tag}/decks` | War-Deck-Historie je Spieler |
| `war_radar_cache.json` | Master | Master (Delta zwischen Cron-Läufen) | `periodPoints` Snapshot je Clan |
| `clan_kennzahlen.json` | Master | `app/data.py::load_clan_kennzahlen` → `app/routes/analytics.py`, `app/services.py::krieg_laeuft_jetzt` | Clan-Werte so, wie die Website sie zeigt: `avg_points_per_deck` (Summe Fame / Summe Decks), `avg_score_pct`. Dazu `race_state` / `krieg_laeuft` — die API hat keinen eigenen Zugriff auf den Kriegszustand, braucht ihn aber für die Beförderungsregel. Damit API und Seite dieselbe Zahl nennen, statt sie zweimal verschieden zu berechnen. |
| `urlaub.txt` | Manuell | Master | Urlaubsmeldungen (Welpenschutz) |
| `website_opt_out.json` | Manuell | Master | Spieler/Tags die im Web ausgeblendet werden |
| `_prefetch.json` | `prefetch.py` | mode scripts | leaderboard + warnings + promotions Snapshot |
| `full_auto_output.json` / `smart_output.json` / `coaching_output.json` / `commander_output.json` | mode scripts | `merge_outputs.py` | Mode-Result — **not committed** (contains measures with names) |
| `dashboard_data.json` | `merge_outputs.py` | — (niemand) | Vereinigtes Dashboard-Payload — **nicht committet**: lag 04–12/2026 mit Maßnahmen und Namen öffentlich im Repo |
| `action_log.db` | Master | Master | SQLite Aktionslog |

### `uploads/clan_export_*.csv` (Zwischenstand, nur Master-intern)

Pro Krieg gibt es vier Spalten: `s_<rid>_fame`, `s_<rid>_decks_used`, `s_<rid>_boat_attacks`
und `s_<rid>_in_clan`.

`s_<rid>_in_clan` (1/0) unterscheidet „war im Clan, hat 0 Decks gespielt" von „war noch nicht
im Clan" — beides steht sonst identisch als 0/0 in der Zeile. Der Trend braucht das, um einen
bewusst ausgelassenen Krieg als roten Punkt zu zeigen statt ihn zu überspringen.
Wer neue Auswertungen über die Kriegsspalten baut, filtert wie der Bestand auf `_fame` bzw.
`_decks_used` — sonst wird die 0/1-Flagge versehentlich mitsummiert.

Der laufende Krieg liegt unter der festen `rid` `zzzcurrent` und wird weder im Score noch
im Trend gezählt (er ist noch nicht abgeschlossen).

## Verschlüsselter Leitungs-Bereich in `index.html`

Das Repository ist **öffentlich** und der Cron committet die erzeugte `index.html` alle
10 Minuten. Alles, was dort im Klartext steht, ist damit dauerhaft für jeden lesbar — auch
rückwirkend über die Git-Historie. Weder `display: none` noch ein schwer zu erratender
Dateiname ändern daran etwas.

Der Leitungs-Bereich (Spenden-Auffälligkeiten **mit Namen**, Chat- und Abschiedstexte) wird
deshalb so behandelt:

1. `generate_html_report` baut den Bereich als HTML-String (`admin_inner_html`).
2. `encrypt_admin_block` verschlüsselt ihn: PBKDF2-HMAC-SHA256 (310.000 Runden, 16-Byte-Salt)
   leitet aus `ADMIN_PASSPHRASE` einen 256-Bit-Schlüssel ab, AES-GCM verschlüsselt mit
   12-Byte-IV. Das Ergebnis geht base64-kodiert als `ADMIN_BLOB` in die Seite.
3. Im Browser entschlüsselt `setupAdminUnlock` per WebCrypto nach Passworteingabe und setzt
   das Ergebnis in `#admin-content`. Das Passwort liegt in `sessionStorage`
   (optional `localStorage` über „Auf diesem Gerät merken").

**Ohne gesetztes `ADMIN_PASSPHRASE` wird der Bereich vollständig weggelassen** — er darf
niemals unverschlüsselt in die Seite. Das Verfahren ist bewusst so gewählt, dass die
WebCrypto-API ohne Zusatzbibliothek entschlüsseln kann; `AESGCM.encrypt` hängt den Auth-Tag
hinten an, genau wie WebCrypto es erwartet. Python-seitig kommt `cryptography` zum Einsatz
(einziger Zweck dieser Abhängigkeit).

Grenze des Verfahrens: Der Chiffretext bleibt für immer öffentlich. Die Stärke des Passworts
ist der einzige Schutz, und ein späterer Wechsel entschärft alte Commits nicht.

## External systems

| System | Used for | Touched in | Auth |
|--------|----------|------------|------|
| **RoyaleAPI proxy** (`proxy.royaleapi.dev/v1`) | Supercell CR API (clan, members, riverrace, warlog, battlelog, decks) | `Master_Auswertung_GitHub.py`, `app/cr_api.py` | `SUPERCELL_API_TOKEN` (batch), `CR_API_KEY` (API) |
| **GitHub Actions** | 10-min cron, commit/push of generated state | `.github/workflows/main.yml` | Repo secrets (`SUPERCELL_API_TOKEN`, `EMAIL_*`, `IMPRESSUM_*`) |
| **Render** | FastAPI deploy | `api.py` (OpenAPI server URL pinned to `clan-gpt-api.onrender.com`) | `CR_API_KEY` env in Render |
| **SMTP** | Weekly report email | `Master_Auswertung_GitHub.py::sende_bericht_per_mail` (only `RUN_MODE=weekly`) | `EMAIL_PASS` / `EMAIL_SENDER` / `EMAIL_RECEIVER` |
| **GitHub Pages** | Static hosting at `clan-hamburg.de` | `CNAME`, `index.html`, `datenschutz.html`, `impressum.html` | n/a |

Two API token names is intentional, not a bug — batch and FastAPI are wired up by different deploys with different secret stores.

## RUN_MODE

`Master_Auswertung_GitHub.py::main()` reads `RUN_MODE` env (default `radar`):

| Mode | Does | Skips |
|------|------|-------|
| `radar` (cron default) | Fetch + state mutation + `war_radar_cache` delta | HTML rendering, weekly history append, email |
| `weekly` | Everything radar does + weekly history append + HTML report + email | — |

Switch via workflow YAML `env.RUN_MODE` or one-off `workflow_dispatch`.

### Loading state files

Every state file the batch writes back is read through `lade_zustandsdatei(pfad, standard)`:
missing → default, present but unreadable or of the wrong form → `ZustandsdateiDefekt`, the run
exits 1 and nothing is committed. Exceptions (lenient by design): `war_radar_cache.json`,
`kriegstage.json`. See CLAUDE.md rule 22.

### One snapshot of the running race

`main()` fetches `currentriverrace` exactly once (`lade_aktuelles_rennen()`) and hands the same
answer to both consumers: `fetch_and_build_player_csv(rennen)` builds the live fame column
(`s_zzzcurrent_*`, which also decides `krieg_laeuft`), and the radar block derives the phase
(`kriegsphase_de`), the Mahnwache, the radar table and the `kriegstage.json` entry from it. A failed
fetch yields `None` everywhere: no live column, phase `KRIEGSPHASE_UNBEKANNT`, `raw_mahnwache = None`
— and the page says the live data is missing instead of guessing. See CLAUDE.md rule 21.

## Patterns

### Injectable nothing — direct imports, single instance

This codebase isn't DI-style. `app/data.py` and `app/services.py` expose plain functions that read state files at call time. Routes call them directly:

```python
from app.services import build_players_enriched, build_warning_candidates
from app.data import load_records, load_strikes_raw
```

When adding a new state file, add the path constant + loader in `app/data.py`, then a `build_*` aggregate in `app/services.py` if it needs cross-file joins.

### Service layer joins state files

`build_players_enriched` in `app/services.py` joins `member_memory.json`, `player_stats.json`, `score_history.csv`, `donations_memory.json`, `strikes.json` into one enriched dict. New cross-file features should extend this rather than re-loading files per route.

### Threshold re-export at `/config`

`api.py::APP_CONFIG` mirrors selected names from `config.py` and is served at `GET /config` so the frontend / KI configuration reads them at runtime and cannot drift.

### Mode-script contract

```python
# <name>_mode.py skeleton
import json, sys
from config import <thresholds>

with open("_prefetch.json", encoding="utf-8") as f:
    data = json.load(f)

result = transform(data)

with open("<name>_output.json", "w", encoding="utf-8") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)
print("<NAME> DONE")
```

Register the new script in three places:
- `merge_outputs.py` (`data["<name>"] = load("<name>_output.json")`)
- `run_pipeline.py` (`STEPS` list)
- `.github/workflows/main.yml` (add step before `Outputs zusammenführen`)

### Clan tag handling

`Master_Auswertung_GitHub.py` uses URL-encoded form: `CLAN_TAG = "%23Y9YQC8UG"`.
`app/cr_api.py` builds both raw and encoded forms from the `CLAN_TAG` env (default `#Y9YQC8UG`).
Player tags are normalized via `app/utils.py::normalize_tag` — always go through it; `#` ↔ `%23` ↔ uppercase mismatch is the most common bug source.

### Timezone

Week-boundary logic uses `zoneinfo.ZoneInfo("Europe/Berlin")`. Don't substitute naive `datetime.now()` — the GitHub runner is UTC and Sunday vs. Saturday rollover happens at 22:00 UTC in winter.

## Where to put new code

| Need | Goes in |
|------|---------|
| New score / threshold knob | `config.py` (and surface via `/config` in `api.py` if frontend needs it) |
| Pure helper (parse, normalize, format) | `app/utils.py` |
| New repo-root state file | path const + loader in `app/data.py`; writer stays in `Master_Auswertung_GitHub.py` |
| Cross-state aggregation / score-derived flag | `app/services.py` |
| Rule that batch, API **and** pipeline must share | `app/promotion.py` (no FastAPI import — the batch imports it too; `app/__init__.py` stays empty for that reason) |
| Rule about warnings, strikes or the grace period | `app/verwarnung.py` (same constraints) — never a second `score < STRIKE_THRESHOLD` in a route or mode script |
| Recommendation about a measure (who is heading for a warning / demotion / farewell) | `app/verwarnung.py::massnahmen_details` — rendered in the **encrypted** leadership card only, plus `/player/{tag}/massnahmen-status` and `/warnings` |
| New REST endpoint | the right router in `app/routes/`; new topic ⇒ new router file + `app.include_router` in `api.py` |
| Live Supercell call from API | wrap in `app/cr_api.py`; never `requests.get` in a route |
| New cron-driven mutation | function in `Master_Auswertung_GitHub.py` + call from `main()` |
| New "mode" view | `<name>_mode.py` + entries in `merge_outputs.py`, `run_pipeline.py`, workflow YAML |
| New cron job (different schedule) | additional job in `.github/workflows/main.yml` |
| Frontend layout / chart | `index.html` (single-file SPA-ish frontend) |
| Legal text | env-driven content in `Master_Auswertung_GitHub.py::build_legal_pages` |

## Useful conventions

- **Print prefixes**: ✅ success, ⚠️ soft warning, ❌ fatal, 🔥 highlight, 💡 info. The GitHub Action surfaces these literally.
- **Commit messages**: GitHub Action commits as `📊 Automatische Clan-Auswertung + Full Auto`. Human commits should diverge stylistically.
- **German naming**: variable names like `rueckkehrer`, `urlaub`, `welpenschutz` carry domain meaning — don't anglicize.
- **No tests, no linter**: validate by importing the module (`python -c "import api"`) or running the affected mode script standalone before commit.
- **Welpenschutz**: first clan war is grace-period (`MIN_PARTICIPATION`) — preserved by `participation_count` checks in `app/services.py::get_focus_badge` and Master.
