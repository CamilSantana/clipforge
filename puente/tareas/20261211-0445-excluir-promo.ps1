# Despliega: si el brief completo revela que no es clipping, la campaña queda fuera; lista campañas con YouTube.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_manual_rules.py tests/test_campaigns.py tests/test_campaigns_sync_rules.py 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/sync-joined' -TimeoutSec 60) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
Start-Sleep 200
(Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/jobs?limit=20') | Where-Object { $_.kind -eq 'cr_briefs' } | Select-Object -First 1 | ForEach-Object { "$($_.id) $($_.kind) $($_.status) $(($_.result | ConvertTo-Json -Compress))" }
$f = Join-Path $env:TEMP 'cf-probe-yt.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
for r in c.execute("select id, name, status, joined, platforms, cpm, max_per_clip, budget_total, budget_spent from campaigns where joined=1 or id in (50,57)"):
    print(r)
print("== activas con YouTube")
for r in c.execute("select id, name, cpm, budget_total, budget_spent from campaigns where status='active' and platforms like '%youtube%' order by id"):
    print(r)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 60
Remove-Item $f
