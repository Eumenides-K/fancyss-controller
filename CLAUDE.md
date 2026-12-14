# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

FancySS Controller — a Windows desktop client (PySide6/Qt, Python 3.13+) that manages the [FancySS](https://github.com/hq450/fancyss) proxy plugin on ASUS Merlin/官改 routers over SSH. It only calls the router's native FancySS scripts/tools — it never reimplements any proxy or speed-test logic in the client. Built and verified against TUF-BE3600 + FancySS 3.5.30 + dbus schema 2; other devices/versions are unverified.

Comments, log messages, and user-facing strings throughout the codebase are Chinese — match that convention when editing existing modules.

## Commands

```powershell
# Setup (Windows)
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt          # runtime
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt     # pytest

# Run (auto UAC-elevates; generates config.yaml on first run)
.venv\Scripts\python.exe main.py

# Tests — all pass without any router (ScriptedSsh fakes the SSH layer)
.venv\Scripts\python.exe -m pytest                                  # full suite
.venv\Scripts\python.exe -m pytest tests/test_fancyss_adapter.py    # single file
.venv\Scripts\python.exe -m pytest -k switch                       # by keyword

# Dev helper: capture dashboard/nodes/settings screenshots after startup (read-only)
.venv\Scripts\python.exe main.py --screenshot .temp\shots

# Build (same script CI uses; PyInstaller pinned at 6.22.3)
scripts\build.ps1                     # onefile + offscreen smoke + zip
scripts\build.ps1 -Mode onedir -Version 1.0.0 -SkipSmoke
```

CI (`.github/workflows/release.yml`): pushing a `v*` tag builds a win-x64 + win-arm64 matrix and creates a GitHub Release; `workflow_dispatch` only uploads artifacts. There is no separate lint step configured.

## Architecture

Request flow: `main.py` → `MainWindow` → `TaskWorker` (QThread) → `ConnectionService` (pure Python, no Qt) → `FancySSAdapter` → `SshClient`/`ParamikoSshClient` → router.

- **`main.py`** — entry: admin-elevation guard (`utils/elevation.py`, escape hatch `FANCYSS_NO_ELEVATE=1`) → config load (missing file → gateway auto-detect + default create) → logging → `QApplication` + theme → `MainWindow`.
- **`app/`** — `config.py` (YAML load/save, `ConfigError` on syntax/validation failure, `update_theme_in_file` for comment-preserving single-field writes), `state.py` (`AppState` QObject — the single source of truth connecting state to UI via Qt signals), `constants.py` (all remote paths and timeout tiers).
- **`core/ssh_client.py`** — dual transport behind one interface: `SshClient` (subprocess system OpenSSH, key auth, `BatchMode=yes`) and `ParamikoSshClient` (password auth, password via lazy provider, `RejectPolicy` host keys). `SshResult` + typed exceptions (`SshAuthError`, `SshConnectError`, `SshTimeoutError`, …) classified by `classify_ssh_failure`. No persistent connections; each command is an independent session.
- **`core/fancyss_adapter.py`** — the **only** place allowed to construct FancySS remote commands. Adapting to a new FancySS version means editing this layer (README explicitly frames it this way).
- **`services/connection_service.py`** — orchestration without Qt: `probe_connection` → `detect_environment` → `fetch_dashboard` / `switch_node` / speed-test start-poll-cancel. UI never calls the adapter directly.
- **`workers/task_worker.py`** — generic `TaskWorker(QThread)`; `MainWindow._workers` owns instances so they aren't GC'd; all remote ops are mutually exclusive (a busy flag gates re-submission).
- **`ui/`** — `main_window.py` (sidebar + page stack + startup sequence + session password memory), `pages/` (dashboard / nodes / settings), `theme.py` (design-token dict `T` mutated in place on theme switch; `ThemeController` handles light/dark/auto), `components/`, `icons.py`, `fonts.py`.
- **`models/node.py`** — `Node`, `TestStatus`/`ProxyState` enums, and pure parsing functions (`parse_node_list_json`, `parse_xray_address`, webtest line parsing). `node_query.py` complements it.
- **`utils/`** — `credentials.py` (SSH password via Windows DPAPI through ctypes → `credentials.dat`; non-Windows imports safely and degrades), `gateway.py` (`route print` parsing, GBK-aware), `elevation.py`, `autostart.py` (HKCU Run registry key), `paths.py` (frozen-vs-source root resolution — config/logs live beside the exe when packaged), `logger.py`.

## Non-negotiable conventions (from Phase 0 real-device findings, encoded in the adapter)

- **Never trust command outcome**: every state-changing operation (switch / start / stop / test) is followed by an independent re-verification connection; success is judged by actual router state, not stdout or exit code (backgrounded commands and `kill`-based stops lose stdout).
- **Node switching** uses `dbus fss_node_current` as the authoritative current-node key; on verification failure it auto-rolls back to the original node (`_rollback_node`).
- **Latency** exists only in `/tmp/upload/webtest.txt`, merged into node JSON client-side; a webtest value of `0` means UNKNOWN, never "0 ms".
- **`stop_proxy` does not touch `ss_basic_enable`**; proxy running state is verified by process + SOCKS port check (`XRAY_SOCKS_PORT = 23456`), two independent states.
- **All remote paths are absolute** (`/koolshare/...`) — the router's default PATH excludes `/koolshare/bin`.
- Batch speed test entry is `ss_webtest.sh` (`ws_start_batch` etc.); `webtestctl`/`webtest-tool` are internal backends the client must not call. Only one speed test at a time (`SpeedTestBusyError`).
- Password never enters `config.yaml`; with "remember password" it is DPAPI-encrypted in `credentials.dat` (bound to host+username; mismatch → treated as invalid). Session-only otherwise.
- **Platform guards**: `credentials`, `autostart`, `elevation`, `gateway` modules must import cleanly on non-Windows and degrade gracefully (raise user-facing errors or no-op) — a macOS distribution is anticipated.
- UI never blocks: every remote operation runs on a `TaskWorker`; the UI layer only handles signals.

## Testing notes

- `conftest.py` autouse-fixture mocks `app.config.detect_default_gateway` (keeps tests deterministic, no subprocess); override inside a test body if you need real behavior. Tests of `utils.gateway` itself are unaffected.
- Adapter/service tests use `ScriptedSsh` (a `SshClient` subclass replaying scripted `(expected_substring, stdout, rc)` results and asserting on the exact command string) — never touch a real router.
- Run the full suite after touching the adapter; the README points new contributors there first because it is the seam for new FancySS versions.
