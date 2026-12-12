# limo vinculó todos los canales en CR (menos Fenrir): reenciende autopiloto en 6,7,8,9 y quita la cuenta 1 (Fenrir, @fenrirx-w3v) de ClipForge.
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok"; "Content-Type" = "application/json" }
foreach ($id in 6,7,8,9) {
  try { Invoke-RestMethod -Method Post -Headers $h "http://127.0.0.1:8765/api/accounts/$id/settings" -Body '{"autopilot": true}' -TimeoutSec 30 | Out-Null; "cuenta $id encendida" } catch { "cuenta $id ERROR: $($_.Exception.Message)" }
}
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$f = Join-Path $env:TEMP 'cf-quitar1.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
row = c.execute("select id, handle from accounts where id=1").fetchone()
assert row and row[1] == "@fenrirx-w3v", row
c.execute("update accounts set status='removed', autopilot=0, topic=NULL where id=1")
n = c.execute("delete from secrets where owner='account:1'").rowcount
p = c.execute("update publications set status='failed' where account_id=1 and status='pending'").rowcount
c.commit()
print("cuenta 1 quitada; claves borradas:", n, "pendientes canceladas:", p)
for r in c.execute("select id, handle, topic, autopilot, status from accounts where platform='youtube' order by topic, id"): print(r)
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1
Remove-Item $f
