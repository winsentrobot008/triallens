# One-shot elevated setup for TrialLens + cloudflared 24x7.
# Run elevated once:  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-24x7.ps1
# Writes a status JSON to logs\install-24x7-status.json (no secrets).

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$statusPath = Join-Path $root "logs\install-24x7-status.json"
$logPath = Join-Path $root "logs\install-24x7.log"
New-Item -ItemType Directory -Force -Path (Join-Path $root "logs") | Out-Null

function Log([string]$message) {
  $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $message
  Add-Content -Path $logPath -Value $line
}

function Find-Cloudflared {
  $cmd = Get-Command cloudflared.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  $candidates = @(
    "$env:ProgramFiles\cloudflared\cloudflared.exe",
    "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe",
    "$env:LOCALAPPDATA\Microsoft\WinGet\Links\cloudflared.exe",
    "$env:USERPROFILE\cloudflared.exe"
  )
  foreach ($candidate in $candidates) {
    if (Test-Path $candidate) { return $candidate }
  }
  return $null
}

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
Log ("=== install start user={0} admin={1} root={2}" -f $env:USERNAME, $isAdmin, $root)
if (-not $isAdmin) { Log "not elevated; aborting"; Write-Host "Not elevated. Right-click this script and choose 'Run as administrator'."; exit 5 }

$status = [ordered]@{
  started_at = (Get-Date).ToString("o")
  venv_ready = $null
  python_launcher = $null
  nic_power_saving_enabled = $null
  cloudflared_exe = $null
  cloudflared_config_found = $null
  cloudflared_service = $null
  cloudflared_status = $null
  cloudflared_binpath_has_config = $null
  old_inkscript_tunnel_task = $null
  web_task = $null
  worker_task = $null
  port_8095_listener = $null
  web_process_count = $null
  worker_process_count = $null
  errors = @()
}

function Add-Error([string]$step, $err) {
  $status.errors += ("{0}: {1}" -f $step, $err)
  Log ("ERROR {0}: {1}" -f $step, $err)
}

$envPath = Join-Path $root ".env"
if (Test-Path $envPath) {
  if (-not (Select-String -Path $envPath -Pattern "^TRIALLENS_QUEUE_MODE=" -Quiet)) {
    Add-Content -Path $envPath -Value "TRIALLENS_QUEUE_MODE=worker"
    Log "set TRIALLENS_QUEUE_MODE=worker in local .env"
  }
} else {
  Add-Error "env" ".env not found at $envPath"
}

# --- 0. Python virtualenv bootstrap ---
try {
  $venvDir = Join-Path $root ".venv"
  $venvPython = Join-Path $venvDir "Scripts\python.exe"
  if (Test-Path $venvPython) {
    $status.venv_ready = $true
    Log "venv present"
  } else {
    $pyLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pyLauncher) {
      $status.python_launcher = $pyLauncher.Source
      & $pyLauncher.Source -3 -m venv $venvDir
    } elseif ($python) {
      $status.python_launcher = $python.Source
      & $python.Source -m venv $venvDir
    } else {
      throw "Python 3 not found on PATH (install Python 3.11+ first)"
    }
    if (-not (Test-Path $venvPython)) { throw "venv creation did not produce $venvPython" }
    $pipLog = Join-Path $root "logs\venv-install.log"
    & $venvPython -m pip install --upgrade pip *>> $pipLog
    & $venvPython -m pip install -r (Join-Path $root "requirements.txt") *>> $pipLog
    if ($LASTEXITCODE -ne 0) { throw "pip install failed; see logs\venv-install.log" }
    $status.venv_ready = $true
    Log "venv created and requirements installed"
  }
} catch { $status.venv_ready = $false; Add-Error "venv" $_ }

# --- 1. NIC: disable "allow the computer to turn off this device" ---
try {
  $adapters = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq "Up" })
  if ($adapters.Count -eq 0) {
    $adapters = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue)
  }
  if ($adapters.Count -eq 0) { throw "no physical network adapter found" }
  $allPower = @(Get-CimInstance -Namespace root/WMI -ClassName MSPower_DeviceEnable -ErrorAction SilentlyContinue)
  $results = @()
  foreach ($adapter in $adapters) {
    $match = $allPower | Where-Object { $_.InstanceName -like "$($adapter.PnpDeviceID)*" } | Select-Object -First 1
    if (-not $match) { continue }
    if ($match.Enable) {
      Set-CimInstance -InputObject $match -Property @{ Enable = $false }
    }
    $after = Get-CimInstance -Namespace root/WMI -ClassName MSPower_DeviceEnable -ErrorAction SilentlyContinue |
      Where-Object { $_.InstanceName -eq $match.InstanceName } | Select-Object -First 1
    $results += [bool]$after.Enable
    Log ("NIC {0} power saving enabled = {1}" -f $adapter.Name, $after.Enable)
  }
  if ($results.Count -eq 0) { throw "MSPower_DeviceEnable entry not found for active adapters" }
  $status.nic_power_saving_enabled = ($results -contains $true)
} catch { Add-Error "nic-power" $_ }

# --- 2. cloudflared service ---
try {
  $cf = Find-Cloudflared
  $status.cloudflared_exe = $cf
  if (-not $cf) { throw "cloudflared.exe not found (install: winget install --id Cloudflare.cloudflared)" }

  $cfConfigCandidates = @(
    "$env:USERPROFILE\.cloudflared\config.yml",
    "C:\Windows\System32\config\systemprofile\.cloudflared\config.yml"
  )
  $cfConfig = $cfConfigCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
  $status.cloudflared_config_found = [bool]$cfConfig
  if (-not $cfConfig) { throw "cloudflared config.yml not found; copy tunnel credentials to $env:USERPROFILE\.cloudflared" }

  Stop-ScheduledTask -TaskName "InkScript Tunnel (008-video)" -ErrorAction SilentlyContinue
  Disable-ScheduledTask -TaskName "InkScript Tunnel (008-video)" -ErrorAction SilentlyContinue | Out-Null
  $status.old_inkscript_tunnel_task = (Get-ScheduledTask -TaskName "InkScript Tunnel (008-video)" -ErrorAction SilentlyContinue).State
  Get-Process -Name cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force
  Start-Sleep -Seconds 2

  $svc = Get-Service | Where-Object { $_.Name -match "cloudflared" } | Select-Object -First 1
  if (-not $svc) {
    & $cf --config $cfConfig service install 2>&1 | ForEach-Object { Log ("cf-install: " + $_) }
    Start-Sleep -Seconds 2
    $svc = Get-Service | Where-Object { $_.Name -match "cloudflared" } | Select-Object -First 1
  }
  if (-not $svc) { throw "cloudflared service was not created" }
  Set-Service -Name $svc.Name -StartupType Automatic
  & sc.exe failure $svc.Name reset= 86400 actions= restart/5000/restart/5000/restart/5000 | Out-Null
  $status.cloudflared_service = $svc.Name

  $binpath = (& sc.exe qc $svc.Name | Select-String "BINARY_PATH_NAME").Line
  $status.cloudflared_binpath_has_config = ($binpath -match "\.cloudflared")

  Start-Service -Name $svc.Name -ErrorAction Continue
  Start-Sleep -Seconds 4
  if ((Get-Service -Name $svc.Name).Status -ne "Running") {
    $sysDir = "C:\Windows\System32\config\systemprofile\.cloudflared"
    New-Item -ItemType Directory -Force -Path $sysDir | Out-Null
    Copy-Item -Force $cfConfig (Join-Path $sysDir "config.yml")
    Start-Service -Name $svc.Name -ErrorAction Continue
    Start-Sleep -Seconds 4
  }
  $status.cloudflared_status = (Get-Service -Name $svc.Name).Status.ToString()
  Log ("cloudflared service {0} status {1}" -f $svc.Name, $status.cloudflared_status)
} catch { Add-Error "cloudflared" $_ }

# --- 3. Stop ad-hoc TrialLens processes so tasks own the service ---
try {
  Get-CimInstance Win32_Process |
    Where-Object { $_.Name -eq "python.exe" -and $_.CommandLine -like "*triallens*" -and ($_.CommandLine -like "*uvicorn app.main:app*" -or $_.CommandLine -like "*app.worker*") } |
    ForEach-Object { Log ("stopping ad-hoc pid " + $_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Start-Sleep -Seconds 3
} catch { Add-Error "stop-adhoc" $_ }

# --- 4. Scheduled tasks: 1 web + 1 worker, run whether logged on or not ---
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$trigger = New-ScheduledTaskTrigger -AtStartup

$taskDefs = @(
  @{ Name = "TrialLens Origin (8095)"; Mode = "web" },
  @{ Name = "TrialLens Worker"; Mode = "worker" }
)
foreach ($def in $taskDefs) {
  try {
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
      -Argument ("-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"{0}`" -Mode {1}" -f (Join-Path $PSScriptRoot "run-service.ps1"), $def.Mode) `
      -WorkingDirectory $root
    Register-ScheduledTask -TaskName $def.Name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Log ("registered task " + $def.Name)
  } catch { Add-Error ("register " + $def.Name) $_ }
}

# --- 5. Start tasks and verify ---
try {
  Start-ScheduledTask -TaskName "TrialLens Origin (8095)"
  Start-ScheduledTask -TaskName "TrialLens Worker"
  Start-Sleep -Seconds 15

  $status.web_task = (Get-ScheduledTask -TaskName "TrialLens Origin (8095)").State.ToString()
  $status.worker_task = (Get-ScheduledTask -TaskName "TrialLens Worker").State.ToString()

  $listener = Get-NetTCPConnection -LocalPort 8095 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  $status.port_8095_listener = if ($listener) { [bool]$true } else { [bool]$false }

  $procs = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq "python.exe" -and $_.CommandLine -like "*triallens*" }
  $status.web_process_count = @($procs | Where-Object { $_.CommandLine -like "*uvicorn app.main:app*" }).Count
  $status.worker_process_count = @($procs | Where-Object { $_.CommandLine -like "*app.worker*" }).Count
  Log ("verify web_task={0} worker_task={1} listener={2} web={3} worker={4}" -f $status.web_task, $status.worker_task, $status.port_8095_listener, $status.web_process_count, $status.worker_process_count)
} catch { Add-Error "verify" $_ }

$status.finished_at = (Get-Date).ToString("o")
$status | ConvertTo-Json -Depth 5 | Set-Content -Path $statusPath -Encoding UTF8
Write-Host "DONE -> $statusPath"
