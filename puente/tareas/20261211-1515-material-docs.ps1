# Despliega: lee el Google Doc de la campaña, entra en subcarpetas de Drive, nuevas tareas manuales (analíticas, Tier 1).
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_manual_rules.py tests/test_campaigns.py tests/test_campaigns_sync_rules.py 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/sync-joined' -TimeoutSec 60) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
Start-Sleep 420
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
$all | Where-Object { $_.joined } | ForEach-Object { "$($_.id) $($_.name) status=$($_.status) pendiente=$($_.manual_pending) | " + (($_.manual_rules) -join ' / ') }
$f = Join-Path $env:TEMP 'cf-probe-m2.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
r = c.execute("select rules, length(brief_text) from campaigns where id=40").fetchone(); print(r)
print("== fuentes")
for r in c.execute("select id, kind, status, campaign_id, substr(origin,1,100), substr(coalesce(error,''),1,200), title, duration from sources order by id desc limit 8"):
    print(r)
print("== trabajos")
for r in c.execute("select id, kind, status, substr(coalesce(last_error,''),-300), substr(coalesce(result,''),1,200) from jobs order by id desc limit 14"):
    print(r)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 60
Remove-Item $f
