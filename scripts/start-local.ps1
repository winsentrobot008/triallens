# TrialLens local start (Windows PowerShell)
# Usage:  .\scripts\start-local.ps1
# Optional: .\scripts\start-local.ps1 -Port 8095 -HostName 127.0.0.1

param(
  [int]$Port = 8095,
  [string]$HostName = "127.0.0.1"
)

$ErrorActionPreference = "Stop"
$ProductRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProductRoot

$envFile = Join-Path $ProductRoot ".env"
if (Test-Path $envFile) {
  Get-Content $envFile | ForEach-Object {
    $line = $_.Trim()
    if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
      $name, $value = $line.Split("=", 2)
      $name = $name.Trim()
      if ($name -and -not [Environment]::GetEnvironmentVariable($name, "Process")) {
        [Environment]::SetEnvironmentVariable($name, $value.Trim(), "Process")
      }
    }
  }
}

if (-not $env:TRIALLENS_PORT) { $env:TRIALLENS_PORT = "$Port" }
if (-not $env:TRIALLENS_HOST) { $env:TRIALLENS_HOST = $HostName }
if (-not $env:TRIALLENS_PUBLIC_BASE_URL) { $env:TRIALLENS_PUBLIC_BASE_URL = "http://${HostName}:${Port}" }

$venvPython = Join-Path $ProductRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
  Write-Host "Creating Python virtual environment..."
  python -m venv .venv
  & $venvPython -m pip install --upgrade pip
  & $venvPython -m pip install -r requirements.txt
}

$engineModules = Join-Path $ProductRoot "engine\node_modules"
if (-not (Test-Path $engineModules)) {
  Write-Host "Installing Playwright engine dependencies..."
  Push-Location (Join-Path $ProductRoot "engine")
  try {
    npm install
  } finally {
    Pop-Location
  }
}

Write-Host "Starting TrialLens on http://${HostName}:${Port} ..."
& $venvPython -m uvicorn app.main:app --host $HostName --port $Port
