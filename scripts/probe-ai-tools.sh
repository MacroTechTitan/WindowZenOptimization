#!/usr/bin/env bash
# Report which AI-workstation tools and GPU data sources exist on this machine.
# Read-only: every command here only queries (versions, lists, sizes).
# Usage: bash scripts/probe-ai-tools.sh
set -uo pipefail
cd "$(dirname "$0")/.."

echo "== CLI tools on PATH"
for t in nvidia-smi rocm-smi ollama docker conda uv npm yarn pip powercfg; do
  p="$(command -v "$t" 2>/dev/null || true)"
  printf '  %-11s %s\n' "$t" "${p:-(absent)}"
done

echo "== nvidia-smi query (if present)"
if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv,noheader || true
else
  echo "  (no nvidia-smi)"
fi

echo "== Video controllers (WMI)"
powershell -NoProfile -NonInteractive -Command \
  "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterCompatibility,AdapterRAM,DriverVersion,DriverDate,PNPDeviceID | ConvertTo-Json -Compress" || true

echo "== GPU perf counters available?"
powershell -NoProfile -NonInteractive -Command \
  "(Get-Counter -ListSet 'GPU Engine','GPU Process Memory' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty CounterSetName) -join ', '" || true

echo "== Power schemes (read-only list)"
powercfg /list || true

echo "== Page file (WMI)"
powershell -NoProfile -NonInteractive -Command \
  "Get-CimInstance Win32_PageFileUsage | Select-Object Name,AllocatedBaseSize,CurrentUsage,PeakUsage | ConvertTo-Json -Compress; (Get-CimInstance Win32_ComputerSystem).AutomaticManagedPagefile" || true

echo "== Thermal zone (WMI, may need admin)"
powershell -NoProfile -NonInteractive -Command \
  "try { Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | Select-Object InstanceName,CurrentTemperature | ConvertTo-Json -Compress } catch { 'unavailable: ' + \$_.Exception.Message }" || true

echo "== Elevated?"
powershell -NoProfile -NonInteractive -Command \
  "([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)" || true

echo "== Python packages"
python -c "import psutil, flask; print('psutil', psutil.__version__, 'flask', flask.__version__)"
python -c "import pytest; print('pytest', pytest.__version__)" 2>/dev/null || echo "  pytest absent (unittest will be used)"
