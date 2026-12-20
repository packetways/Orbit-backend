$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
$python = if ($env:ORBIT_PYTHON) { $env:ORBIT_PYTHON } else { "C:\ai\ComfyUI_windows_portable\python_embeded\python.exe" }
if (Get-NetTCPConnection -LocalPort 8797 -State Listen -ErrorAction SilentlyContinue) { throw "Port 8797 is already in use" }
& $python -u backend/server.py
