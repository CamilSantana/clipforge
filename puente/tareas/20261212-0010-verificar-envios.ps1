# Despliega comprobación de envíos CR en "Tus envíos" y mira si la lista muestra enlaces de los posts.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& .\.venv\Scripts\python.exe -m pytest -q tests/test_cr_submitter_key.py tests/test_queue.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-subs.py'
@'
import asyncio, re
from clipforge.config import Settings
from clipforge.campaigns.cr_submitter import _launch, _close
async def main():
    pw, ctx = await _launch(Settings().data_dir, headless=True)
    try:
        p = await ctx.new_page()
        await p.goto("https://contentrewards.com/c/submissions", wait_until="domcontentloaded")
        await p.wait_for_timeout(6000)
        h = await p.content()
        print("ids en html:", sorted(set(re.findall(r"(?:shorts/|watch\?v=|youtu\.be/|/reel/)([\w-]{6,})", h)))[:15])
        print("Qw1Zt0ZUZZk" in h, "Z82d3nTAebk" in h, "nPKXG-bkU2g" in h)
    finally:
        await _close(pw, ctx)
asyncio.run(main())
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 6
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
