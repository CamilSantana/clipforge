# Instalación de ClipForge en Windows (Fenrir). Ejecutar en PowerShell normal (no admin):
#   powershell -ExecutionPolicy Bypass -File scripts\instalar.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

function Need($cmd, $wingetId) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Host "Instalando $wingetId..."
        winget install --id $wingetId -e --accept-source-agreements --accept-package-agreements --scope user
    }
}

Need "py" "Python.Python.3.12"
Need "node" "OpenJS.NodeJS.LTS"
Need "ffprobe" "Gyan.FFmpeg"
$env:Path = [Environment]::GetEnvironmentVariable("Path", "User") + ";" + [Environment]::GetEnvironmentVariable("Path", "Machine")

Write-Host "Motor (Python)..."
Set-Location "$Root\engine"
if (-not (Test-Path ".venv")) { py -3.12 -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null
& .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
& .\.venv\Scripts\python.exe -m pytest -q

Write-Host "Dashboard (SvelteKit)..."
Set-Location "$Root\apps\dashboard"
npm ci
npm run build

# Arranque automático al iniciar sesión, con reinicio si se cae (autocuración).
$python = "$Root\engine\.venv\Scripts\pythonw.exe"
$action = New-ScheduledTaskAction -Execute $python -Argument "-m clipforge" -WorkingDirectory "$Root\engine"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName "ClipForge" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName "ClipForge"

Write-Host ""
Write-Host "Listo. Abre http://127.0.0.1:8765 y entra con la llave de:"
Write-Host "  $env:LOCALAPPDATA\ClipForge\session.token"
