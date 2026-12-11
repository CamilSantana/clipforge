# Cierra Edge colgados del perfil de ClipForge (cr-browser), despliega el arreglo y relee material de campañas unidas.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep 3
"edge cr-browser tras cerrar: " + (Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | Measure-Object).Count
& .\.venv\Scripts\python.exe -m pytest -q tests/test_cr_submitter.py tests/test_manual_rules.py 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/sync-joined' -TimeoutSec 60) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
Start-Sleep 150
"== trabajo cr_briefs"
(Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/jobs?limit=40') | Where-Object { $_.kind -in 'cr_briefs','sources_scan','source_import' } | Select-Object -First 6 | ForEach-Object { "$($_.id) $($_.kind) $($_.status) $($_.error) $(($_.result | ConvertTo-Json -Compress))" }
"== unidas y tareas"
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
$all | Where-Object { $_.joined } | ForEach-Object { "$($_.id) $($_.name) status=$($_.status) pendiente=$($_.manual_pending) canales=$((($_.rules.source_channels) -join ',')) | " + (($_.manual_rules) -join ' / ') }
"== fuentes"
(Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/sources?limit=10') | ForEach-Object { "$($_.id) $($_.kind) $($_.status) camp=$($_.campaign_id) $($_.origin)" }
