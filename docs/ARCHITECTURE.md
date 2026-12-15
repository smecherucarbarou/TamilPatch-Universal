# TamilPatch Universal Architecture

## Layer Separation

TamilPatch Universal enforces strict separation between three layers:

1. **Universal Core (`src/tamilpatch/core/`, `dependencies/`, `translation/`, `ui/`)**
   - Engine-agnostic SQLite Translation Memory v2 (`TranslationDB`).
   - Configurable glossary, token/placeholder protection, and subtitle readability checks.
   - Universal Dependency Preflight (`PreflightEngine`) separating Tier 1 (`build_existing`), Tier 2 (`translate_new`), Tier 3 (`native_font`), and Tier 4 (`optional`).
   - Consent-gated offline LLM inference (`LlamaCppEngine`, Gemma 4 E4B default, CUDA/CPU auto-detection).
   - Guided 6-step Tkinter desktop wizard + Advanced Translation Editor.
2. **Engine Adapters (`src/tamilpatch/engines/`)**
   - Implement `GameAdapter` (`detect`, `required_dependencies`, `discover_resources`, `import_catalog`, `validate_entry`, `serialize_and_package`, `verify_output`).
   - `engines/rage/`: RDR1 PS5 (`PPSA30528 v01.002.000`) segmented UTF-16LE + RSC05 type-1 Zstd + Magic-RDR interchange.
   - `engines/re_engine/`: Shared Capcom RE Engine `.msg.12`–`.msg.23` backend using vendored MIT-licensed `REMSG_Converter` (`4289554cd0bdd8eba8c61fa0addbcbe9726a7c0f`).
3. **Declarative Game Profiles (`src/tamilpatch/profiles/*.json`)**
   - JSON definitions specifying `game_id`, `engine`, accurate per-platform capabilities (`pc`, `ps4`, `ps5`), format globs/versions, validation regexes, and game-specific glossaries.
   - Adding a new game on an already-supported engine requires primarily a new JSON profile and synthetic round-trip tests.

## Non-Destructive Safety Guarantees

- Output builds always write to a fresh external directory.
- Interrupted builds leave a `.building` marker and are safely cleaned up without affecting verified builds.
- Stock game archives are verified by SHA-256 and never mutated in place.
- Legacy RDR1 SQLite databases are upgraded non-destructively via `ALTER TABLE` on open.
