# Puente sin ventanas: Windows Terminal hacia parpadear la consola cada 2 minutos.
$home_ = Join-Path $env:LOCALAPPDATA 'Puente'
$action = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument "--headless powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$home_\Puente.ps1`""
Set-ScheduledTask -TaskName 'Puente' -Action $action | Out-Null
(Get-ScheduledTask -TaskName 'Puente').Actions | Format-List Execute, Arguments | Out-String
