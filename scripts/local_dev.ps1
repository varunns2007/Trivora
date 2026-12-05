# Local non-Docker development launcher for Windows PowerShell
# Starts Inventory (8003), Orders (8002), Gateway (8000), and SentinelLoop Controller (8080)

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path "$PSScriptRoot\..").Path
$Token = if ($env:APPROVAL_TOKEN) { $env:APPROVAL_TOKEN } else { "change-me-local-dev-token" }
$PyCmd = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } else { "$env:LOCALAPPDATA\Microsoft\WindowsApps\python.exe" }

Write-Host "Starting Inventory on port 8003..."
Start-Process powershell -WorkingDirectory $Root -ArgumentList "-NoExit", "-Command", "`$env:SERVICE='inventory'; `$env:VERSION='v1'; `$env:DOWNSTREAM=''; `$env:DEMO_MODE='true'; `$env:APPROVAL_TOKEN='$Token'; & '$PyCmd' -m uvicorn app:app --host 127.0.0.1 --port 8003"

Write-Host "Starting Orders on port 8002..."
Start-Process powershell -WorkingDirectory $Root -ArgumentList "-NoExit", "-Command", "`$env:SERVICE='orders'; `$env:VERSION='v1'; `$env:DOWNSTREAM='http://127.0.0.1:8003'; `$env:DEMO_MODE='true'; `$env:APPROVAL_TOKEN='$Token'; & '$PyCmd' -m uvicorn app:app --host 127.0.0.1 --port 8002"

Write-Host "Starting Gateway on port 8000..."
Start-Process powershell -WorkingDirectory $Root -ArgumentList "-NoExit", "-Command", "`$env:SERVICE='gateway'; `$env:VERSION='v1'; `$env:DOWNSTREAM='http://127.0.0.1:8002'; `$env:DEMO_MODE='true'; `$env:APPROVAL_TOKEN='$Token'; & '$PyCmd' -m uvicorn app:app --host 127.0.0.1 --port 8000"

Write-Host "Starting SentinelLoop Controller on port 8080 (INFRA_MODE=http)..."
Start-Process powershell -WorkingDirectory $Root -ArgumentList "-NoExit", "-Command", "`$env:INFRA_MODE='http'; `$env:GATEWAY_URL='http://127.0.0.1:8000'; `$env:ORDERS_URL='http://127.0.0.1:8002'; `$env:INVENTORY_URL='http://127.0.0.1:8003'; `$env:DEMO_MODE='true'; `$env:APPROVAL_TOKEN='$Token'; & '$PyCmd' -m uvicorn backend.main:app --host 127.0.0.1 --port 8080 --workers 1"

Write-Host "All backend services launched! Next, run: npm --prefix frontend run dev"
Write-Host "Then open http://localhost:5173 (Operator token: $Token)"
