# TrialLens supervised entry point for Windows scheduled tasks.
# Usage: powershell -File scripts\run-service.ps1 -Mode web|worker

param(
  [ValidateSet("web", "worker")]
  [string]$Mode = "web",
  [int]$Port = 8095,
  [string]$HostName = "127.0.0.1"
)

$ErrorActionPreference = "Stop"
$ProductRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProductRoot

$logDir = Join-Path $ProductRoot "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$bootstrapLog = Join-Path $logDir "run-service.log"
$outLog = Join-Path $logDir "$Mode.out.log"
$errLog = Join-Path $logDir "$Mode.err.log"
foreach ($file in @($outLog, $errLog)) {
  if ((Test-Path $file) -and ((Get-Item $file).Length -gt 50MB)) {
    Move-Item -Force $file "$file.1"
  }
}

function Note([string]$message) {
  $line = "[{0}] {1} {2}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Mode, $message
  Add-Content -Path $bootstrapLog -Value $line
}
Note "start"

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

$venvPython = Join-Path $ProductRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
  Note "venv missing: $venvPython"
  Write-Host "TrialLens virtualenv is missing: $venvPython"
  exit 2
}

if ($Mode -eq "worker") {
  $env:TRIALLENS_QUEUE_MODE = "worker"
  & $venvPython -m app.worker 1>> $outLog 2>> $errLog
} else {
  if (-not $env:TRIALLENS_PORT) { $env:TRIALLENS_PORT = "$Port" }
  if (-not $env:TRIALLENS_HOST) { $env:TRIALLENS_HOST = "$HostName" }
  & $venvPython -m uvicorn app.main:app --host $env:TRIALLENS_HOST --port $env:TRIALLENS_PORT 1>> $outLog 2>> $errLog
}

$code = $LASTEXITCODE
Note "exit $code"
exit $code
