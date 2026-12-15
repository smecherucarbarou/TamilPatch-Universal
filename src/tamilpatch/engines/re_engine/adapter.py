"""Reusable RE Engine GameAdapter supporting declarative game profiles (.msg.12 - .msg.23)."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from pathlib import Path
import re
from typing import Any

from tamilpatch.core.adapter_api import (
    BuildArtifact,
    CatalogEntry,
    DependencySpec,
    DependencyTier,
    DetectionResult,
    GameAdapter,
    GameProfile,
    ProgressCallback,
    ResourceManifest,
    ScriptMode,
    TranslatedEntry,
    VerificationReport,
)
from tamilpatch.core.portability import (
    display_path,
    safe_mkdir,
    safe_read_bytes,
    safe_write_bytes,
    safe_write_json,
    sha256_bytes,
    sha256_file,
    win_path,
)
from tamilpatch.core.text_validation import validate_translation
from tamilpatch.engines.re_engine.codec import (
    find_lang_slot,
    peek_msg_header,
    read_msg_bytes,
    write_msg_bytes,
)


def _infer_category(rel_path: str, entry_name: str) -> str:
    combined = f"{rel_path}/{entry_name}".lower()
    if any(k in combined for k in ("subtitle", "sub_", "caption", "cutscene")):
        return "subtitle"
    if any(k in combined for k in ("dialogue", "dialog", "radio", "talk", "voice", "chatter")):
        return "dialogue"
    if any(k in combined for k in ("tutorial", "tut_", "hint", "tip_")):
        return "tutorial"
    if any(k in combined for k in ("item", "weapon", "ammo", "herb", "inventory", "keyitem")):
        return "item"
    if any(k in combined for k in ("file", "document", "memo", "note", "diary", "letter")):
        return "file"
    if any(k in combined for k in ("menu", "title", "option", "pause", "settings")):
        return "menu"
    if any(k in combined for k in ("ui", "hud", "prompt", "button", "gui", "sys")):
        return "ui"
    return "general"


def _extract_speaker(entry: Any, attr_headers: list[dict[str, Any]]) -> str:
    for idx, ah in enumerate(attr_headers):
        aname = str(ah.get("name", "")).lower()
        if any(k in aname for k in ("speaker", "chara", "talker", "actor")):
            val = entry.attributes[idx]
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _normalize_output_relpath(rel_posix: str, prefix: str) -> Path:
    norm = rel_posix.lstrip("/")
    pref = prefix.strip("/")
    if not pref:
        return Path(norm)
    if norm.lower().startswith(pref.lower() + "/"):
        return Path(norm)
    return Path(pref) / norm


class REEngineAdapter(GameAdapter):
    """Reusable RE Engine localization adapter driven by declarative GameProfile JSON."""

    def __init__(self, profile: GameProfile) -> None:
        super().__init__(profile)

    def _allowed_versions(self) -> set[int]:
        versions = self.profile.format_config.get("msg_versions", [])
        return {int(v) for v in versions}

    def _file_globs(self) -> list[str]:
        globs = self.profile.format_config.get("file_globs")
        if globs:
            return list(globs)
        return [f"**/*.msg.{v}" for v in sorted(self._allowed_versions())] or ["**/*.msg.*"]

    def _source_lang_id(self) -> int:
        return int(self.profile.format_config.get("source_lang_index", 1))

    def _target_lang_id(self) -> int:
        return int(self.profile.format_config.get("target_lang_index", 1))

    def _find_msg_files(self, root: Path) -> list[Path]:
        wroot = win_path(root)
        if not wroot.is_dir():
            return []
        found: list[Path] = []
        seen: set[str] = set()
        for pattern in self._file_globs():
            for match in sorted(wroot.glob(pattern)):
                if not match.is_file():
                    continue
                rel = match.relative_to(wroot).as_posix()
                if rel not in seen:
                    seen.add(rel)
                    found.append(root / rel)
        return found

    def detect(self, target_dir: Path) -> DetectionResult:
        p = Path(target_dir)
        if not str(p).strip() or not win_path(p).is_dir():
            return DetectionResult(
                ok=False,
                game_id=self.profile.game_id,
                platform=None,
                detected_dir=None,
                summary="Folder does not exist or cannot be opened.",
                details=[f"Not found: {display_path(p)}"],
            )

        msg_files = self._find_msg_files(p)
        if not msg_files:
            globs_str = ", ".join(self._file_globs())
            return DetectionResult(
                ok=False,
                game_id=self.profile.game_id,
                platform=None,
                detected_dir=p,
                summary=f"No {self.profile.title} localization files found.",
                details=[
                    f"Expected authorized editable RE Engine .msg files matching: {globs_str}",
                    "Select a folder containing extracted .msg files (e.g., natives/STM/...).",
                ],
            )

        allowed = self._allowed_versions()
        valid_count = 0
        versions_seen: Counter[int] = Counter()
        invalid_files: list[str] = []
        for fpath in msg_files:
            try:
                head = safe_read_bytes(fpath)[:16]
                ver, _ = peek_msg_header(head)
                if allowed and ver not in allowed:
                    invalid_files.append(f"{fpath.name} (version {ver} not in {sorted(allowed)})")
                else:
                    valid_count += 1
                    versions_seen[ver] += 1
            except (OSError, ValueError) as exc:
                invalid_files.append(f"{fpath.name} ({exc})")

        ok = valid_count > 0 and not invalid_files
        ver_str = ", ".join(f".msg.{v} ({c})" for v, c in sorted(versions_seen.items()))
        details = [f"Valid RE Engine message files: {valid_count} [{ver_str}]"]
        if invalid_files:
            details.append(f"Invalid/mismatched files ({len(invalid_files)}): " + ", ".join(invalid_files[:5]))

        return DetectionResult(
            ok=ok,
            game_id=self.profile.game_id,
            platform="pc" if ok else None,
            detected_dir=p,
            summary=(
                f"Detected {self.profile.title} RE Engine resources ({valid_count} files)."
                if ok
                else f"Found {len(invalid_files)} incompatible or damaged .msg file(s)."
            ),
            details=details,
            version=ver_str,
        )

    def required_dependencies(self, mode: DependencyTier) -> list[DependencySpec]:
        # RE Engine backend uses vendored MIT REMSG_Converter (pure Python + mmh3) — zero external build tools!
        return []

    def discover_resources(
        self, target_dir: Path, exports_dir: Path | None = None
    ) -> ResourceManifest:
        root = Path(exports_dir or target_dir).resolve()
        files = self._find_msg_files(root)
        if not files:
            raise ValueError(
                f"No authorized RE Engine .msg files found in {display_path(root)} "
                f"matching {', '.join(self._file_globs())}."
            )
        signatures: dict[str, str] = {}
        for f in files:
            rel = f.resolve().relative_to(root).as_posix()
            signatures[rel] = sha256_file(f)
        return ResourceManifest(
            game_id=self.profile.game_id,
            root_dir=root,
            files=files,
            signatures=signatures,
            metadata={"engine": "re_engine"},
        )

    def import_catalog(self, resources: ResourceManifest) -> list[CatalogEntry]:
        src_lang_id = self._source_lang_id()
        entries: list[CatalogEntry] = []
        seen_ids: set[str] = set()

        for rel_posix in sorted(resources.signatures):
            fpath = resources.root_dir / rel_posix
            blob = safe_read_bytes(fpath)
            if sha256_bytes(blob) != resources.signatures[rel_posix]:
                raise ValueError(f"Resource changed during import: {rel_posix}")
            msg = read_msg_bytes(blob)
            lang_slot = find_lang_slot(msg, src_lang_id)

            for idx, entry in enumerate(msg.entrys):
                guid_str = str(entry.guid)
                # Stable, collision-free entry identifier
                eid = f"{rel_posix}::{guid_str}"
                if eid in seen_ids:
                    eid = f"{rel_posix}::{guid_str}#{idx}"
                seen_ids.add(eid)

                source_text = entry.langs[lang_slot]
                speaker = _extract_speaker(entry, msg.attributeHeaders)
                category = _infer_category(rel_posix, entry.name)
                entries.append(
                    CatalogEntry(
                        id=eid,
                        source=source_text,
                        category=category,
                        resource_path=rel_posix,
                        key=guid_str,
                        table_name=Path(rel_posix).name,
                        label=entry.name,
                        pack="base",
                        speaker=speaker,
                        encoding="utf-16-le",
                        metadata={
                            "msg_version": msg.version,
                            "entry_index": idx,
                            "sound_id": entry.soundId,
                            "name": entry.name,
                        },
                    )
                )
        return entries

    def validate_entry(
        self,
        entry: CatalogEntry,
        translation: str,
        script_mode: ScriptMode = "tanglish",
    ) -> list[str]:
        return validate_translation(
            entry.source,
            translation,
            script_mode=script_mode,
            profile=self.profile.validation,
            max_bytes=entry.max_bytes,
            encoding="utf-8",
        )

    def serialize_and_package(
        self,
        entries: list[TranslatedEntry],
        resources: ResourceManifest,
        output_dir: Path,
        game_dir: Path | None = None,
        progress_cb: ProgressCallback | None = None,
        options: dict[str, Any] | None = None,
    ) -> BuildArtifact:
        opts = options or {}
        script_mode: ScriptMode = opts.get("script_mode", "tanglish")
        include_unchanged: bool = bool(opts.get("include_unchanged", False))
        output_dir = Path(output_dir).resolve()
        if win_path(output_dir).exists():
            raise FileExistsError(f"Output directory already exists: {display_path(output_dir)}")

        def notify(stage: str, msg: str, pct: float) -> None:
            if progress_cb:
                progress_cb(stage, msg, pct)

        notify("prepare", "Validating RE Engine translations...", 10.0)
        by_resource: dict[str, dict[str, TranslatedEntry]] = defaultdict(dict)
        rejected: list[dict[str, Any]] = []
        for te in entries:
            e = te.entry
            if not te.translation or te.translation == e.source:
                continue
            errs = self.validate_entry(e, te.translation, script_mode=script_mode)
            if errs:
                rejected.append({"id": e.id, "reason": errs})
                continue
            by_resource[e.resource_path][e.id] = te

        safe_mkdir(output_dir)
        marker = win_path(output_dir / ".building")
        marker.write_text("in-progress\n", encoding="utf-8")

        pc_prefix = str(self.profile.format_config.get("pc_output_prefix", "natives/STM"))
        target_lang_id = self._target_lang_id()
        output_files: dict[str, str] = {}
        applied_rows = 0
        expected_texts: dict[str, dict[str, str]] = {}
        category_counts: dict[str, Counter[str]] = defaultdict(Counter)

        all_rels = sorted(resources.signatures)
        total_files = max(len(all_rels), 1)
        for i, rel_posix in enumerate(all_rels, 1):
            edits = by_resource.get(rel_posix, {})
            if not edits and not include_unchanged:
                continue
            pct = 20.0 + 60.0 * (i / total_files)
            notify("serialize", f"Writing {Path(rel_posix).name} ({i}/{total_files})...", pct)

            src_path = resources.root_dir / rel_posix
            original_bytes = safe_read_bytes(src_path)
            if sha256_bytes(original_bytes) != resources.signatures[rel_posix]:
                raise ValueError(f"Source resource changed before build: {rel_posix}")

            out_rel = _normalize_output_relpath(rel_posix, pc_prefix)
            out_path = output_dir / out_rel

            if not edits:
                # Lossless no-edit preservation
                safe_write_bytes(out_path, original_bytes, overwrite=True)
                output_files[out_rel.as_posix()] = sha256_bytes(original_bytes)
                continue

            msg = read_msg_bytes(original_bytes)
            lang_slot = find_lang_slot(msg, target_lang_id)
            seen_ids: set[str] = set()
            file_expected: dict[str, str] = {}

            for idx, entry in enumerate(msg.entrys):
                guid_str = str(entry.guid)
                eid = f"{rel_posix}::{guid_str}"
                if eid in seen_ids:
                    eid = f"{rel_posix}::{guid_str}#{idx}"
                seen_ids.add(eid)

                if eid in edits:
                    te = edits[eid]
                    entry.langs[lang_slot] = te.translation
                    applied_rows += 1
                    file_expected[eid] = te.translation
                    category_counts[te.entry.category]["integrated"] += 1

            rebuilt = write_msg_bytes(msg)
            safe_write_bytes(out_path, rebuilt, overwrite=True)
            output_files[out_rel.as_posix()] = sha256_bytes(rebuilt)
            expected_texts[out_rel.as_posix()] = file_expected

        notify("report", "Writing RE Engine coverage report...", 90.0)
        for te in entries:
            category_counts[te.entry.category]["translated"] += 1
        groups = [
            {
                "category": cat,
                "translated": cnt["translated"],
                "integrated": cnt["integrated"],
            }
            for cat, cnt in sorted(category_counts.items())
        ]
        summary = {
            "game_id": self.profile.game_id,
            "engine": "re_engine",
            "state": "verified",
            "applied_rows": applied_rows,
            "rejected_rows": len(rejected),
            "files_written": len(output_files),
            "output_files": output_files,
            "expected_texts": expected_texts,
            "groups": groups,
        }
        cov_json = output_dir / "coverage.json"
        safe_write_json(cov_json, summary, overwrite=True)

        csv_path = win_path(output_dir / "coverage.csv")
        with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=["category", "translated", "integrated"])
            writer.writeheader()
            writer.writerows(groups)

        safe_write_json(output_dir / "verified.json", {"output_files": output_files}, overwrite=True)
        marker.unlink(missing_ok=True)
        notify("done", f"RE Engine patch built! {applied_rows:,} strings written across {len(output_files)} file(s).", 100.0)

        return BuildArtifact(
            game_id=self.profile.game_id,
            output_dir=output_dir,
            applied_rows=applied_rows,
            overflow_rows=0,
            rejected_rows=len(rejected),
            output_files=output_files,
            coverage_report_path=cov_json,
            summary=summary,
        )

    def verify_output(
        self, artifact: BuildArtifact, resources: ResourceManifest
    ) -> VerificationReport:
        """Independently re-parse every generated .msg file and verify semantic round-trip integrity."""
        target_lang_id = self._target_lang_id()
        expected_by_file: dict[str, dict[str, str]] = artifact.summary.get("expected_texts", {})
        pc_prefix = str(self.profile.format_config.get("pc_output_prefix", "natives/STM")).strip("/")

        mismatches: list[str] = []
        verified_files = 0
        verified_entries = 0

        for out_rel, expected_sha in artifact.output_files.items():
            out_path = artifact.output_dir / out_rel
            if not win_path(out_path).is_file():
                mismatches.append(f"Missing output file: {out_rel}")
                continue
            blob = safe_read_bytes(out_path)
            if sha256_bytes(blob) != expected_sha:
                mismatches.append(f"SHA-256 drift in {out_rel}")
                continue
            try:
                parsed = read_msg_bytes(blob)
                lang_slot = find_lang_slot(parsed, target_lang_id)
            except Exception as exc:
                mismatches.append(f"Failed to re-parse {out_rel}: {exc}")
                continue

            # Map back to original relative resource path
            orig_rel = out_rel
            if pc_prefix and orig_rel.lower().startswith(pc_prefix.lower() + "/"):
                candidate = orig_rel[len(pc_prefix) + 1 :]
                if candidate in resources.signatures:
                    orig_rel = candidate

            if orig_rel in resources.signatures:
                orig_msg = read_msg_bytes(safe_read_bytes(resources.root_dir / orig_rel))
                if parsed.version != orig_msg.version:
                    mismatches.append(f"{out_rel}: version changed {orig_msg.version} -> {parsed.version}")
                if parsed.languages != orig_msg.languages:
                    mismatches.append(f"{out_rel}: language table changed")
                if len(parsed.entrys) != len(orig_msg.entrys):
                    mismatches.append(f"{out_rel}: entry count changed")
                else:
                    file_expected = expected_by_file.get(out_rel, {})
                    seen_ids: set[str] = set()
                    for idx, (e_new, e_old) in enumerate(zip(parsed.entrys, orig_msg.entrys)):
                        guid_str = str(e_new.guid)
                        eid = f"{orig_rel}::{guid_str}"
                        if eid in seen_ids:
                            eid = f"{orig_rel}::{guid_str}#{idx}"
                        seen_ids.add(eid)
                        if e_new.guid != e_old.guid or e_new.name != e_old.name:
                            mismatches.append(f"{out_rel}[{idx}]: GUID/name metadata drift")
                        if e_new.attributes != e_old.attributes:
                            mismatches.append(f"{out_rel}[{idx}]: attributes drift")
                        if eid in file_expected:
                            if e_new.langs[lang_slot] != file_expected[eid]:
                                mismatches.append(f"{out_rel}[{eid}]: translated text mismatch")
                            else:
                                verified_entries += 1
                        else:
                            if e_new.langs[lang_slot] != e_old.langs[lang_slot]:
                                mismatches.append(f"{out_rel}[{eid}]: unintended edit on untouched entry")
            verified_files += 1

        return VerificationReport(
            ok=not mismatches,
            verified_files=verified_files,
            verified_entries=verified_entries,
            mismatches=mismatches,
        )
