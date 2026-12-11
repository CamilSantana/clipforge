# Despliega: Mis campañas pulsa "Ver campaña" para saber los ids; material que es documento se ignora.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_manual_rules.py tests/test_cr_submitter.py tests/test_clips.py 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/sync-joined' -TimeoutSec 60) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
Start-Sleep 300
"== trabajos"
(Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/jobs?limit=40') | Where-Object { $_.kind -in 'cr_briefs','sources_scan','source_import','transcribe' } | Select-Object -First 6 | ForEach-Object { "$($_.id) $($_.kind) $($_.status) $(($_.result | ConvertTo-Json -Compress))" }
$py = @"
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
for r in c.execute("select id, name, status, joined, platforms, cpm, substr(replace(coalesce(brief_text,''), char(10), ' | '),1,2500) from campaigns where joined=1"):
    print(r); print()
print(list(c.execute("select id, kind, status, campaign_id, substr(origin,1,120), substr(coalesce(error,''),1,200) from sources order by id desc limit 6")))
for r in c.execute("select id, substr(coalesce(last_error,''),-600) from jobs where kind='cr_briefs' and status='dead' and id>255"):
    print(r)
"@
& .\.venv\Scripts\python.exe -c $py (Join-Path $env:LOCALAPPDATA 'ClipForge\clipforge.db')
"== tareas manuales"
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
$all | Where-Object { $_.joined } | ForEach-Object { "$($_.id) $($_.name) pendiente=$($_.manual_pending) canales=$((($_.rules.source_channels) -join ',')) | " + (($_.manual_rules) -join ' / ') }
"edge cr-browser abiertos: " + (Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | Measure-Object).Count
