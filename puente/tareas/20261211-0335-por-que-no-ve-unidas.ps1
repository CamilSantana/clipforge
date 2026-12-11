# Solo lectura: por qué ClipForge no marca como unidas Samsung y GTA.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-probe-cr2.py'
@'
import asyncio, os, sqlite3
from pathlib import Path
d = Path(os.environ['LOCALAPPDATA']) / 'ClipForge'
c = sqlite3.connect(d / 'clipforge.db')
for r in c.execute("select id, name, status, joined, external_id, url, length(brief_text) from campaigns where source='contentrewards' and (name like '%Samsung%' or name like '%GTA%' or name like '%Split%')"):
    print(r)
from clipforge.campaigns import cr_submitter as cr
rows = list(c.execute("select url, external_id from campaigns where source='contentrewards' and (name like '%Samsung%' or name like '%GTA%')"))
for url, ext in rows:
    u = url or f"https://contentrewards.com/c/campaigns/{ext}"
    try:
        p = asyncio.run(cr.read_campaign(d, u))
        print('LEIDA', u, 'joined=', p.get('joined'), 'texto=', len(p.get('text','')), 'links=', len(p.get('links',[])))
        print(p.get('text','')[:600].replace('\n',' | '))
    except Exception as e:
        print('ERROR', u, type(e).__name__, str(e)[:300])

'@ | Set-Content -Encoding UTF8 $f
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 80
Remove-Item $f
"edge cr-browser abiertos: " + (Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | Measure-Object).Count
Start-ScheduledTask -TaskName ClipForge
