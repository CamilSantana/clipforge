# Solo lectura: brief y enlaces/botones de la campaña Mumford & Sons (dónde está el material).
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-probe-mumford.py'
@'
import asyncio, os, sqlite3, json
from pathlib import Path
d = Path(os.environ['LOCALAPPDATA']) / 'ClipForge'
c = sqlite3.connect(d / 'clipforge.db')
url, b = c.execute("select url, brief_text from campaigns where id=40").fetchone()
print("== brief guardado", len(b or '')); print(b)
from clipforge.campaigns import cr_submitter as cr

async def main():
    pw, ctx = await cr._launch(d, headless=True)
    try:
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded")
        await page.wait_for_timeout(6000)
        info = await page.evaluate("""() => {
          const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
          return {
            anchors: [...document.querySelectorAll('a[href]')].map(a => [a.innerText.trim().slice(0,50), a.href]).filter(x => !/contentrewards\\.com\\/c\\/(discover|campaigns)$/.test(x[1])).slice(0, 80),
            buttons: [...document.querySelectorAll('button,[role=button]')].filter(vis).map(e => (e.innerText||e.getAttribute('aria-label')||'').trim().slice(0,50)).filter(Boolean).slice(0, 60),
          };
        }""")
        print(json.dumps(info, ensure_ascii=False, indent=0)[:6000])
    finally:
        await cr._close(pw, ctx)
asyncio.run(main())

'@ | Set-Content -Encoding UTF8 $f
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 200
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
