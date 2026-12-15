# Contributing to TamilPatch Universal

Thank you for your interest in contributing to **TamilPatch Universal**!

## Guiding Principles

1. **Keep the repository clean:** Never commit commercial game files, game dumps, proprietary fonts, encryption keys, private translation datasets, or multi-GB model weights. All test fixtures in `tests/fixtures/` must be synthetic or explicitly redistributable.
2. **Respect third-party licenses:** First-party code is MIT-licensed. Never copy GPL-3.0 or no-license ("All Rights Reserved") source code into `src/tamilpatch/`. External tools without redistribution rights must be declared via `DependencySpec` with `redistribution_allowed=False` and `auto_download_allowed=False`.
3. **Never overclaim platform support:** Mark platforms as `verified` only when independently tested end-to-end. Use `theoretical`, `planned`, or `unsupported` honestly.
4. **User-friendly first:** Every feature exposed in the GUI must be usable without terminal commands or programming knowledge.

## Development Setup

```powershell
git clone https://github.com/smecherucarbarou/TamilPatch-Universal.git
cd TamilPatch-Universal
py -3.14 -m venv .venv
.\.venv\Scripts\activate
pip install -e ".[dev]"
pytest
```

## Adding a New Game Profile (Existing Engine)

If the game's engine is already supported (for example, RE Engine):

1. Create a JSON profile under `src/tamilpatch/profiles/<game_id>.json`.
2. Declare accurate `platforms` capabilities (`pc`, `ps4`, `ps5`), `format_config`, `validation` token regexes, and a `glossary`.
3. Add synthetic round-trip unit tests in `tests/unit/` proving import, validation, export, and verification.
4. Update the Supported Games table in `README.md`.

## Adding a New Engine Adapter

1. Create a subpackage under `src/tamilpatch/engines/<engine_name>/`.
2. Subclass `GameAdapter` from `tamilpatch.core.adapter_api`.
3. Implement `detect()`, `required_dependencies()`, `discover_resources()`, `import_catalog()`, `validate_entry()`, `serialize_and_package()`, and `verify_output()`.
4. Register the engine in `src/tamilpatch/engines/registry.py`.
5. Add unit and integration tests using synthetic fixtures.

## Pull Request Checklist

- [ ] All tests pass (`pytest`).
- [ ] No absolute developer paths, secrets, or proprietary assets introduced.
- [ ] New third-party dependencies documented in `THIRD_PARTY_NOTICES.md`.
- [ ] Clear commit messages describing what changed and why.
