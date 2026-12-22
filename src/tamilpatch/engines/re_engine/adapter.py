"""Reusable RE Engine GameAdapter supporting loose .msg.* files and KPKA v4 .pak archives."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from pathlib import Path
from typing import Any

from tamilpatch.core.adapter_api import (
    BuildArtifact,
    CatalogEntry,
    DependencySpec,
    DependencyTier,
    DetectionResult,
    GameAdapter,
    GameProfile,
    PlatformName,
    ProgressCallback,
    ResourceManifest,
    ScriptMode,
    TranslatedEntry,
    VerificationReport,
    describe_nothing_to_build,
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
from tamilpatch.engines.re_engine.pak import (
    PakEntry,
    list_pak_chain,
    next_patch_pak_name,
    read_pak_entry_bytes,
    read_pak_toc,
    scan_pak_msg_entries,
    write_kpka_v4_patch_pak,
)


def _infer_category(rel_path: str, entry_name: str, source_text: str = "") -> str:
    lbl = entry_name.lower()
    src = source_text or ""
    combined = f"{rel_path}/{entry_name}".lower()

    if "staffroll" in lbl or "exstaffroll" in lbl or "copyright" in lbl:
        return "credits"
    if "#rejected#" in src.lower():
        return "internal"
    if lbl.startswith(("mes_sys_", "sys_option", "mes_reward_", "mes_bouns_", "mes_bonus_", "mes_shop_")):
        if "subtitlesize" in lbl or "option" in lbl or "menu" in lbl or "common" in lbl:
            return "menu"
        if "item" in lbl or "weapon" in lbl:
            return "item"
        return "menu"
    if lbl.startswith("sys_inventory_") or lbl.startswith("item_sm"):
        return "item"
    if lbl.startswith("mes_file_"):
        return "file"
    if lbl.startswith(("tips_", "tut_")) or any(k in lbl for k in ("tutorial", "mes_tut", "mes_help")):
        return "tutorial"
    if lbl.startswith("map_"):
        return "map"
    if lbl.startswith("gamehelp_"):
        return "objective"
    if lbl.startswith(("emo_pl", "common_pl")):
        return "dialogue"
    if lbl.startswith(("common_date_", "common_ui_")):
        return "ui"
    if any(k in lbl for k in ("objective", "mission", "mes_obj", "purpose")):
        return "objective"
    # Real RE3 chapter subtitles & voiced gameplay dialogue (c00_..c05_)
    if len(lbl) >= 4 and lbl[0] == "c" and lbl[1:3].isdigit() and lbl[3] == "_":
        if "<TIME" in src or "_mv_" in lbl or "_ev" in lbl:
            return "subtitle"
        return "dialogue"
    if any(k in combined for k in ("subtitle", "sub_", "caption", "cutscene", "mes_sub")):
        return "subtitle"
    if any(k in combined for k in ("dialogue", "dialog", "radio", "talk", "voice", "chatter", "mes_vo", "mes_talk")):
        return "dialogue"
    if any(k in combined for k in ("item", "weapon", "ammo", "herb", "inventory", "keyitem")):
        return "item"
    if any(k in combined for k in ("file", "document", "memo", "note", "diary", "letter")):
        return "file"
    if any(k in combined for k in ("menu", "title", "option", "pause", "settings")):
        return "menu"
    if any(k in combined for k in ("ui", "hud", "prompt", "button", "gui")):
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


def _detect_platform_from_dir(game_dir: Path) -> PlatformName:
    if win_path(game_dir / "eboot.bin").is_file() or win_path(game_dir / "sce_sys" / "param.json").is_file():
        return "ps5"
    return "pc"


class REEngineAdapter(GameAdapter):
    """Reusable RE Engine localization adapter driven by declarative GameProfile JSON.

    Supports both:
    - Loose authorized `.msg.*` directories (outputs PC loose files under `natives/STM/...`).
    - Direct KPKA v4 `.pak` installations (reads `.msg.*` directly and outputs a clean,
      non-destructive additive `re_chunk_000.pak.patch_NNN.pak`).
    """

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

        # 1. Check for loose .msg.* files first
        msg_files = self._find_msg_files(p)
        if msg_files:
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
            details = [f"Valid RE Engine loose message files: {valid_count} [{ver_str}]"]
            if invalid_files:
                details.append(f"Invalid/mismatched files ({len(invalid_files)}): " + ", ".join(invalid_files[:5]))
            return DetectionResult(
                ok=ok,
                game_id=self.profile.game_id,
                platform="pc" if ok else None,
                detected_dir=p,
                summary=(
                    f"Detected {self.profile.title} loose RE Engine resources ({valid_count} files)."
                    if ok
                    else f"Found {len(invalid_files)} incompatible or damaged .msg file(s)."
                ),
                details=details,
                version=ver_str,
            )

        # 2. Check for KPKA v4 .pak installation (PC or PS5)
        paks = list_pak_chain(p)
        if paks:
            plat = _detect_platform_from_dir(p)
            return DetectionResult(
                ok=True,
                game_id=self.profile.game_id,
                platform=plat,
                detected_dir=p,
                summary=f"Detected {self.profile.title} ({plat.upper()}) KPKA v4 archive chain ({len(paks)} .pak files).",
                details=[
                    f"Base archive: {paks[0].name}",
                    f"Patch archives: {len(paks) - 1} (next additive patch: {next_patch_pak_name(p)})",
                ],
                version=f"KPKA v4 ({len(paks)} paks)",
            )

        globs_str = ", ".join(self._file_globs())
        return DetectionResult(
            ok=False,
            game_id=self.profile.game_id,
            platform=None,
            detected_dir=p,
            summary=f"No {self.profile.title} localization resources found.",
            details=[
                f"Expected loose RE Engine .msg files ({globs_str}) OR a game folder with re_chunk_000.pak.",
            ],
        )

    def required_dependencies(self, mode: DependencyTier) -> list[DependencySpec]:
        # Pure Python (MIT REMSG_Converter + clean-room KPKA v4) — zero external build tools required!
        return []

    def discover_resources(
        self, target_dir: Path, exports_dir: Path | None = None
    ) -> ResourceManifest:
        root = Path(exports_dir or target_dir).resolve()
        loose_files = self._find_msg_files(root)
        if loose_files:
            signatures: dict[str, str] = {}
            for f in loose_files:
                rel = f.resolve().relative_to(root).as_posix()
                signatures[rel] = sha256_file(f)
            return ResourceManifest(
                game_id=self.profile.game_id,
                root_dir=root,
                files=loose_files,
                signatures=signatures,
                metadata={"engine": "re_engine", "source_mode": "loose"},
            )

        paks = list_pak_chain(root)
        if paks:
            fp, msg_map, ignored = scan_pak_msg_entries(root)
            if not msg_map:
                raise ValueError(f"No GMSG localization resources found inside PAK archives in {display_path(root)}.")
            signatures = {}
            pak_entries_meta: dict[str, dict[str, Any]] = {}
            for hash_key, (entry, ver) in sorted(msg_map.items()):
                resource_id = f"pak/{hash_key}.msg.{ver}"
                signatures[resource_id] = f"{entry.pak_path.name}:{entry.offset}:{entry.compressed_size}:{entry.flags}"
                pak_entries_meta[resource_id] = {
                    "hash_lower": entry.hash_lower,
                    "hash_upper": entry.hash_upper,
                    "pak_path": str(entry.pak_path),
                    "offset": entry.offset,
                    "compressed_size": entry.compressed_size,
                    "decompressed_size": entry.decompressed_size,
                    "flags": entry.flags,
                    "checksum": entry.checksum,
                    "msg_version": ver,
                }
            return ResourceManifest(
                game_id=self.profile.game_id,
                root_dir=root,
                files=paks,
                signatures=signatures,
                metadata={
                    "engine": "re_engine",
                    "source_mode": "pak",
                    "fingerprint": fp,
                    "ignored_patches": ignored,
                    "next_patch_pak": next_patch_pak_name(root),
                    "pak_entries": pak_entries_meta,
                },
            )

        raise ValueError(
            f"No authorized RE Engine .msg files or re_chunk_000.pak found in {display_path(root)}."
        )

    def _read_resource_bytes(self, resources: ResourceManifest, resource_id: str) -> bytes:
        if resources.metadata.get("source_mode") == "pak":
            meta = resources.metadata["pak_entries"][resource_id]
            entry = PakEntry(
                hash_lower=meta["hash_lower"],
                hash_upper=meta["hash_upper"],
                pak_path=Path(meta["pak_path"]),
                offset=meta["offset"],
                compressed_size=meta["compressed_size"],
                decompressed_size=meta["decompressed_size"],
                flags=meta["flags"],
                checksum=meta["checksum"],
            )
            return read_pak_entry_bytes(entry)
        fpath = resources.root_dir / resource_id
        blob = safe_read_bytes(fpath)
        if sha256_bytes(blob) != resources.signatures[resource_id]:
            raise ValueError(f"Resource changed during import: {resource_id}")
        return blob

    def import_catalog(self, resources: ResourceManifest) -> list[CatalogEntry]:
        src_lang_id = self._source_lang_id()
        candidates_by_guid: dict[str, list[tuple[int, CatalogEntry]]] = defaultdict(list)

        for resource_id in sorted(resources.signatures):
            blob = self._read_resource_bytes(resources, resource_id)
            msg = read_msg_bytes(blob)
            lang_slot = find_lang_slot(msg, src_lang_id)

            seen_in_res: set[str] = set()
            for idx, entry in enumerate(msg.entrys):
                guid_str = str(entry.guid)
                eid = f"{resource_id}::{guid_str}"
                if eid in seen_in_res:
                    eid = f"{resource_id}::{guid_str}#{idx}"
                seen_in_res.add(eid)

                source_text = entry.langs[lang_slot]
                speaker = _extract_speaker(entry, msg.attributeHeaders)
                category = _infer_category(resource_id, entry.name, source_text)
                ce = CatalogEntry(
                    id=eid,
                    source=source_text,
                    category=category,
                    resource_path=resource_id,
                    key=guid_str,
                    table_name=Path(resource_id).name,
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
                # Deduplicate across superseded .msg versions (keep highest version per GUID)
                candidates_by_guid[guid_str].append((msg.version, ce))

        entries: list[CatalogEntry] = []
        guid_mirrors: dict[str, list[str]] = {}
        superseded_count = 0
        for guid_str, items in candidates_by_guid.items():
            # Highest msg_version wins (e.g. 0x04030111 PS5 update > v17 base)
            items.sort(key=lambda pair: (pair[0], pair[1].resource_path), reverse=True)
            canonical = items[0][1]
            if len(items) > 1:
                mirrors = [ce.id for _, ce in items[1:]]
                guid_mirrors[canonical.id] = mirrors
                superseded_count += len(mirrors)
            entries.append(canonical)

        resources.metadata["guid_mirrors"] = guid_mirrors
        resources.metadata["superseded_entries_deduplicated"] = superseded_count
        entries.sort(key=lambda ce: ce.id)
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
        source_mode = resources.metadata.get("source_mode", "loose")
        output_dir = Path(output_dir).resolve()
        if win_path(output_dir).exists():
            raise FileExistsError(f"Output directory already exists: {display_path(output_dir)}")
        if output_dir.is_relative_to(resources.root_dir.resolve()):
            raise ValueError("Choose an output folder outside the game folder.")

        def notify(stage: str, msg: str, pct: float) -> None:
            if progress_cb:
                progress_cb(stage, msg, pct)

        notify("prepare", "Validating RE Engine translations...", 10.0)
        by_resource: dict[str, dict[str, TranslatedEntry]] = defaultdict(dict)
        rejected: list[dict[str, Any]] = []
        unchanged_ready_rows = 0
        guid_mirrors: dict[str, list[str]] = resources.metadata.get("guid_mirrors", {})
        for te in entries:
            e = te.entry
            if not te.translation:
                continue
            if te.translation == e.source:
                unchanged_ready_rows += 1
                continue
            errs = self.validate_entry(e, te.translation, script_mode=script_mode)
            if errs:
                rejected.append({"id": e.id, "reason": errs})
                continue
            by_resource[e.resource_path][e.id] = te
            # Mirror canonical translation to superseded companion .msg versions (if any)
            for mirror_id in guid_mirrors.get(e.id, ()):
                mirror_res = mirror_id.split("::", 1)[0]
                if mirror_res in resources.signatures and mirror_id not in by_resource[mirror_res]:
                    by_resource[mirror_res][mirror_id] = te

        if not by_resource and not include_unchanged:
            raise ValueError(describe_nothing_to_build(rejected))

        safe_mkdir(output_dir)
        marker = win_path(output_dir / ".building")
        marker.write_text("in-progress\n", encoding="utf-8")

        pc_prefix = str(self.profile.format_config.get("pc_output_prefix", "natives/STM"))
        target_lang_id = self._target_lang_id()
        output_files: dict[str, str] = {}
        applied_rows = 0
        expected_texts: dict[str, dict[str, str]] = {}
        category_counts: dict[str, Counter[str]] = defaultdict(Counter)
        pak_payloads: list[tuple[int, int, bytes]] = []

        all_rels = sorted(resources.signatures)
        total_files = max(len(all_rels), 1)
        for i, rel_id in enumerate(all_rels, 1):
            edits = by_resource.get(rel_id, {})
            if not edits and not include_unchanged:
                continue
            pct = 20.0 + 60.0 * (i / total_files)
            notify("serialize", f"Writing {Path(rel_id).name} ({i}/{total_files})...", pct)

            original_bytes = self._read_resource_bytes(resources, rel_id)
            file_expected: dict[str, str] = {}

            if not edits:
                rebuilt = original_bytes
            else:
                msg = read_msg_bytes(original_bytes)
                lang_slot = find_lang_slot(msg, target_lang_id)
                seen_ids: set[str] = set()
                for idx, entry in enumerate(msg.entrys):
                    guid_str = str(entry.guid)
                    eid = f"{rel_id}::{guid_str}"
                    if eid in seen_ids:
                        eid = f"{rel_id}::{guid_str}#{idx}"
                    seen_ids.add(eid)
                    if eid in edits:
                        te = edits[eid]
                        norm_text = te.translation.replace("\r\n", "\n").replace("\n", "\r\n")
                        entry.langs[lang_slot] = norm_text
                        applied_rows += 1
                        file_expected[eid] = norm_text
                        category_counts[te.entry.category]["integrated"] += 1
                rebuilt = write_msg_bytes(msg)

            if source_mode == "pak":
                meta = resources.metadata["pak_entries"][rel_id]
                pak_payloads.append((meta["hash_lower"], meta["hash_upper"], rebuilt))
                expected_texts[rel_id] = file_expected
            else:
                out_rel = _normalize_output_relpath(rel_id, pc_prefix)
                out_path = output_dir / out_rel
                safe_write_bytes(out_path, rebuilt, overwrite=True)
                output_files[out_rel.as_posix()] = sha256_bytes(rebuilt)
                expected_texts[out_rel.as_posix()] = file_expected

        if source_mode == "pak" and pak_payloads:
            patch_name = str(opts.get("patch_pak_name") or resources.metadata.get("next_patch_pak", "re_chunk_000.pak.patch_001.pak"))
            fp = int(resources.metadata.get("fingerprint", 0x4E506FCA))
            patch_path = output_dir / patch_name
            notify("package", f"Writing additive KPKA v4 patch archive ({patch_name})...", 84.0)
            write_kpka_v4_patch_pak(patch_path, pak_payloads, fingerprint=fp)
            output_files[patch_name] = sha256_file(patch_path)

        notify("report", "Writing RE Engine coverage report...", 92.0)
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
            "source_mode": source_mode,
            "state": "verified",
            "ready_rows": len(entries),
            "applied_rows": applied_rows,
            "unchanged_ready_rows": unchanged_ready_rows,
            "rejected_rows": len(rejected),
            "superseded_deduplicated": int(resources.metadata.get("superseded_entries_deduplicated", 0)),
            "files_written": len(pak_payloads) if source_mode == "pak" else len(output_files),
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
        notify(
            "done",
            f"RE Engine patch built! {applied_rows:,} strings written across {summary['files_written']} table(s).",
            100.0,
        )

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
        """Independently re-parse every generated .msg or additive .pak file and verify semantic integrity."""
        target_lang_id = self._target_lang_id()
        expected_by_file: dict[str, dict[str, str]] = artifact.summary.get("expected_texts", {})
        source_mode = artifact.summary.get("source_mode", resources.metadata.get("source_mode", "loose"))
        pc_prefix = str(self.profile.format_config.get("pc_output_prefix", "natives/STM")).strip("/")

        mismatches: list[str] = []
        verified_files = 0
        verified_entries = 0

        if source_mode == "pak":
            pak_entries_meta = resources.metadata.get("pak_entries", {})
            hash_to_rel = {
                (m["hash_lower"], m["hash_upper"]): rel for rel, m in pak_entries_meta.items()
            }
            for pak_name, expected_sha in artifact.output_files.items():
                pak_path = artifact.output_dir / pak_name
                if not win_path(pak_path).is_file():
                    mismatches.append(f"Missing output PAK: {pak_name}")
                    continue
                if sha256_file(pak_path) != expected_sha:
                    mismatches.append(f"SHA-256 drift in {pak_name}")
                    continue
                _, toc_entries = read_pak_toc(pak_path)
                # Verify binary-search sort order by (hash_upper, hash_lower)
                sort_keys = [(e.hash_upper, e.hash_lower) for e in toc_entries]
                if sort_keys != sorted(sort_keys):
                    mismatches.append(f"{pak_name}: TOC is not sorted by (hash_upper, hash_lower)")
                for e in toc_entries:
                    rel_id = hash_to_rel.get((e.hash_lower, e.hash_upper))
                    if not rel_id:
                        mismatches.append(f"{pak_name}: unexpected hash ({e.hash_lower:08x}, {e.hash_upper:08x})")
                        continue
                    blob = read_pak_entry_bytes(e)
                    parsed = read_msg_bytes(blob)
                    orig_msg = read_msg_bytes(self._read_resource_bytes(resources, rel_id))
                    lang_slot = find_lang_slot(parsed, target_lang_id)
                    file_expected = expected_by_file.get(rel_id, {})
                    err_count, v_cnt = self._compare_msgs(rel_id, orig_msg, parsed, lang_slot, file_expected, mismatches)
                    verified_entries += v_cnt
                    if err_count == 0:
                        verified_files += 1
            return VerificationReport(
                ok=not mismatches,
                verified_files=verified_files,
                verified_entries=verified_entries,
                mismatches=mismatches,
            )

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

            orig_rel = out_rel
            if pc_prefix and orig_rel.lower().startswith(pc_prefix.lower() + "/"):
                candidate = orig_rel[len(pc_prefix) + 1 :]
                if candidate in resources.signatures:
                    orig_rel = candidate

            if orig_rel in resources.signatures:
                orig_msg = read_msg_bytes(safe_read_bytes(resources.root_dir / orig_rel))
                file_expected = expected_by_file.get(out_rel, {})
                _, v_cnt = self._compare_msgs(orig_rel, orig_msg, parsed, lang_slot, file_expected, mismatches)
                verified_entries += v_cnt
            verified_files += 1

        return VerificationReport(
            ok=not mismatches,
            verified_files=verified_files,
            verified_entries=verified_entries,
            mismatches=mismatches,
        )

    def _compare_msgs(
        self,
        rel_id: str,
        orig_msg: Any,
        parsed: Any,
        lang_slot: int,
        file_expected: dict[str, str],
        mismatches: list[str],
    ) -> tuple[int, int]:
        before = len(mismatches)
        verified_entries = 0
        if parsed.version != orig_msg.version:
            mismatches.append(f"{rel_id}: version changed {orig_msg.version} -> {parsed.version}")
        if parsed.languages != orig_msg.languages:
            mismatches.append(f"{rel_id}: language table changed")
        if len(parsed.entrys) != len(orig_msg.entrys):
            mismatches.append(f"{rel_id}: entry count changed")
            return len(mismatches) - before, verified_entries

        seen_ids: set[str] = set()
        for idx, (e_new, e_old) in enumerate(zip(parsed.entrys, orig_msg.entrys)):
            guid_str = str(e_new.guid)
            eid = f"{rel_id}::{guid_str}"
            if eid in seen_ids:
                eid = f"{rel_id}::{guid_str}#{idx}"
            seen_ids.add(eid)
            if e_new.guid != e_old.guid or e_new.name != e_old.name:
                mismatches.append(f"{rel_id}[{idx}]: GUID/name metadata drift")
            if e_new.attributes != e_old.attributes:
                mismatches.append(f"{rel_id}[{idx}]: attributes drift")
            if eid in file_expected:
                if e_new.langs[lang_slot] != file_expected[eid]:
                    mismatches.append(f"{rel_id}[{eid}]: translated text mismatch")
                else:
                    verified_entries += 1
            else:
                if e_new.langs[lang_slot] != e_old.langs[lang_slot]:
                    mismatches.append(f"{rel_id}[{eid}]: unintended edit on untouched entry")
            # Verify all other languages untouched
            for li, (l_new, l_old) in enumerate(zip(e_new.langs, e_old.langs)):
                if li != lang_slot and l_new != l_old:
                    mismatches.append(f"{rel_id}[{eid}]: non-target language slot {li} modified")
        return len(mismatches) - before, verified_entries
