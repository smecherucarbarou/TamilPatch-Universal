# Third-Party Notices & Licensing

TamilPatch Universal is licensed under the MIT License for all first-party code.

TamilPatch Universal does **not** bundle, distribute, or circumvent:
- Commercial game assets, archives, executables, or decryption keys.
- Proprietary system fonts (such as Windows `Nirmala.ttc`).
- Multi-gigabyte AI model weights.
- Third-party tools that lack redistribution permission (such as `Magic-RDR`).

Users supply their own authorized game files and local third-party tools where required.

---

## 1. Integrated Open-Source Code & Python Dependencies

### REMSG_Converter (MIT License)
- **Source:** https://github.com/dtlnor/REMSG_Converter
- **Pinned Revision:** `4289554cd0bdd8eba8c61fa0addbcbe9726a7c0f`
- **License:** MIT License
- **Usage:** Used in `src/tamilpatch/engines/re_engine/` for RE Engine `.msg.*` binary parsing and serialization.

### Python Runtime Libraries
- **mmh3** — CC0-1.0 / MIT
- **chardet** — LGPL-2.1 (encoding detection utility)
- **Pillow** — MIT-CMU
- **fontTools** — MIT
- **freetype-py** — BSD-3-Clause
- **uharfbuzz** — Apache-2.0
- **NumPy** — BSD-3-Clause
- **zstandard** (optional on Python < 3.14) — BSD-3-Clause

---

## 2. Optional Offline Inference Runtime & Models (User-Consented Downloads)

Downloaded directly from upstream repositories **only** after explicit user consent in the application. Never required when building from existing translations.

- **llama.cpp** (`ggml-org/llama.cpp`) — **MIT License**
  - https://github.com/ggml-org/llama.cpp/blob/master/LICENSE
  - Windows CPU/CUDA binaries fetched from version-pinned upstream releases with SHA-256 verification.
  - NVIDIA CUDA Runtime libraries are subject to the [NVIDIA CUDA Toolkit EULA](https://docs.nvidia.com/cuda/eula/index.html).
- **Gemma 4 E4B** (`google/gemma-4-E4B-it`, Unsloth GGUF) — **Apache-2.0**
- **Qwen3.5-9B / Qwen3.5-4B / Qwen3-4B / Qwen3-1.7B** — **Apache-2.0**
- **Murai Labs Agaram 2.5B** — **Apache-2.0**
- **Timegravity Tamil-LM 2B** — **Apache-2.0**

---

## 3. External User-Supplied Tools (Never Bundled or Auto-Downloaded)

- **Magic-RDR v1.3.10** (`https://github.com/Foxxyyy/Magic-RDR`)
  - **License:** All Rights Reserved (no license file in upstream repository).
  - **Policy:** Never bundled, copied, or auto-downloaded. Users who build RDR1 PS5 archives supply their own local copy via the Dependency Preflight dialog (`Locate File...`), verified by SHA-256.
- **Noto Sans Tamil** (`https://fonts.google.com/noto/specimen/Noto+Sans+Tamil`)
  - **License:** SIL Open Font License 1.1 (OFL-1.1). Optional for Native Tamil builds.
- **Windows `Nirmala.ttc`**
  - **License:** Microsoft Proprietary. Never redistributed; read locally from Windows Fonts only if present on the user's machine.
