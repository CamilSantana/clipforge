<#
Instala Puente (una sola vez). Ejecutar en PowerShell normal (no como admin):
  powershell -ExecutionPolicy Bypass -File C:\Users\fenri\proyectos\clipforge\puente\instalar.ps1
Te pide el token de GitHub de solo lectura; no se muestra ni se guarda en texto plano.
#>
$ErrorActionPreference = 'Stop'
$home_ = Join-Path $env:LOCALAPPDATA 'Puente'
New-Item -ItemType Directory -Force -Path $home_ | Out-Null
Copy-Item (Join-Path $PSScriptRoot 'Puente.ps1') (Join-Path $home_ 'Puente.ps1') -Force

$cfg = [ordered]@{
    repo = 'CamilSantana/clipforge'
    rama = 'main'
    proyecto = 'C:\Users\fenri\proyectos\clipforge'
    logs_publicos = 'C:\Users\fenri\proyectos\puente-logs'
}
$cfg | ConvertTo-Json | Set-Content (Join-Path $home_ 'config.json') -Encoding UTF8

$tokFile = Join-Path $home_ 'token.dat'
if (-not (Test-Path $tokFile) -or $args -contains '-NuevoToken') {
    $sec = Read-Host -AsSecureString 'Pega el token de GitHub (solo lectura, repo clipforge)'
    $sec | ConvertFrom-SecureString | Set-Content $tokFile   # DPAPI: solo tu usuario puede descifrarlo
}

# Marca como hechas las tareas que ya existan, para no re-ejecutar historia vieja.
$estado = Join-Path $home_ 'estado.json'
if (-not (Test-Path $estado)) {
    [pscustomobject]@{ sha = ''; hechas = @() } | ConvertTo-Json | Set-Content $estado -Encoding UTF8
}

# conhost --headless: sin ventana (Windows Terminal ignora -WindowStyle Hidden y parpadea).
$action = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument "--headless powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$home_\Puente.ps1`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 2)
$logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2) -StartWhenAvailable
Register-ScheduledTask -TaskName 'Puente' -Action $action -Trigger @($trigger, $logon) -Settings $settings -Description 'Trae el código y tareas de Claude desde el repo privado (solo salida).' -Force | Out-Null
Write-Host 'Puente instalado. Revisa cada 2 minutos. Pausa: crea el archivo' (Join-Path $home_ 'PAUSA')
