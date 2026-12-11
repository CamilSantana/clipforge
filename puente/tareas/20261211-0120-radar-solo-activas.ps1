# Radar del panel: solo campañas activas (las UGC excluidas no salen).
Set-Location C:\Users\fenri\proyectos\clipforge\apps\dashboard
& npm.cmd run build 2>&1 | Select-Object -Last 1
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 20
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
"== top activas"
$all | Where-Object { $_.status -eq 'active' } | Select-Object -First 6 | ForEach-Object { "$($_.id) $($_.name) $($_.rank.expected_per_clip)" }
"== Split-Screen: " + (($all | Where-Object { $_.name -like 'Split-Screen*' } | ForEach-Object { $_.status }) -join ',')
