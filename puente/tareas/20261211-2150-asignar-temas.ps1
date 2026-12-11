# Asigna tema e inglés a los 17 canales de YouTube en ClipForge (no toca nada en YouTube) y rellena temas de campañas.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok"; "Content-Type" = "application/json" }
function Set-Tema($id, $t) {
  try { Invoke-RestMethod -Method Post -Headers $h "http://127.0.0.1:8765/api/accounts/$id/settings" -Body (@{ topic = $t; language = "en" } | ConvertTo-Json -Compress) | Out-Null }
  catch { "ERROR $id $($_.Exception.Message)" }
}
Set-Tema 5 'gaming'
Set-Tema 3 'gaming'
Set-Tema 4 'gaming'
Set-Tema 16 'streamers'
Set-Tema 17 'streamers'
Set-Tema 2 'streamers'
Set-Tema 12 'music'
Set-Tema 9 'music'
Set-Tema 14 'sports'
Set-Tema 8 'sports'
Set-Tema 11 'film'
Set-Tema 6 'film'
Set-Tema 1 'business'
Set-Tema 15 'tech'
Set-Tema 7 'anime'
Set-Tema 13 'general'
Set-Tema 10 'general'
$f = Join-Path $env:TEMP 'cf-topics2.py'
@'
import sqlite3, os
from pathlib import Path
from clipforge.campaigns.topics import campaign_topic
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
n = 0
for cid, name, raw, brief in c.execute("select id, name, raw, brief_text from campaigns where topic is null").fetchall():
    import json
    cat = (json.loads(raw) if raw else {}).get("category")
    c.execute("update campaigns set topic=? where id=?", (campaign_topic(name, cat, brief or ""), cid)); n += 1
c.commit(); print("temas rellenados", n)
for r in c.execute("select id, handle, language, topic from accounts where platform='youtube' order by topic, id"): print(r)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 40
Remove-Item $f
