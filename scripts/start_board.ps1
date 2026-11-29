# Start the board collector + page server hidden in the background (no console window), then print the URL.
# Usage: powershell -ExecutionPolicy Bypass -File scripts\start_board.ps1 [-PythonW <path to pythonw.exe>]
param([string]$PythonW = "")
$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
if (-not $PythonW) {
    $py = (Get-Command python -ErrorAction Stop).Source
    $PythonW = Join-Path (Split-Path -Parent $py) 'pythonw.exe'
}
$Script = Join-Path $Repo 'board\status_board.py'
Start-Process -WindowStyle Hidden -FilePath $PythonW -ArgumentList @('-I', ('"' + $Script + '"')) -WorkingDirectory $Repo
Write-Host "Board starting: http://127.0.0.1:8787/ (port from config)"
