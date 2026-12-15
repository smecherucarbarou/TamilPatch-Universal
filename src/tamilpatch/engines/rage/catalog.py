"""RDR1 PS5 resource discovery, string table scanning, and English catalog extraction."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
import hashlib
import json
import os
from pathlib import Path
import re
import struct
from typing import Any

from tamilpatch.core.glossary import DEFAULT_TOKEN_RE, is_translatable
from tamilpatch.core.portability import display_path, sha256_bytes, win_path
from tamilpatch.engines.rage import clear_resource, localize, ps5_strings
from tamilpatch.engines.rage.ps5_strings import check

EXPORT_NAME = re.compile(r"0x[0-9a-f]{8}|[^/]+\.(?:slist|ctb)", re.IGNORECASE)

CATEGORY_RULES = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("main-menu", r"^StartScreen_|^(?:Common_(?:Play|ContinueWithoutSaving)|New_Game)$"),
        ("pause-menu", r"^(?:pm|pause|displayoption|configcontroller|option|save)_|_pause$"),
        ("tutorial", r"tutorial|(?:^|_)tut(?:_|\d|$)|(?:^|_)help(?:_|$)"),
        ("objective", r"(?:^|_)(?:obj|objective)(?:_|\d|$)"),
        ("map", r"(?:^|_)(?:map|blip)(?:_|\d|$)|^blip(?:[A-Z]|$)"),
        ("inventory", r"^Satchel(?:Tab|_)|^(?:inventory|inv|weapon|outfit|item)_|^UI_Weapons$|(?:^|_)inventory_"),
        ("hud", r"(?:^|_)(?:hud|prompt|focusprompt|notification|deathmsg)(?:_|\d|$)|^pickup_|^Mission_Complete$"),
        (
            "horseback-dialogue",
            r"(?:horse|horses?|ride|riding|travel|wagon).*banter|banter.*(?:horse|ride|travel|wagon)|"
            r"^intro01_(?:longbanter|shortbanter|ride|offhorse)_.*_\d+$",
        ),
        (
            "ambient-dialogue",
            r"^(?:caucasian|hispanic|black|asian|mexican|law|gang)_[\w]*\d$|"
            r"^player_.*msg\d+_\d+$|_(?:ambient|greet|yell|shout)[\w]*\d$",
        ),
        (
            "mission-dialogue",
            r"^(?:intro|home|marshal|ranch|rebel|merchant|mexarmy|mexgirl|anthro|fbi|grave|fort|gun|outlaw)\d+_.*_\d+$",
        ),
    )
)


def joaat(text: str) -> int:
    h = 0
    for ch in text.lower():
        h = ((h + ord(ch)) * 1025) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h * 9) & 0xFFFFFFFF
    return ((h ^ (h >> 11)) * 32769) & 0xFFFFFFFF


def fingerprint(rows: list[dict[str, str]]) -> str:
    payload = json.dumps(
        sorted((r["id"].split(":")[-1], r["text"]) for r in rows),
        ensure_ascii=False,
    ).encode("utf-8")
    return sha256_bytes(payload)


def extract_labels(blob: bytes) -> dict[str, str]:
    pos = 68
    result: dict[str, str] = {}
    for _ in range(struct.unpack_from("<I", blob, 64)[0]):
        size = struct.unpack_from("<I", blob, pos)[0]
        name = blob[pos + 4 : pos + 4 + size].decode("latin1")
        pos += 5 + size
        check(blob[pos - 1] == 0, "label terminator")
        key = f"{joaat(name):08X}"
        check(key not in result, "ambiguous label")
        result[key] = name
    check(pos == struct.unpack_from("<I", blob, 4)[0], "label boundary")
    return result


def classify_legacy(label: str, stems: set[str], numbered: bool) -> str:
    low = label.lower()
    if any(low[:i] in stems for i in range(len(low)) if low[i:].isdigit()):
        return "subtitle"
    if re.search(
        r"(^|_)(ui|hud|menu|prompt|focusprompt|tut|tutorial|blip|achievement|stat|obj|button|help|option|title|desc)(_|$)",
        low,
    ):
        return "ui-candidate"
    if numbered or re.search(r"_(v\d+_\w+|[a-z]{2}\d*)_\d+$|_(banter|shout|greet|yell|speech)", low):
        return "dialogue-candidate"
    return "review"


def classify_extended(label: str, source: str, legacy: str) -> str:
    plain = DEFAULT_TOKEN_RE.sub("", source).strip()
    if not is_translatable(plain)[0] or re.fullmatch(r"0x[\dA-Fa-f]+", plain):
        return "internal"
    if legacy == "subtitle":
        return "subtitle"
    for name, pattern in CATEGORY_RULES:
        if pattern.search(label):
            return name
    return legacy


def ui_labels(content_dir: Path) -> set[str]:
    result: set[str] = set()
    ui_dir = win_path(content_dir / "ui")
    if not ui_dir.is_dir():
        return result
    for path in ui_dir.rglob("*.xml"):
        for label in re.findall(rb'<UILabel\b[^>]*?\btext="([A-Za-z0-9_]+)"', path.read_bytes(), re.I):
            result.add(label.decode().lower())
    return result


def _has_exports(folder: Path) -> bool:
    try:
        wf = win_path(folder)
        if not wf.is_dir():
            return False
        return any(p.is_file() and EXPORT_NAME.fullmatch(p.name) for p in wf.iterdir())
    except OSError:
        return False


def discover_strings_dir(selected: Path) -> tuple[Path, Path]:
    """Locate exported RDR1 strings directory, returning (root_dir, strings_dir)."""
    selected = Path(selected).resolve()
    if not win_path(selected).is_dir():
        raise ValueError(
            "Selected resources folder does not exist. Choose the folder with your exported RDR1 string resources."
        )

    candidates: list[Path] = []
    visited: set[str] = set()
    queue: deque[tuple[Path, int]] = deque([(selected, 0)])
    nested_names = {"samples", "strings", "exports", "resources", "rdr1", "rdr", "extract", "extracted"}

    while queue:
        folder, depth = queue.popleft()
        norm = os.path.normcase(os.path.abspath(str(folder)))
        if norm in visited:
            continue
        visited.add(norm)
        if _has_exports(folder):
            candidates.append(folder.resolve())
            if folder.name.lower() == "strings":
                continue
        if depth >= 5:
            continue
        try:
            children = sorted(win_path(folder).iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            cname = child.name.lower()
            if cname in nested_names or cname == folder.name.lower() or depth == 0:
                queue.append((folder / child.name, depth + 1))

    paths = list(dict.fromkeys(candidates))
    named = [p for p in paths if p.name.lower() == "strings"]
    if named:
        paths = named
    if len(paths) != 1:
        if paths:
            raise ValueError(
                "Found multiple exported strings folders. Please select the specific 'samples' or 'strings' folder."
            )
        raise ValueError(
            "No supported RDR1 strings export found in that folder. "
            "Select your extracted 'samples' or 'strings' folder containing 0xXXXXXXXX files."
        )
    strings = paths[0]
    root_dir = strings.parent if strings.name.lower() == "strings" else strings
    return root_dir, strings


def inventory_strings(strings_dir: Path) -> dict[str, str]:
    records: dict[str, str] = {}
    root = Path(strings_dir).resolve()
    wroot = win_path(root)
    for path in sorted(wroot.rglob("*")):
        if not path.is_file() or not EXPORT_NAME.fullmatch(path.name):
            continue
        rel = path.relative_to(wroot)
        logical = (root / rel).resolve()
        if not logical.is_relative_to(root):
            raise ValueError(f"Export points outside selected folder: {display_path(logical)}")
        with path.open("rb") as stream:
            records[rel.as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return records


def scan_strings(strings_dir: Path, names: dict[str, str] | None = None) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    wroot = win_path(strings_dir)
    paths = sorted(wroot.rglob("*")) if names is None else [win_path(strings_dir / n) for n in names]
    for path in paths:
        if not path.is_file():
            continue
        blob = path.read_bytes()
        kind = "other"
        rec: dict[str, Any] = {
            "name": path.relative_to(wroot).as_posix(),
            "size": len(blob),
            "sha256": sha256_bytes(blob),
        }
        try:
            if blob.startswith(b"RSC\x05"):
                kind = "rsc"
                raw = clear_resource.decode(blob)
                doc = localize.export(raw, "st-le")
                check(localize.restore(raw, doc) == raw, "binary drift")
                rec.update(decoded=sha256_bytes(raw), length=len(raw), groups={"rsc": fingerprint(doc["rows"])})
                rows = doc["rows"]
            elif blob.startswith(b"\x0e\0\0\0"):
                kind = "segmented"
                rows, _ = ps5_strings.segmented(blob)
                groups: dict[str, list[dict[str, str]]] = {}
                for row in rows:
                    groups.setdefault(row["id"].split(":")[0], []).append(row)
                rec.update(groups={k: fingerprint(v) for k, v in groups.items()})
                check(ps5_strings.segmented(blob, rows)[1] == blob, "binary drift")
            elif path.suffix == ".slist":
                kind = "slist"
                doc = localize.export(blob, "utf8")
                check(localize.restore(blob, doc) == blob, "text drift")
                rows = doc["rows"]
                lines = blob.decode().splitlines()
                check(
                    lines[0] == f"NumStreamables {len(lines) - 1}"
                    and all(x.startswith("Streamable ") for x in lines[1:]),
                    "list count",
                )
                rec.update(streamables=len(lines) - 1)
            else:
                raise ValueError("header " + blob[:8].hex())
            rec.update(rows=len(rows), empty=sum(not r["text"] for r in rows))
        except Exception as exc:
            rec.update(error=f"{type(exc).__name__} {str(exc)[:90]}")
            kind += "-failed"
        rec["kind"] = kind
        records.append(rec)
    return records


def extract_catalog_rows(
    strings_dir: Path,
    manifest_records: list[dict[str, Any]],
    content_dir: Path | None = None,
    *,
    extended: bool = True,
) -> list[dict[str, Any]]:
    ui = ui_labels(content_dir) if content_dir else set()
    grouped: dict[tuple[Path, str], list[str]] = defaultdict(list)
    streams: dict[Path, set[str]] = {}

    for rec in manifest_records:
        parent = Path(rec["name"]).parent
        if rec["kind"] == "rsc":
            grouped[parent, rec["groups"]["rsc"]].append(rec["name"])
        elif rec["kind"] == "slist":
            blob = win_path(strings_dir / rec["name"]).read_bytes()
            check(sha256_bytes(blob) == rec["sha256"], "list drift")
            streams[parent] = {
                s[20:].lower()
                for s in blob.decode().splitlines()
                if s.lower().startswith("streamable subtitle_")
            }

    output: list[dict[str, Any]] = []
    for rec in manifest_records:
        if rec["kind"] != "segmented":
            continue
        name = rec["name"]
        path = Path(name)
        pack = "base" if len(path.parts) == 1 else path.parts[1]
        data = win_path(strings_dir / name).read_bytes()
        check(sha256_bytes(data) == rec["sha256"], "table drift")
        ids = extract_labels(data)
        numbered = all(re.search(r"\d$", s) for s in ids.values()) and len(ids) < 100
        resources = grouped[path.parent, rec["groups"]["0"]]
        for row in localize.export(data, "ps5-segments")["rows"]:
            segment, _, key = row["id"].split(":")
            if segment != "0":
                continue
            label = ids[key]
            group = (
                "ui-label"
                if label.lower() in ui
                else classify_legacy(label, streams.get(path.parent, set()), numbered)
            )
            if extended:
                group = classify_extended(label, row["text"], group)
            output.append(
                {
                    "id": f"{name}/en/{key}",
                    "pack": pack,
                    "category": group,
                    "table": name,
                    "resource": "|".join(resources),
                    "label": label,
                    "key": key,
                    "source": row["text"],
                    "translation": "",
                }
            )
    return output


def summarize_coverage(
    rows: list[dict[str, Any]],
    integrated: set[str] | tuple[str, ...] = (),
    build_failures: list[str] | tuple[str, ...] = (),
    categories: list[str] | None = None,
    pack: str | None = None,
    skipped: list[str] | tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    applied, failed, excluded = set(integrated), set(build_failures), set(skipped)
    buckets: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for row in rows:
        group = buckets[row["pack"], row["category"]]
        status = row.get("status", "untranslated")
        eid = row["id"]
        ambiguous = not row["resource"] or "|" in row["resource"]
        group["total"] += 1
        group["translated"] += int(bool(row["translation"] and status not in ("failed_validation", "skipped")))
        group["integrated"] += int(eid in applied)
        group["ambiguous"] += int(ambiguous or row["category"] in ("review", "ui-candidate", "dialogue-candidate"))
        group["failed"] += int(status == "failed_validation" or eid in failed)
        group["skipped"] += int(
            eid in excluded
            or status == "skipped"
            or ambiguous
            or row["category"] == "internal"
            or (categories is not None and row["category"] not in categories)
            or (pack is not None and row["pack"] != pack)
        )
        group["untranslated"] += int(not bool(row["translation"]))
    return [{"pack": p, "category": c, **counts} for (p, c), counts in sorted(buckets.items())]
