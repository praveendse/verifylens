# Platform: Health, Startup, Database, Backups, Frontend Serving
Status: Draft (from code at `846e4cd`; not yet reviewed)

## Goal
The app starts only when it is configured safely, keeps its data safe across
upgrades, reports the status of the services it depends on, and serves the
React build from the same origin as the API under a strict Content Security
Policy.

Code: `app/main.py`, `app/config/`, `security/secrets.py`, `app/infra/db/`,
`app/services/health_service.py`, `app/frontend.py`, `app/api/security_headers.py`,
`scripts/backup_db.py`.

## Requirements

| ID | Requirement | Status / tests |
|---|---|---|
| PLT-01 | `GET /api/v1/health` needs no auth and returns `{status: "ok", message}`. | Not tested by name (check `test_api`) |
| PLT-02 | `GET /api/v1/health/systems` needs a signed-in user and returns the `api`, `database`, `gemini` and `wikipedia` components, each with `status` (`ok` or `down`), `latency_ms` and an optional `detail`. Overall status is `ok` only if every component is `ok`; otherwise it is `degraded`. Only admins get the component list; other users get `components: []`. The UI pill says **Active** (everything ok) or **Inactive** (degraded or unreachable), and "Checking…" / "Status unavailable" / "Status unknown" while there is no result; what is wrong ("<part> isn't working") is in the note. Only admins can open the details dropdown, which shows the note; other users see the pill alone, with the note as its hover text. | Tested: `test_requires_authentication`, `test_returns_component_statuses_when_signed_in`, `test_normal_user_gets_overall_status_only`, `test_overall_ok_only_when_every_component_ok`, `systemStatus.test.jsx` |
| PLT-03 | The Gemini and Wikipedia checks run in parallel with a 5 s timeout and are cached for 60 s. The Gemini check looks up the model's metadata, so it uses no tokens. A missing key shows as down without a network call. The `detail` field shows only a coarse, safe reason (never keys or upstream response bodies). | Tested (mocked): `test_external_checks_are_cached_within_ttl`, `test_gemini_without_api_key_is_down_without_network`, `test_wikipedia_unreachable_reports_safe_detail`, `test_database_check_passes_against_app_engine` |
| PLT-04 | The app refuses to start unless `JWT_SECRET_KEY` is at least 32 chars. A missing `GEMINI_API_KEY` only logs a warning. Secrets are read in this order: environment variable, then `.env`, then files in `SECRETS_DIR` (default `/run/secrets`, used only if it exists). | Tested: `test_app_refuses_to_start_with_weak_jwt_secret`, `test_app_starts_with_valid_secret`, `test_missing_gemini_key_only_warns`, `test_secret_can_come_from_a_secret_file`, `test_environment_variable_beats_secret_file`, `test_secrets_dir_only_used_if_it_exists` |
| PLT-05 | Startup schema upgrades only **add** things: missing tables and missing columns (with defaults). Running them again is safe. Dropping, renaming or changing a column type is never done automatically. | Tested: `test_schema_upgrade_adds_columns_to_old_database` |
| PLT-06 | SQLite runs in WAL mode with `busy_timeout = 5000 ms`. The database file is at `DATABASE_PATH`, which must be on a local disk. | Not tested directly |
| PLT-07 | **Single process only.** SQLite allows one writer and the rate-limit counters live in memory. Deployment must run one worker. | Constraint, not testable. Documented in README and DEPLOY.md |
| PLT-08 | `scripts.backup_db` makes a consistent online backup that includes writes still in the WAL. It keeps the newest N backups (N ≥ 1) and exits non-zero if the source is missing. | Tested: `test_backup_includes_uncheckpointed_wal_writes`, `test_keeps_only_newest_n`, `test_missing_source_fails_with_exit_code`, `test_rejects_keep_zero` |
| PLT-09 | When `frontend/dist/index.html` exists, FastAPI serves it at `/`. `/assets` is served as static files. Unknown non-API paths fall back to `index.html` with `Cache-Control: no-cache`. Unknown `/api/...` paths stay JSON 404s. Files outside `dist` are never served. If there is no build, nothing is mounted. | Tested: `test_serves_index_and_assets`, `test_unknown_page_falls_back_to_index`, `test_api_routes_win_and_unknown_api_is_json_404`, `test_cannot_read_files_outside_dist`, `test_nothing_mounted_when_not_built` |
| PLT-10 | The old unauthenticated Task 02 route `GET /report` is gone and not listed in OpenAPI. | Tested: `test_legacy_report_route_is_removed`, `test_report_not_in_openapi_schema` |
| PLT-11 | Tests never touch `data/`. Each test uses a temporary database and fake or stubbed external services. | Verified by `tests/conftest.py` |
| PLT-12 | A clean install from `backend/requirements-prod.txt`, a Docker image build and the container starting. | **Not verified** |
| PLT-13 | **Content Security Policy.** Every HTTP response (page, static file, API, error, 404) carries this `Content-Security-Policy` header: `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://*.wikimedia.org; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`. The browser then runs only script files from this origin (no inline or injected scripts, no `eval`), shows images only from this origin, `data:` URLs (CSS icons) and Wikimedia (report images are on `thumb.wikimedia.org` and `upload.wikimedia.org`), and refuses to let any site frame the app. A response that sets its own `Content-Security-Policy` keeps it. | Tested: `test_policy_is_the_one_in_the_spec`, `test_policy_allows_no_inline_or_eval_scripts`, `test_pages_and_static_files_carry_the_policy`, `test_api_success_and_errors_carry_the_policy`, `test_route_that_sets_its_own_policy_keeps_it`, `test_real_app_sends_the_policy` |
| PLT-14 | The frontend needs no inline code, so PLT-13 needs no `'unsafe-inline'`, nonce or hash: `frontend/index.html` has no `<script>` without `src`, no `<style>` element, no `style="…"` attribute and no `on…=` handler attribute. | Tested: `test_frontend_index_has_no_inline_code`, `test_inline_code_finder_catches_each_kind` |
| PLT-15 | **Browser check:** with PLT-13 on, the production build served by FastAPI works in Chromium with **no CSP violations** in the console on: sign-in, verify (including a report image from Wikimedia), history, users and admin overview. | Partly verified: local run 2026-12-02 (headless Chromium, production build served by uvicorn, temporary database, real Wikipedia and Gemini; one search "Eiffel Tower"): 0 violations on all 6 views, the `thumb.wikimedia.org` image loaded, and an injected `<script>` and `onerror=` did not run (both reported as violations). **Not yet checked on the live site.** |

## Acceptance criteria
- **PLT-13** Given the app is running, when a browser loads `/`, `/assets/<file>.js` or `/api/v1/health`, then each response has the PLT-13 `Content-Security-Policy` header.
- **PLT-13** Given a script is injected into the page (for example `<script>alert(1)</script>` or an `onerror=` attribute), when the browser parses it, then it does not run and the console shows a CSP violation.
- **PLT-15** Given the production build and a signed-in admin, when they open every page and run one search, then the console shows no CSP violation and the report image is visible.

## Out of scope
Running several servers, Postgres, metrics or tracing, automatic restore.
CSP violation reporting (`report-to`), and the other security headers (HSTS,
`X-Content-Type-Options`, `Referrer-Policy`): see open question 5.
In development, the Vite server (`:5173`) serves the pages, so PLT-13 applies
there only to `/api` responses.

## Open questions
1. **Logging:** the app sets up no logging, so the audit and warning lines
   (password reset, schema upgrade, missing Gemini key) may not appear under
   default Uvicorn settings. What log format and destination are needed?
2. **Reverse proxy:** the per-IP login limit needs `--proxy-headers
   --forwarded-allow-ips` set correctly. Otherwise all users share one IP
   bucket. Who owns that setting in DEPLOY.md?
3. Should `npm audit` and `pip-audit` gate CI? Neither has been run.
4. Backups: how often, how many are kept, where they are stored off the host,
   and has a restore been tested?
5. **More security headers:** should the app (or Caddy) also send HSTS,
   `X-Content-Type-Options: nosniff` and `Referrer-Policy`? If Caddy ever
   sets its own `Content-Security-Policy`, the browser enforces both
   policies, so only one place should own it (this app, PLT-13).
