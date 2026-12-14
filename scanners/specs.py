"""Plain-text system summary for support requests (read-only).

Serial numbers, the computer name and the user name are left out on purpose:
people paste this into public forums.
"""
import platform

import psutil

from core.state import IS_WINDOWS
from core.util import format_bytes, get_local_version
from scanners import drives
from scanners.posture import run_powershell
from scanners.system import get_ram_details

_PS = r"""
$ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$cv=Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$os=Get-CimInstance Win32_OperatingSystem; $bb=Get-CimInstance Win32_BaseBoard; $bios=Get-CimInstance Win32_BIOS
@{ ok=$true; os="$($os.Caption)"; display="$($cv.DisplayVersion)"; build="$($cv.CurrentBuild).$($cv.UBR)"; arch="$($os.OSArchitecture)"
   cpu="$(@(Get-CimInstance Win32_Processor)[0].Name)"; board="$($bb.Manufacturer) $($bb.Product)"; bios="$($bios.SMBIOSBIOSVersion)"
   gpus=@(Get-CimInstance Win32_VideoController | ForEach-Object { "$($_.Name) (driver $($_.DriverVersion))" }) } | ConvertTo-Json -Compress
"""


def specs_text(ps=run_powershell, report=drives.report, ram=get_ram_details):
    d = (ps(_PS, 60) if IS_WINDOWS else None) or {}
    ram_info = ram() or {}
    ram_type = str(ram_info.get("ram_type") or "").strip()
    gpus = d.get("gpus") or []
    gpus = [gpus] if isinstance(gpus, str) else gpus
    v = get_local_version()
    unknown = "Not reported"
    lines = [
        "System specs",
        "Windows: " + (f"{d.get('os', '').strip()} {d.get('display', '')} (build {d.get('build', '')}, "
                       f"{d.get('arch', '')})" if d.get("os") else platform.platform()),
        f"CPU: {(d.get('cpu') or '').strip() or platform.processor() or unknown} "
        f"({psutil.cpu_count(logical=False) or '?'} cores, {psutil.cpu_count() or '?'} threads)",
        f"RAM: {format_bytes(psutil.virtual_memory().total)}"
        + (f" {ram_type}" if ram_type and ram_type.lower() != "unknown" else ""),
        *([f"GPU: {g}" for g in gpus] or [f"GPU: {unknown}"]),
        f"Motherboard: {(d.get('board') or '').strip() or unknown}",
        f"BIOS: {(d.get('bios') or '').strip() or unknown}",
        *[f"Drive {r['letter']}: {r['model']}, {r['type']}, {r['free_fmt']} free of {r['size_fmt']}"
          for r in report()["drives"]],
        f"WindowZen Optimizer: {v.get('version', '')} (build {v.get('build', '')})",
    ]
    return "\n".join(lines)
