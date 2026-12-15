"""Reusable declarative DependencySpec definitions."""
from __future__ import annotations

from tamilpatch.core.adapter_api import DependencySpec

MAGIC_RDR_SHA256 = "d66af304a94282b22a475a5f9aabc67e8d6bd5a4263ba895502124e31a3083ea"

MAGIC_RDR_SPEC = DependencySpec(
    id="magic_rdr_1_3_10",
    display_name="Magic-RDR v1.3.10 Archive Tool",
    tier="build_existing",
    reason_plain_english=(
        "Required to safely repack modified RDR1 PS5 string archives (strings_ps5.rpf). "
        "Because Magic-RDR is copyrighted without a redistribution license, you must download "
        "v1.3.10 from its official release page and locate the ZIP once."
    ),
    license_name="All Rights Reserved (User-Supplied)",
    redistribution_allowed=False,
    auto_download_allowed=False,
    official_url="https://github.com/Foxxyyy/Magic-RDR/releases/tag/v1.3.10",
    download_url=None,
    expected_filename="MagicRDR_v1.3.10.zip",
    expected_sha256=MAGIC_RDR_SHA256,
    min_version="1.3.10",
    env_var="MAGIC_RDR_ZIP",
    config_key="magic_rdr_1_3_10",
)

DOTNET_CSC_SPEC = DependencySpec(
    id="dotnet_framework_csc",
    display_name=".NET Framework 4.x C# Compiler (csc.exe)",
    tier="build_existing",
    reason_plain_english=(
        "Built into Windows. Used to compile the tiny local RDR1 archive bridge helper against your "
        "supplied Magic-RDR runtime."
    ),
    license_name="Microsoft Windows Component",
    redistribution_allowed=False,
    auto_download_allowed=False,
    official_url="https://dotnet.microsoft.com/en-us/download/dotnet-framework",
    expected_filename="csc.exe",
    env_var="TAMILPATCH_CSC_EXE",
    config_key="dotnet_framework_csc",
    system_paths=(
        r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe",
        r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
    ),
)

NOTO_SANS_TAMIL_SPEC = DependencySpec(
    id="noto_sans_tamil_font",
    display_name="Noto Sans Tamil Font (OFL-1.1)",
    tier="native_font",
    reason_plain_english=(
        "Open-source Tamil font used to render Native Tamil glyphs for bitmap/SDF font atlases. "
        "Not required for Tanglish mode."
    ),
    license_name="SIL Open Font License 1.1 (OFL-1.1)",
    redistribution_allowed=True,
    auto_download_allowed=True,
    official_url="https://fonts.google.com/noto/specimen/Noto+Sans+Tamil",
    download_url=(
        "https://raw.githubusercontent.com/notofonts/tamil/main/fonts/NotoSansTamil/"
        "unhinted/ttf/NotoSansTamil-Regular.ttf"
    ),
    expected_filename="NotoSansTamil-Regular.ttf",
    env_var="TAMILPATCH_TAMIL_FONT",
    config_key="noto_sans_tamil_font",
    system_paths=(
        r"C:\Windows\Fonts\NotoSansTamil-Regular.ttf",
        r"C:\Windows\Fonts\Nirmala.ttc",
    ),
)
