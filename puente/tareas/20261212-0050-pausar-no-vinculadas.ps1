# Pausa el autopiloto en los 5 canales que NO están vinculados en Content Rewards (1, 6, 7, 8, 9). Reversible.
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok"; "Content-Type" = "application/json" }
foreach ($id in 1,6,7,8,9) {
  try { $r = Invoke-RestMethod -Method Post -Headers $h "http://127.0.0.1:8765/api/accounts/$id/settings" -Body '{"autopilot": false}' -TimeoutSec 30; "cuenta $id pausada" } catch { "cuenta $id ERROR: $($_.Exception.Message)" }
}
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$f = Join-Path $env:TEMP 'cf-ap.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
for r in c.execute("select id, handle, topic, autopilot from accounts where platform='youtube' order by topic, id"): print(r)
for r in c.execute("select id, account_id, status, scheduled_at from publications where status='pending'"): print("pendiente", r)
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1
Remove-Item $f
