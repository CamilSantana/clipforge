# Lee campañas unidas ya (cr_briefs + sources_scan) y muestra qué hizo ClipForge con la campaña nueva.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/sync-joined' -TimeoutSec 60) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
Start-Sleep 300
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
$all | Where-Object { $_.joined } | ForEach-Object { "$($_.id) $($_.name) status=$($_.status) pendiente=$($_.manual_pending) | " + (($_.manual_rules) -join ' / ') }
$f = Join-Path $env:TEMP 'cf-probe-nueva.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
for r in c.execute("select id, name, status, joined, platforms, rules from campaigns where joined=1"):
    print(r); print()
print("== fuentes")
for r in c.execute("select id, kind, status, campaign_id, substr(origin,1,150), substr(coalesce(error,''),1,200), title from sources order by id desc limit 8"):
    print(r)
print("== clips")
for r in c.execute("select count(*), status from clips group by status"):
    print(r)
print("== trabajos recientes")
for r in c.execute("select id, kind, status, substr(coalesce(last_error,''),-300), substr(coalesce(result,''),1,200) from jobs order by id desc limit 14"):
    print(r)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 80
Remove-Item $f
