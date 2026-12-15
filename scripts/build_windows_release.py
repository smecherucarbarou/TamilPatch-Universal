"""Build a standalone Windows portable release ZIP and SHA-256 checksums."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
DIST = ROOT / "dist"
BUILD = ROOT / "build"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    sys.path.insert(0, str(SRC))
    from tamilpatch import __version__

    app_name = "TamilPatchUniversal"
    release_stem = f"TamilPatch-Universal-v{__version__}-win64-portable"
    stage_dir = DIST / release_stem
    zip_path = DIST / f"{release_stem}.zip"
    sums_path = DIST / "SHA256SUMS.txt"

    if BUILD.exists():
        shutil.rmtree(BUILD)
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    if zip_path.exists():
        zip_path.unlink()

    entry_script = SRC / "tamilpatch" / "cli.py"
    profiles_dir = SRC / "tamilpatch" / "profiles"
    rage_cs_dir = SRC / "tamilpatch" / "engines" / "rage" / "cs"
    remsg_lic = SRC / "tamilpatch" / "engines" / "re_engine" / "vendor" / "LICENSE.REMSG_Converter"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        app_name,
        "--paths",
        str(SRC),
        "--add-data",
        f"{profiles_dir};tamilpatch/profiles",
        "--add-data",
        f"{rage_cs_dir};tamilpatch/engines/rage/cs",
        "--add-data",
        f"{remsg_lic};tamilpatch/engines/re_engine/vendor",
        "--hidden-import",
        "mmh3",
        "--hidden-import",
        "chardet",
        "--hidden-import",
        "tamilpatch.ui.app",
        *(["--hidden-import", "zstandard"] if sys.version_info < (3, 14) else []),
        str(entry_script),
    ]
    print("Running PyInstaller:", " ".join(cmd))
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    pyinst_out = DIST / app_name
    shutil.move(str(pyinst_out), str(stage_dir))

    # Add portable marker, license notices, and README
    (stage_dir / "portable.mode").write_text(
        "Portable mode enabled: user config and dependency paths are stored in ./config/\n",
        encoding="utf-8",
    )
    for fname in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", "CHANGELOG.md"):
        src_doc = ROOT / fname
        if src_doc.is_file():
            shutil.copy2(src_doc, stage_dir / fname)

    # Create portable ZIP
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(stage_dir.rglob("*")):
            if file_path.is_file():
                arcname = f"{release_stem}/{file_path.relative_to(stage_dir).as_posix()}"
                zf.write(file_path, arcname)

    zip_sha = sha256_file(zip_path)
    sums_path.write_text(f"{zip_sha}  {zip_path.name}\n", encoding="utf-8")
    print(f"Created: {zip_path} ({zip_path.stat().st_size / (1024 * 1024):.2f} MB)")
    print(f"SHA-256: {zip_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
