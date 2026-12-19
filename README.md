# TamilPatch Universal

**User-friendly, extensible multi-engine game localization platform for Tanglish, Native Tamil, and configurable languages.**

TamilPatch Universal is a clean, open-source desktop application designed so anyone — with zero programming or terminal knowledge — can translate, review, build, and verify game localizations offline.

![TamilPatch Universal — Light Theme](docs/screenshots/01_game_selection_light.png)

---

## Highlights

- **Guided 6-Step Desktop Wizard** — Select Game -> Platform & Language -> Prepare Localization -> Translate or Import -> Build & Verify -> Finished.
- **Light & Dark Themes + High-DPI Windows Support** — Clean, modern interface with accurate game & platform compatibility badges.
- **Universal Dependency Preflight** — Every engine adapter declares its required tools up front. Missing or mismatched tools (such as user-supplied `MagicRDR_v1.3.10.zip` for RDR1 PS5) are caught immediately at 0% progress with **Locate File...**, SHA-256 verification, and persistent path saving.
- **Zero-Model Existing-Translation Builds** — Never requires downloading multi-gigabyte AI models when building from an existing SQLite, CSV, or JSON translation catalog.
- **Offline AI Translation (Consent-Gated)** — Supports local GGUF models (**Gemma 4 E4B** default, Qwen 3.5, Qwen 3, Agaram 2.5B, Tamil-LM) via private loopback `llama.cpp` with automatic NVIDIA CUDA / CPU detection and fallback. Displays exact download size, license, and free disk space before downloading.
- **SQLite Translation Memory v2** — Crash-safe WAL database with deduplication cache, protected manual/approved edits, entry history, CSV/JSON import/export, and 100% backward compatibility with legacy RDR1 databases.
- **Safe, Non-Destructive Builds** — Always writes to a fresh external output folder, never mutates stock game installations, and verifies every generated file via independent readback.

![TamilPatch Universal — Dark Theme](docs/screenshots/04_game_selection_dark.png)

---

## Supported Games & Platforms Matrix

TamilPatch Universal **never** claims platform support without independent verification.

| Game | Engine | PC | PS4 | PS5 | Notes |
|---|---|---|---|---|---|
| **Red Dead Redemption** (`PPSA30528 v01.002.000`) | RAGE (RPF6) | Theoretical | Theoretical | **Verified** | Tanglish & Native Tamil; 40,508 entries integrated with 0 capacity overflow; requires user-supplied `MagicRDR_v1.3.10.zip`. |
| **Resident Evil 3 Remake** | RE Engine (`.msg.14` / `.msg.17` / `.msg.20` / `0x04030111`) | **Verified** | Theoretical | **Emulator-Verified (KytyPS5)** | Pure-Python MIT `REMSG_Converter` + clean-room KPKA v4 additive patch `.pak`; verified in-game on KytyPS5 emulator (`PPSA03952 v01.000.004`, **not** physical PS5 hardware verified) and PC loose-file workflows. |
| **Resident Evil 2 Remake** | RE Engine (`.msg.12` / `.msg.20`) | Planned | Theoretical | Theoretical | Declarative profile stub — awaiting individual retail resource verification. |
| **Resident Evil 4 Remake** | RE Engine (`.msg.22`) | Planned | Theoretical | Theoretical | Declarative profile stub — awaiting individual retail resource verification. |
| **Resident Evil Village** | RE Engine (`.msg.17`) | Planned | Theoretical | Theoretical | Declarative profile stub — awaiting individual retail resource verification. |
| **Resident Evil Requiem** | RE Engine (`.msg.23+`) | Planned | Unsupported | Theoretical | Declarative profile stub — awaiting retail `.msg` header verification. |
| **Pragmata** | RE Engine (`.msg.23+`) | Planned | Unsupported | Theoretical | Declarative profile stub — awaiting retail `.msg` header verification. |

---

## Architecture Overview

```mermaid
flowchart TD
    GUI["6-Step Guided Desktop GUI + Advanced Editor"] --> PIPE["Universal Pipeline Orchestrator"]
    PIPE --> PRE["Universal Dependency Preflight Engine"]
    PIPE --> DB["SQLite Translation Memory v2 (WAL, Cache, History)"]
    PIPE --> VAL["Glossary, Token Protection & Readability Validator"]
    PIPE --> AI["Offline AI Translation (Gemma 4 E4B / llama.cpp CUDA+CPU)"]
    PIPE --> REG["Engine & Declarative Profile Registry"]
    REG --> RAGE["RAGE Adapter (RDR1 PS5 RPF6 / RSC05 / UTF-16LE)"]
    REG --> RE["RE Engine Backend (MIT REMSG_Converter .msg.12–.msg.23)"]
    RAGE --> PROF["Declarative JSON Game Profiles"]
    RE --> PROF
```

![Dependency Preflight & Catalog Preparation](docs/screenshots/02_preflight_prepare_light.png)

---

## Installation

### Option 1 — Portable Windows Release (No Python Required)

1. Download `TamilPatch-Universal-v1.1.0-win64-portable.zip` and `SHA256SUMS.txt` from the [GitHub Releases](https://github.com/smecherucarbarou/TamilPatch-Universal/releases) page.
2. Verify the ZIP checksum (optional):
   ```powershell
   Get-FileHash TamilPatch-Universal-v1.1.0-win64-portable.zip -Algorithm SHA256
   ```
3. Extract anywhere on your PC (no administrator privileges required) and double-click **`TamilPatchUniversal.exe`**.

### Option 2 — Install from Source (Python 3.11+)

```powershell
git clone https://github.com/smecherucarbarou/TamilPatch-Universal.git
cd TamilPatch-Universal
py -3 -m venv .venv
.\.venv\Scripts\activate
pip install -e ".[dev]"
```

Launch the desktop GUI:
- Double-click `scripts\Launch-TamilPatch.bat`, **or**
- Run `tamilpatch-gui` (or `tamilpatch`).

---

## Troubleshooting

- **RDR1 PS5 says `Magic-RDR v1.3.10 Archive Tool` is missing:**
  - Magic-RDR has no redistribution license and is intentionally never bundled. Click **Open Official Page** in the Preflight dialog, download `MagicRDR_v1.3.10.zip`, then click **Locate File...**. TamilPatch verifies its SHA-256 and remembers the path for all future builds.
- **I already have a translation database — do I need to download Gemma 4 E4B (4.98 GB)?**
  - **No.** In Step 4, click **Load Existing SQLite Database...** or **Import CSV / JSON...** and proceed directly to Step 5. AI models are never required for building existing translations.
- **Need to report a bug?**
  - Click **Copy Diagnostics** in the left sidebar and attach the output to a GitHub issue.

---

## Roadmap

- **v1.1 (Current):** RE Engine `0x04030111` (33-language) support, clean-room KPKA v4 additive patch `.pak` writer, cross-version GUID precedence/mirroring, `_infer_category()` refinements, source-native Unicode preservation, CRLF/pure-token validation fixes, and Emulator-Verified (KytyPS5) Resident Evil 3 Remake (`PPSA03952 v01.000.004`) workflow.
- **v1.0:** Universal Core, Dependency Preflight, RDR1 PS5 verified adapter, RE Engine backend, Modern Light/Dark GUI, Windows portable release.
- **Next:** Individual verification of RE2R / RE4R / RE Village profiles, Unreal Engine 4/5 `.locres` + `repak`/`retoc` backend, Insomniac clean-room `DAT1` backend, and Unity `AssetsTools.NET` bridge.

---

## Contributing & Licensing

- **First-party code:** [MIT License](LICENSE)
- **Third-party notices:** See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
- **Security policy:** See [SECURITY.md](SECURITY.md)
- **Contributing guide:** See [CONTRIBUTING.md](CONTRIBUTING.md)

TamilPatch Universal does not include commercial game files, proprietary fonts, encryption keys, or DRM/signing bypasses. Users supply their own authorized game files and local third-party tools.
