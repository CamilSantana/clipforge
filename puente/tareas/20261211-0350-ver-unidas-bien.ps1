# Despliega: detectar "Se unió" aunque CR pegue el texto, y crear campañas unidas que el radar no lista.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_manual_rules.py tests/test_cr_submitter.py tests/test_youtube.py 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/sync-joined' -TimeoutSec 60) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
Start-Sleep 240
"== trabajos"
(Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/jobs?limit=40') | Where-Object { $_.kind -in 'cr_briefs','sources_scan','source_import','clip_source' } | Select-Object -First 5 | ForEach-Object { "$($_.id) $($_.kind) $($_.status) $(($_.result | ConvertTo-Json -Compress))" }
"== unidas"
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
foreach ($c in ($all | Where-Object { $_.joined })) {
  "## $($c.id) $($c.name) status=$($c.status) redes=$(($c.platforms) -join ',') pendiente=$($c.manual_pending) brief_completo=$($c.rules.full_brief)"
  "   canales=$((($c.rules.source_channels) -join ',')) desde=$($c.rules.source_from) hasta=$($c.rules.source_to)"
  "   tareas: " + (($c.manual_rules) -join ' / ')
  "   textos: " + (($c.rules.required_mentions + $c.rules.required_hashtags) -join ' ')
  "   brief: " + ($c.brief_text -replace '\s+',' ').Substring(0, [Math]::Min(1500, ($c.brief_text -replace '\s+',' ').Length))
}
"== fuentes"
(Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/sources?limit=10') | ForEach-Object { "$($_.id) $($_.kind) $($_.status) camp=$($_.campaign_id) $($_.origin)" }
"edge cr-browser abiertos: " + (Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | Measure-Object).Count
