# CLAUDE.md

Concise interactions + commit messages. German UI/comments are intentional — keep them German.

## Project Overview

Clash Royale Clan-Management for clan **HAMBURG** (`#Y9YQC8UG`). Two cooperating Python runtimes:

- **`Master_Auswertung_GitHub.py`** — 3700-line batch script. Pulls Supercell data via RoyaleAPI proxy, mutates state JSON/CSVs at repo root, renders HTML report + email. Cron every 10 min in GitHub Actions.
- **`api.py`** (FastAPI, deployed at `clan-gpt-api.onrender.com`) — read-only JSON API over the same state files; serves static `index.html` / legal pages.

Pipeline scripts (`prefetch.py` → `full_auto.py` / `smart_mode.py` / `coaching_mode.py` / `commander_mode.py` → `merge_outputs.py`) call the deployed API and rebuild `dashboard_data.json` consumed by the static frontend.

## Layout

```
api.py                    FastAPI factory, mounts routers, /config, static pages
app/
  cr_api.py               Live Supercell proxy client (uses CR_API_KEY)
  data.py                 Central state-file loader (JSON/CSV at repo root)
  services.py             Score → badge / focus / trend / promotion logic
  utils.py                normalize_tag, normalize_name, parse helpers
  promotion.py            The promotion rule — imported by batch, API and pipeline
  verwarnung.py           The warning rule + Karenzzeit — batch and API
  routes/                 clan, player, war, analytics, coaching routers
Master_Auswertung_GitHub.py   Cron batch: fetch + mutate state + render report
config.py                 Single source of truth for thresholds
prefetch.py + *_mode.py + merge_outputs.py   Pipeline scripts → dashboard_data.json
run_pipeline.py           Local orchestrator for the pipeline
fonts/                    Self-hosted Nunito (woff2 + OFL.txt) — never load fonts from a CDN
docs/                     Deeper architecture reference
```

State files (`member_memory.json`, `donations_memory.json`, `strikes.json`, `records.json`, `player_stats.json`, `top_decks.json`, `player_war_decks.json`, `war_radar_cache.json`, `score_history.csv`, `kicked_players.json`, `urlaub.txt`, `website_opt_out.json`, `clan_kennzahlen.json`) live at repo root and are committed by the cron.

Dependency direction: routes → `app/services.py` → `app/data.py` / `app/cr_api.py` → state files / Supercell. Don't read state paths directly from route handlers; go through `app/data.py`.

## Commands

```bash
pip install -r requirements.txt
python -m uvicorn api:app --port 8001 --reload         # FastAPI
python -m http.server 3000                             # static frontend
python Master_Auswertung_GitHub.py                     # batch (needs SUPERCELL_API_TOKEN; RUN_MODE=radar|weekly)
python run_pipeline.py                                 # rebuild dashboard_data.json
pip install pytest && python -m pytest tests/ -q       # test suite (~1s, no API token needed)
```

**There ARE tests — run them.** `tests/test_services.py` covers the score/badge/promotion logic;
`tests/test_seite.py` renders a full report from synthetic players and asserts the invariants that
are expensive to break silently: player names never become HTML, no third-party requests, the
leadership block stays encrypted, and the fairness rules (pup protection by clan tenure, missed
wars visible in the trend, strikes keyed by player tag) hold. `tests/test_seite.py` backs up and
restores every state file the report writes (`NEBENWIRKUNGEN`), so a test run leaves no state
files touched — including ones that did not exist before, which the old per-file backup left
lying around with synthetic numbers. `test_nebenwirkungen_liste_ist_vollstaendig` reads the
write calls out of the AST and fails if a new state file is missing from that list.

Deliberately not asserted: exact pixel/percent values and CSS class names. A test that fires on
harmless restyling gets ignored, and then it protects nothing.

No linter. After Python edits, also smoke via `python -c "import api"` for the FastAPI side or run
the affected mode script standalone.

## Critical Rules

1. **`config.py` is the single threshold source.** Never hardcode `STRIKE_THRESHOLD` / `KICK_THRESHOLD` / `PROMOTION_FAME_MIN` / badge / tier values in routes, mode scripts, or `Master_Auswertung_GitHub.py`. Import from `config`. Promotions run on **one** metric — `PROMOTION_FAME_MIN` (fame in the running war). The old second metric `PROMOTION_SCORE_MIN` was removed in 08/2026 because website badge and pipeline disagreed. **This includes explanatory text on the page.** The rules tab stated "50% Deck-Nutzung, 30% Anwesenheit, 20% Kampfqualität" hardcoded in the template, so after `SCORE_MODELL_ERFUELLUNG` was switched on (22.09.2026) the site explained a formula that no longer existed — for almost three months, with nothing broken, only wrong. The weights now come from `SCORE_GEWICHT_ERFUELLUNG` / `SCORE_GEWICHT_QUALITAET` via the `score_erklaerung` / `score_gewichte_kurz` template parameters; `tests/test_seite.py::test_regelseite_nennt_die_geltenden_gewichte` fails if a weight is written into the page by hand again (colour thresholds like "🟢 ≥ 80% Anwesenheit" are deliberately exempt — those are limits, not weights). **That test alone was not enough.** It matches a percentage standing directly before a factor name, so the Deck-Nutzung section's "(50% des Scores)" — no factor name after it — slipped through and was still live on 11.12.2026, two screens below the correct 80/20. `test_regelseite_nennt_keinen_falschen_score_anteil` now covers the "N% of the score" phrasing as well. The same section also described the denominator as "Kriege, in denen du dabei warst × 16" while the code had moved to `wars_in_history_window * 16` (wars **in the clan**): one war played in full plus one sat out reads 16/32, not 16/16 — live proof was pacemenn at 3/6 present with 24/96 decks. `test_deck_formel_beschreibt_die_tatsaechliche_rechnung` pins text and computation together. The consequence text had the same problem from the other end: it promised that only *not fighting at all* ("0 von 4 Decks") leads to demotion or removal, while the code looks at the score. Measured with 16 possible decks and good battle quality: 8 decks → score 54, 7 → 49, so the measure starts at roughly half the decks, not at zero — and members have no demotion step at all, which the text never said. `test_regeltext_nennt_den_tatsaechlichen_ausloeser` pins it. The old model's weights moved from the score formula into config.py (`SCORE_ALT_GEWICHT_DECKS` / `SCORE_ALT_GEWICHT_ANWESENHEIT`) — they were the source of that stale "50%" in the first place. **Two scales for the same unit, one of them nowhere in config:** the clan's points-per-deck signal uses `BADGE_STARK_FAME` (185) / `BADGE_STABIL_FAME` (145), while the per-player distribution light right below it used a bare 162/130 in the code plus the same numbers written out four times in the page text. The player scale is deliberately milder than the clan scale — that is now stated on the page and the numbers live in `QUALITAET_SPIELER_GUT` / `QUALITAET_SPIELER_SOLIDE`. `test_qualitaetsschwellen_stehen_nur_in_der_config` fails if either goes back into the code or the text. **And the per-player scale existed twice after all:** the points-per-deck *cell colour* used `BADGE_STARK_FAME` (185) while the distribution light directly below used 162, so 162–184 points produced a yellow cell above a green dot — same player, same row, same figure. The cell now uses the player scale; `BADGE_STARK_FAME` stays responsible for the clan value and the badge. Its fallback `APP_CONFIG.get("BADGE_STARK_FAME", 162)` even contradicted the constant. **The deck ratio had two yellow lines too** (trend dots 0.50, deck column 0.70, only the column's documented) — both now `DECK_QUOTE_GUT` / `DECK_QUOTE_SOLIDE`, and the dot legend names its basis and its boundaries. **`APP_CONFIG` itself was duplicated:** hand-maintained in `api.py` (16 keys) and in the batch (12), so the batch did not know `KICK_THRESHOLD` or the `SMART_*` values and `/config` exported only the API's copy. It now lives in `config.py` and both import it (`test_app_config_ist_eine_einzige_quelle`).
2. **Two API tokens, two callers** — `SUPERCELL_API_TOKEN` (used by `Master_Auswertung_GitHub.py` directly) and `CR_API_KEY` (used by `app/cr_api.py` on Render). Don't unify without checking both deploy targets.
3. **Keep German strings German.** User-facing messages, variable names like `rueckkehrer`, log prefixes (✅ ⚠️ ❌ 🔥) are intentional.
4. **State files = deploy artifact.** Large generated files (`top_decks.json`, `player_war_decks.json` — both ~4 MB) live in git on purpose. Never `.gitignore` them.
5. **`RUN_MODE` switch** — `Master_Auswertung_GitHub.py` reads `RUN_MODE` env (default `radar`). `weekly` is what actually enforces the rules: strikes/demotions/kicks, the `score_history.csv` append, `records["clan_quality"]`, local rank, the HTML report and the email all sit behind `is_weekly_run`. The workflow derives the mode from the trigger — `schedule` (Mondays 12:00 UTC) → `weekly`, everything else → `radar`. **Never hardcode `RUN_MODE` to one value:** from April to September 2026 it was pinned to `radar` with no second trigger, so the weekly run silently never executed for five months — no warnings, frozen score history, dead trend deltas, and no error anywhere. `tests/test_seite.py::test_wochenlauf_*` guards this. The Monday timing is also load-bearing: the race ends 10:00 UTC and Supercell's `riverracelog` does not carry the just-finished race in that same moment, so an earlier run would score stale data. The catch-up window is therefore **14:00 Europe/Berlin** — deliberately the same clock time the `schedule` itself fires at (`0 12 * * 1` UTC), so the catch-up can never run earlier than the trigger it replaces.

   **The `schedule` trigger is not reliable, and is no longer the only path.** Measured 09–12/2026: the Monday run arrived 7 to 13.5 hours late (growing delay, the last two past midnight into Tuesday) and was dropped entirely on 05.10., 26.10. and 16.11. — 26.10. being the first week that should have enforced after the grace period, which is why it looked like the rules never took effect. The 10-minute runs are reliable because they come from cron-job.org via the dispatch API, so they now carry the weekly run too: `wochenlauf_faellig()` escalates a `radar` run to `weekly` when the window is open (Monday ≥ 12:00 Europe/Berlin) and the current ISO week has no weekly run booked. A missed trigger now costs ten minutes instead of a week.

   This stands entirely on the week key, so **keep `gleiche_woche()` between `last_strike_week` and `kriegswoche()`.** `strikes.json` stores `(2026, 50)` as `[2026, 50]`, and `list != tuple` is always `True` in Python — the original guard therefore never held, every weekly run re-applied measures, and a naive catch-up would have enforced on every 10-minute run. A nachgeholt run also writes `RUN_MODE_EFFEKTIV=weekly` to `$GITHUB_ENV` so the commit message says `🗓️ Wochenauswertung (nachgeholt)`; without it the history would hide the catch-up, and those commit messages are what made the outage provable in the first place.
6. **Timezone for week-boundary logic is `Europe/Berlin`** (via `zoneinfo`). Don't switch to naive `datetime.now()`.
7. **Don't collide with cron commit message** — GitHub Action commits as `📊 Automatische Clan-Auswertung + Full Auto`. Use a different message style for human commits.
8. **One metric, one definition — the batch computes, the API reads.** Two numbers drifted apart under the same name until 12/2026. The 🔥 streak: the page required all 16 decks in every countable war, `app/services.py::compute_streak` required `score >= 100` — never reached by anyone (highest of 278 history entries: 94.67; 100 needs 225 fame/deck), so 33 players wore the badge on the page and nobody had a streak in the API. Clan battle quality: the page pooled `sum(fame) / sum(decks)` of the displayed war, the API averaged each player's historical fame-per-deck — different formula, different period, same name. Both are now computed once in `Master_Auswertung_GitHub.py` and exported (`streak` in `player_stats.json`, the clan figures in **`clan_kennzahlen.json`** via `app/data.py::load_clan_kennzahlen`); `compute_streak` is gone and `tests/test_services.py` fails if it returns. Don't recompute an exported figure in a route. **The same name, three thresholds:** the 🟢🟡🔴 dot existed in three versions — website `trend_dots` on the deck ratio per war (🟢 at ≥ 90 % decks), `app/services.py::compute_trend` on the score at `TIER_SOLIDE` (75), and `app/routes/player.py` on the score with a hardcoded 80 (that is `SMART_STARK_THRESHOLD`, no tier value). Score 75–79 was therefore green in the trend and yellow in the war history — same week, same player, same API. The score dot now comes from `app/services.py::score_ampel` only; the website's dot deliberately measures the deck ratio and says so in the legend. `tests/test_api_korrekturen.py::test_score_ampel_ist_in_beiden_endpunkten_gleich` pins it. **And a legend is a definition too:** the streak legend still read “Mehrere Wochen 100% Score” after the criterion had been replaced — the very unreachable condition that caused the rewrite. The minimum now lives in `STREAK_MIN_KRIEGE` and the legend interpolates it (`test_streak_legende_beschreibt_die_geltende_regel`).

9. **The joining war is not countable — everywhere.** `bewerte_deck_quote` skips a war the player joined mid-way (they could not have played 16 decks), and since 12/2026 the score and the table use the same basis, not `wars_in_history_window * 16`. Before that the two disagreed about the same player: 2 decks on entry then 16/16 gave deck quota 100 % and score 48.33 — below `STRIKE_THRESHOLD`, with every playable deck played. Pup protection does not absorb this; `MIN_PARTICIPATION = 1` covers only the very first war. `tests/test_seite.py::test_beitrittskrieg_zaehlt_im_score_genauso_wie_in_der_deckquote` pins it, and `bewerte_deck_quote` must stay **before** the score block or `deck_quote` does not exist there yet.

10. **The promotion rule lives in `app/promotion.py` — nowhere else.** Member → Elder needs exactly two things: `PROMOTION_FAME_MIN` fame in the **running** war, and no active warning. It stood four times in the repo in three versions until 12/2026: the website checked only the fame, so a member with 2800 fame **and** a warning got "➔ BEFÖRDERN" and a warning at the same time (reproduced); the API additionally demanded 50 donations, the pipeline did not — the same person was eligible on the page and not in the API. **Donations are deliberately not a hurdle**: they are a separate contribution, and nobody should fail at 49 instead of 50. `PROMOTION_DONATIONS_MIN` stays in config for display only. **And no caller may skip the war-state check:** `fame` in `player_stats.json` is always from the last run, so on a training day the previous war's fame passed as current performance. `krieg_laeuft` is therefore a required argument, exported by the batch into `clan_kennzahlen.json` and read by `app/services.py::krieg_laeuft_jetzt`; the pipeline gets it through `_prefetch.json`. `tests/test_services.py::test_befoerderungsregel_ist_fuer_alle_dieselbe` greps the repo for a hand-rolled `PROMOTION_FAME_MIN >=` comparison. **And the gate itself asked the wrong source.** `_krieg_laeuft` read `race_state_de == "Clankrieg"`, which is wrong twice over: the **Colosseum** is a war phase too — the export builds the live fame column for it (`period_type in ("warDay", "colosseum")`), so the fame was correct and current while the recommendation stayed silent, measured at 2800 fame; that is roughly every fourth week, for a whole week, with nothing looking broken. And `race_state_de` comes from a **second** `currentriverrace` call: if the call that builds the live column fails (timeout, 503) and the one for the phase does not, there is no `s_zzzcurrent_fame`, `fame_spalte` slides to the last **finished** war, and its fame counted as current performance — both failures are only logged. The gate is now `fame_spalte == LIVE_FAME_SPALTE`: phase and number come from the same call and cannot diverge. The phase names live in `KAMPFTAG_ZUSTAENDE` / `KAMPF_PERIOD_TYPES` and the live key in `LIVE_RACE_ID`, because the bug was exactly that `ist_kampftag` asked for both phases and `_krieg_laeuft` for one. `race_state_de` stays correct for *display* (radar hint, daily goal) — what it must not decide is whether a number is current. `test_kolosseum_zaehlt_als_laufender_krieg`, `test_ohne_live_daten_keine_empfehlung` and `test_kampfphasen_stehen_nur_in_der_config` pin all three. The page's rule text claimed "Dieser Score ist die Grundlage für Verwarnungen und Beförderungen" — wrong since 08/2026; `test_seite_nennt_die_beiden_befoerderungsbedingungen` pins text to rule.

11. **No countable war → no score.** `score_bewertbar = deck_quote["moeglich"] > 0`. Whoever was only in the clan for the war they joined — or, after a break, only for the war they returned in — never had 16 decks available, so any score is an artefact of the entry date, not performance. Measured: a newcomer who played **both** of their two available decks pulled the clan average from 93.33 % to 56.66 % and the assessment from STARK to KRITISCH. Such players get the tier `🌱 Noch nicht bewertbar` and are excluded from `clan_avg`, the Wochenform traffic light, `low_score_count`, `kurz_vor_aufstieg`, the `score_history.csv` append (it feeds the trend deltas — an artefact there would become an invented "+30" next week) and from strikes. **Pup protection does not cover this**: it hangs on `wars_in_history_window`, and a returner has several. Pooled figures (fame and decks of the running war) deliberately stay in — those are per-deck, not per-person. **Careful with the tier string:** the tier blocks match `p["tier"] == tier_name` by characters, so the 🌱 prefix must be identical in both places; without it the player silently vanished from the public table. `test_jeder_spieler_hat_einen_block` guards that.

12. **Player tag normalization** — always go through `app/utils.py::normalize_tag` (URL-encoded `%23` ↔ `#` is a frequent footgun). The batch had its own `normalize_player_tag` that only uppercased: no leading `#`, no `%23` decoding. It worked solely because the CSV tags already carry the `#` (all four keys in `strikes.json` do) — one row without it would have filed a warning under a key the API can never find. It now delegates; the name stays bound for existing callers (`test_batch_normalisiert_tags_wie_die_api`).
13. **Never push without explicit user review.** No PRs without approval.
14. **No third-party requests from the public page.** Fonts are self-hosted in `fonts/`; never reintroduce a Google Fonts `@import` or hotlinked image (visitor IPs would go to a third party — the reason it was removed in 08/2026). The only remaining external load is Supercell's card images in the Decks tab, and it is declared in the privacy policy.
15. **Public shortcomings: one named exception, everything else stays private.** Donation flags (📦/💤) and warning badges (❌) are computed but must not be rendered next to player names in the public table — they belong in the leadership area. Reporting a clan-wide average is fine; putting a person on display is not. **The exception, decided by the clan lead on 22.09.2026:** unplayed decks are public — the 🎯 marker in the deck column plus the `🎯 Offene Decks` filter, driven by `data-offen` on each `<tr>`. Kept deliberately factual rather than accusatory (no ❌, no red, just a tooltip with the numbers): the point is to remind, not to shame. Players on registered vacation are exempt — `is_urlaub` clears `auffaellig`, because the rule book already takes them out of the clan values. Don't extend the exception to further metrics without the clan lead's say-so, and don't delete it as a "rule 15 violation" — it *is* the rule now. **The measure recommendation (12/2026) is the counter-example:** `➔ BEFÖRDERN` stands publicly next to the role because it is praise; the `⚖️ Maßnahmen-Empfehlung` card is its mirror image and therefore lives **only** inside the encrypted leadership block (`test_massnahmen_empfehlung_steht_nicht_in_der_oeffentlichen_seite`). The same asymmetry decides the next such question: a recommendation that praises may be public, one that names a shortcoming may not.
16. **The repo is public and the cron commits `index.html`.** Anything written into that file in plaintext is permanently readable by anyone, including via git history — hiding it with `display:none` or an unguessable filename is not protection. The leadership area (donation flags with names, chat and farewell texts) is therefore built as a string, encrypted with `encrypt_admin_block` (AES-GCM, key from `ADMIN_PASSPHRASE` via PBKDF2) and embedded as ciphertext only; the browser decrypts it after the leader enters the password. If `ADMIN_PASSPHRASE` is unset the block is omitted entirely — never emit it in plaintext. **The page is not the only public surface.** On a weekly run the batch printed `mail_chat_text` in full — the farewell and demotion messages *with player names* — into the GitHub Actions log, which is publicly readable for a public repo. Exactly the content the leadership block encrypts, leaking past the encryption through `print()`. It now logs a line count only; `test_leitungstexte_landen_nicht_im_lauf_log` walks the AST and fails if `mail_chat_text`, `chat_blocks`, `admin_inner_html`, `massnahmen_card_html` or `top_leecher_html` ever reach a `print()` again.

17. **The warning rule lives in `app/verwarnung.py` — and it carries the protections.** The batch gated measures on four conditions (not on vacation, `score_bewertbar`, `wars_in_history_window > MIN_PARTICIPATION`, plus `karenzzeit_aktiv()`); `app/services.py::build_warning_candidates` checked exactly one — `score < STRIKE_THRESHOLD`. Reproduced: a player on registered vacation (score 12), a newcomer under pup protection (20) and a returner without a countable war (8) all stood in the API's warning list, and **none of them would be warned by the website**. That list is not cosmetic — it travels through `_prefetch.json` into `full_auto.py` and becomes STRIKE / STRIKE_ESKALATION. The API also had no idea the grace period existed, so for the whole of `STRIKES_AUSGESETZT_BIS` it reported warnings the batch deliberately did not apply. Both callers now use `verwarnungs_gruende(...)`, and `karenzzeit_aktiv` moved out of the batch into the same module. **This needs two fields in `player_stats.json`:** `is_urlaub` and `score_bewertbar` must be exported by the batch *and* passed through `build_players_enriched`, or the `.get()` defaults silently restore the old behaviour — `test_schutzfelder_kommen_aus_der_zustandsdatei` checks the second half. **`karenzzeit_aktiv` reads `config.STRIKES_AUSGESETZT_BIS` at call time, not the imported name**, so there is one place to set it; the autouse fixture `karenz_unberuehrt` in `tests/test_seite.py` restores it after every test, because the patch is global now and a leaked `"2099-12-31"` would disarm every measure test without failing itself (`test_zz_stichtag_bleibt_unveraendert` proves the fixture works). **The measure itself is now in the same module:** `massnahme_fuer` decides `None` / `"degradierung"` / `"rauswurf"`, and the batch no longer tests `raw_role in ["leader", "coleader", "elder"]` itself. `commander_mode.py` decided the same removal by `score < KICK_THRESHOLD` (40) **with no protection at all** — a real run recommended removing a player on vacation (score 12), a newcomer under pup protection (20) and a returner without a countable war (8), and did *not* list the member at score 45 whom the weekly run actually puts on the farewell list. Both directions wrong. **`KICK_THRESHOLD` is not the kick line** — the batch acts from `STRIKE_THRESHOLD`, so 40 was a second threshold nothing enforced; it stays in config for display and `test_kickgrenze_steht_nur_an_einer_stelle` greps the AST for a new comparison against it. Whether the farewell should start at a lower score than the warning is a rule question for the clan lead — it is now one line in `app/verwarnung.py`, not three places. **An unknown or empty role gets no measure**: the old batch code reacted to `raw_role == "member"` and silently ignored everything else, so a rule that answers "rauswurf" by default would be the most expensive possible reading of a data glitch (`test_unbekannte_rolle_fuehrt_zu_keiner_massnahme`).

18. **Don't invent a number to fill a gap.** `app/routes/war.py::war_status` fell back to `150` fame per deck when no deck had been played yet, and projected the race outcome from it — on a war-day morning the forecast looked computed but rested on nothing. Same class as the `periodPoints or sum(fame)` fallback. The forecast now returns `moeglich: false` with `None` values and says so (`test_prognose_ohne_gespielte_decks_erfindet_keine_zahl`). A missing basis is a statement, not a default value. Same for `clan_resp.json().get("members", 50)`, which invented a member count — it now counts the delivered `memberList`. The forecast's own numbers (`160` fallback, clamp `75`–`250`) stood identically in the batch and in `app/routes/war.py` with no shared source; they are now `PROGNOSE_EFF_RUECKFALL` / `_MIN` / `_MAX`.

19. **Every rule needs both directions.** There was a promotion recommendation (`➔ BEFÖRDERN`, "Fast im grünen Bereich") but no measure recommendation: on the other side a text only appeared *after* the weekly run had already booked the consequence, so nobody could see who was heading there. `app/verwarnung.py::massnahmen_details` is now the mirror of `app/promotion.py::befoerderungs_details` and feeds three places: the `⚖️ Maßnahmen-Empfehlung` card in the encrypted leadership block, `/player/{tag}/massnahmen-status` (mirroring `/promotion-status`), and the extra fields in `/warnings`. It answers in three groups — **due now**, **just above the line** (`VORWARNUNG_BAND`, the counterpart to `AUFSTIEG_BAND`, which was a bare `8` in the code), and **protected, with the reason named**. That last group is deliberate: a recommendation that silently omits someone looks like a bug, so it says "would be a farewell, but registered as on vacation". `decks_bis_zur_grenze` computes the actionable number — how many decks are missing — **backwards through the same score model**, so recommendation and rating cannot drift; it returns `None` rather than a plausible-looking figure when the old score model is active. `test_fehlende_decks_sind_minimal_und_ausreichend` checks that the number both suffices and is minimal (one fewer never does).

## Patterns

### State-file access through `app/data.py`

```python
from app.data import load_strikes_raw, load_player_stats
# not: json.load(open("strikes.json"))
```

`app/data.py` centralizes paths (`STRIKES_PATH`, `RECORDS_PATH`, …) and provides graceful fallbacks (`load_json(path, default)`).

### Mode-script contract

Each pipeline mode script:
1. reads `_prefetch.json` (written by `prefetch.py`),
2. classifies / transforms,
3. writes `<name>_output.json`.

Adding a mode = new script writing `<name>_output.json` + register in `merge_outputs.py` + `run_pipeline.py::STEPS` + workflow YAML steps.

### Threshold consumption

```python
from config import STRIKE_THRESHOLD, PROMOTION_FAME_MIN
```

The FastAPI `/config` endpoint re-exports these so the frontend can't drift.

## Quick Reference

| Need | Path |
|------|------|
| New FastAPI endpoint | `app/routes/<topic>.py` (existing: clan, player, war, analytics, coaching) |
| Cross-route business logic | `app/services.py` |
| State-file read helper | `app/data.py` |
| Live Supercell call | `app/cr_api.py::cr_api_get` |
| Threshold / score boundary | `config.py` (only) |
| New pipeline mode | `<name>_mode.py` + entry in `merge_outputs.py` + `run_pipeline.py::STEPS` + workflow YAML |
| Cron schedule / env wiring | `.github/workflows/main.yml` |
| Static page / dashboard markup | `index.html`, `datenschutz.html`, `impressum.html` |
| Legal page generation | `Master_Auswertung_GitHub.py::build_legal_pages` / `write_static_legal_pages` |

## External Systems

| System | Used for | Touched in |
|--------|----------|------------|
| **Supercell CR API** (via `proxy.royaleapi.dev`) | Clan, members, river race, war log, battle log, player decks | `Master_Auswertung_GitHub.py` (token `SUPERCELL_API_TOKEN`), `app/cr_api.py` (key `CR_API_KEY`) |
| **GitHub Actions** | 10-minute cron + commit/push of state files | `.github/workflows/main.yml` |
| **Render** | FastAPI deploy (`clan-gpt-api.onrender.com`) | `api.py` OpenAPI server URL pinned here. **The public page does not depend on it.** It used to: `prefetch_warlog.py` fetched the war history per player (50 requests) from this API, which fetched it from Supercell in turn — while `Master_Auswertung_GitHub.py` already had the whole `riverracelog` in hand. When the Render instance sat on `suspended` (HTTP 503) from early October to mid-December 2026, the page showed "Keine Kriegsdaten vorhanden" for all 50 players for two months, and the script overwrote the cache with zeros on every failed Monday. `baue_warlog_cache()` now builds `warlog_cache.json` locally from that same log, every run, with no network call of its own — `tests/test_seite.py::test_warlog_cache_braucht_keinen_fremden_dienst` checks the AST for that. Don't reintroduce a per-player HTTP round trip for data the run already holds. **The war history is filtered twice**, because the `riverracelog` carries everyone who played in the last ten races, former members included: `baue_warlog_cache(races, erlaubte_tags)` keeps only current members without a website opt-out, and `generate_html_report` drops any tag that has no table row before embedding (the cache file on disk can be older than the run). The first unfiltered run wrote 83 players, 33 of them with no row — their war stats sat invisibly but permanently in the public `index.html` and in git history. `test_warlog_cache_laesst_ehemalige_draussen`, `test_warlog_cache_achtet_auf_das_opt_out` and `test_seite_bettet_nur_spieler_mit_zeile_ein` guard both barriers. |
| **SMTP (`EMAIL_*` secrets)** | Weekly report email | `Master_Auswertung_GitHub.py::sende_bericht_per_mail` (only `RUN_MODE=weekly`) |
| **GitHub Pages (`CNAME` → `clan-hamburg.de`)** | Static frontend hosting | `CNAME`, `index.html` |

## Docs Index

| Path | Purpose |
|------|---------|
| [`docs/code-architecture.md`](docs/code-architecture.md) | Full file map, data flow, batch vs. API split, state-file schemas, where-to-put guide. **Read before adding features.** |

When the deeper file changes (new package, new state file, new system integration), update `docs/code-architecture.md` and bump the relevant CLAUDE.md section.
