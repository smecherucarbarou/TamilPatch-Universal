# Changelog

All notable changes to **TamilPatch Universal** will be documented in this file.

## [1.1.2] - 2026-12-22

### Removed
- **Native Tamil script output**, its font dependency, and five unused Python packages. Tanglish is the supported Tamil output.

### Fixed
- **Interface**
  - Dialog buttons and game cards are no longer cut off on high-DPI displays; pages scroll when they do not fit.
  - Errors in background work are shown, and their buttons become available again.
  - Pages can be changed freely while preparing, translating or building; only one job runs at a time.
  - Preparing the catalog no longer freezes the window.
  - An existing output folder gets a new subfolder instead of a failed build.
  - Closing the app or cancelling stops `llama-server` immediately.
- **Model download**
  - The progress bar shows connecting, downloading and verifying. Downloads can be cancelled and resumed.
  - Corrected the Qwen3.5 9B checksum, which made that model impossible to install.
- **Translation safety**
  - Preparing the catalog with your own patch installed no longer replaces translations.
  - When game text changes, manual translations are kept and marked `needs_review`.
  - Loading a database checks that it belongs to the selected game, asks first, and backs up the current catalog.
- **Translation and build**
  - One slow or failing row no longer stops the whole job, and names may change position in a sentence.
  - A build with no usable translations fails with an explanation, and a failed build can be retried in the same folder.
- Portable mode finds its data next to the executable, whatever folder it is started from.

### Added
- Paging, scrolling and a `needs_review` filter in the Advanced Editor.

## [1.1.1] - 2026-12-20

### Fixed
- **Game Card Click Selection (`src/tamilpatch/ui/app.py`)**:
  - Recursively bound `<Button-1>` click handlers to all child labels, badges, and frames inside each Step 1 game card so clicking anywhere on a card (such as **Resident Evil 3 Remake**'s title, badge, or summary text) reliably selects it.
  - Added a GUI regression test (`test_game_card_descendants_bind_click`) to ensure all card descendants retain click bindings.

## [1.1.0] - 2026-12-19

### Added
- **RE Engine `0x04030111` (33-Language) Format Support (`src/tamilpatch/engines/re_engine/vendor/REMSG.py`)**:
  - Extended pure-Python MIT `REMSG_Converter` integration to parse and round-trip the Resident Evil 3 Remake PS5 Next-Gen update MSG revision (`0x04030111`).
- **Clean-Room KPKA v4 Reader & Additive `.pak` Patch Writer (`src/tamilpatch/engines/re_engine/pak.py`)**:
  - Reads KPKA v4 archive inventories and writes non-destructive additive patch `.pak` files (`re_chunk_000.pak.patch_*.pak`) without modifying stock game archives.
  - Supports **Emulator-Verified (KytyPS5)** workflow for **Resident Evil 3 Remake (PS5 — PPSA03952 v01.000.004)**. Physical PS5 hardware remains untested.
- **Cross-Version GUID Precedence & Mirroring**:
  - Deduplicates superseded `.msg` entries so newer `0x04030111` resources take precedence over legacy `v17` in catalog coverage statistics, while mirroring updates across both revisions in the generated patch `.pak`.

### Fixed
- **Category Classification Refinements (`_infer_category`)**:
  - Reclassified `GameHelp_*` → `objective`, `emo_pl*` / `common_pl*` → `dialogue`, `Tips_*` → `tutorial`, `Map_*` → `map`, and `#Rejected#` debug placeholders → `internal`.
- **Source-Native Unicode Preservation (`src/tamilpatch/core/text_validation.py`)**:
  - Preserves glyphs already present in the source string (e.g., `α`, `β`, `γ`, `→`, `←`, `↑`, `↓`, `・`, `•`) while continuing to reject hallucinated foreign or invisible characters (`\u200b`, `\u200c`, `\t`, non-native scripts).
- **CRLF & Pure-Token Validation Fixes**:
  - Improved handling of CRLF line breaks and pure-token/placeholder entries without weakening strict validation rules.

### Notes
- **Red Dead Redemption (`PPSA30528 v01.002.000`)** regression parity preserved.
- Planned RE Engine profiles (RE2R, RE4R, RE Village, RE Requiem, Pragmata) remain declarative stubs.

## [1.0.1] - 2026-12-15

### Fixed
- Declared missing runtime dependency `"zstandard>=0.23.0; python_version < '3.14'"` in `pyproject.toml` so Python 3.11–3.13 installations work cleanly without global packages.
- Bundled `zstandard` hidden import in `scripts/build_windows_release.py` when building portable executables on Python < 3.14.
- Verified full GitHub Actions CI matrix (Windows + Ubuntu, Python 3.11/3.12/3.13) and Windows portable release workflow green.

## [1.0.0] - 2026-12-15

### Added
- **Universal Core Architecture (`tamilpatch.core`)**:
  - Typed `GameAdapter`, `GameProfile`, `CatalogEntry`, `PlatformCapabilities`, and `BuildArtifact` interfaces.
  - SQLite Translation Memory v2 (`TranslationDB`) with WAL mode, deduplication cache, entry history, and non-destructive backward-compatible migration for legacy RDR1 databases.
  - Configurable glossary engine, token/placeholder protection, subtitle readability checks, and CSV/JSON import/export.
  - Windows extended-length path handling (`\\?\`), atomic file writes, backup/recovery, and structured JSONL diagnostics.
- **Universal Dependency Preflight (`tamilpatch.dependencies`)**:
  - Declarative `DependencySpec` tiers separating `build_existing`, `translate_new`, `native_font`, and `optional` dependencies.
  - Immediate pre-build checks with SHA-256 verification, persistent user-selected paths (`Locate File...`), official acquisition links, and consent-gated downloads.
  - Permanent fix for the late `MagicRDR_v1.3.10.zip` failure and strict zero-model guarantee when building from existing translations.
- **Offline AI Translation (`tamilpatch.translation`)**:
  - Configurable local GGUF model manager (Gemma 4 E4B default, Qwen3.5, Qwen3, Agaram, Tamil-LM) with `llama.cpp` CUDA/CPU auto-detection and fallback.
  - Explicit user consent dialog showing download size, disk space, and license before downloading models.
  - Resumable batch translation jobs with pause/resume, context-aware dialogue prompting, and ETA reporting.
- **RAGE Engine — RDR1 PS5 Adapter (`tamilpatch.engines.rage`)**:
  - Preserves verified `PPSA30528 v01.002.000` support, Tanglish & Native Tamil workflows, stock font layout checks, and byte-identical 40,508-entry regression parity.
- **RE Engine Backend (`tamilpatch.engines.re_engine`)**:
  - First reusable non-RAGE localization backend integrating MIT-licensed `REMSG_Converter` (`4289554cd0`).
  - Supports `.msg.12` through `.msg.23` with GUID/hash/attribute preservation, RE Engine tag validation, lossless no-edit round-trip, and semantic verification.
  - Declarative `re3_remake` profile (Resident Evil 3 Remake) with clean PC loose-file export (`natives/STM/...`).
- **Modern Desktop GUI (`tamilpatch.ui`)**:
  - Guided 6-step wizard with Game Cards, accurate platform badges, Light & Dark themes, high-DPI support, Dependency Preflight modal, Model Consent modal, Advanced Translation Editor, Coverage Dashboard, and one-click Diagnostics.
- **Packaging & CI**:
  - `pyproject.toml`, dependency lockfile, Windows one-click launcher, portable Windows release ZIP builder with SHA-256 checksums, and GitHub Actions CI/Release workflows.
