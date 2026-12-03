#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WIN_PS1="$(wslpath -w "$SCRIPT_DIR/run_windows.ps1")"

case "${1:-}" in
    --verify)
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$WIN_PS1" -VerifyOnly
        ;;
    --stop|stop)
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$WIN_PS1" -StopOnly
        ;;
    --fg)
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$WIN_PS1" -Foreground
        ;;
    *)
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$WIN_PS1"
        ;;
esac
