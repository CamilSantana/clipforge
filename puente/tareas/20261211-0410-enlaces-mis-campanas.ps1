# Solo lectura: cómo enlaza "Ver campaña" en Mis campañas de CR (solo navega, no envía ni acepta nada).
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-probe-cr4.py'
@'
import asyncio, os, json
from pathlib import Path
from clipforge.campaigns import cr_submitter as cr
d = Path(os.environ['LOCALAPPDATA']) / 'ClipForge'

async def main():
    pw, ctx = await cr._launch(d, headless=True)
    try:
        page = await ctx.new_page()
        await page.goto("https://contentrewards.com/c/campaigns", wait_until="domcontentloaded")
        await page.wait_for_timeout(6000)
        info = await page.evaluate("""() => {
          const out = [];
          for (const el of document.querySelectorAll('main a, main button, main [role=link], main [data-href]')) {
            const t = (el.innerText || '').trim().slice(0, 40);
            if (!/ver campa|view campaign/i.test(t)) continue;
            out.push({tag: el.tagName, href: el.getAttribute('href'), dh: el.getAttribute('data-href'),
                      parentHref: (el.closest('a') || {}).href || null, outer: el.outerHTML.slice(0, 300)});
          }
          return out;
        }""")
        print(json.dumps(info, ensure_ascii=False, indent=1)[:3000])
        btns = page.get_by_text("Ver campaña", exact=True)
        n = await btns.count()
        print("botones", n)
        for i in range(n):
            await btns.nth(i).click(timeout=8000)
            await page.wait_for_timeout(3000)
            print("click", i, page.url)
            await page.go_back(); await page.wait_for_timeout(4000)
            btns = page.get_by_text("Ver campaña", exact=True)
    finally:
        await cr._close(pw, ctx)
asyncio.run(main())

'@ | Set-Content -Encoding UTF8 $f
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 120
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
"edge cr-browser abiertos: " + (Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | Measure-Object).Count
