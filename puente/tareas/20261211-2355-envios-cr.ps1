# Envío CR verificado en "Tus envíos" + diagnóstico (solo lectura): por qué no entró la publicación 1, cuentas vinculadas y campañas unidas.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& .\.venv\Scripts\python.exe -m pytest -q tests/test_cr_submitter_key.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-diag-cr.py'
@'
import asyncio, re, sqlite3, os
from pathlib import Path
from clipforge.config import Settings
from clipforge.campaigns.cr_submitter import read_campaign
s = Settings()
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
print("== cuentas 9 y 12")
for r in c.execute("select id, platform, handle, topic, external_id from accounts where id in (1,9,12)"): print(r)
print("== campañas unidas")
for r in c.execute("select id, status, topic, joined, substr(name,1,55), rules like '%manual_ack%' from campaigns where joined=1 order by id"): print(r)
print("== publicaciones")
for r in c.execute("select id, account_id, campaign_id, status, url, cr_status, scheduled_at, published_at from publications order by id"): print(r)
print("== trabajos recientes no terminados o fallidos")
for r in c.execute("select id, kind, status, attempts, run_after, substr(coalesce(last_error,''),1,200) from jobs where status in ('queued','running','dead','failed') and run_after > datetime('now','-6 hours') order by id desc limit 25"): print(r)
print("== clips listos por campaña")
for r in c.execute("select sv.campaign_id, count(*) from clips cl join source_videos sv on sv.id = cl.source_id where cl.status='ready' group by sv.campaign_id"): print(r)
for url in ("https://contentrewards.com/c/submissions", "https://contentrewards.com/c/settings/accounts", "https://contentrewards.com/c/connected-accounts"):
    try:
        t = asyncio.run(read_campaign(s.data_dir, url))["text"]
        print("==", url, "Z82d3nTAebk" in t, "Qw1Zt0ZUZZk" in t)
        print(re.sub(r"\s+", " ", t)[:1500])
    except Exception as e:
        print("==", url, "ERROR", type(e).__name__, str(e)[:200])
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 120
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
