# Solo lectura: qué hay en la carpeta pública de Drive y en el Google Doc de la campaña Mumford.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-probe-drive.py'
@'
import httpx, re
fid = "1qWboM9KSVho4ikafxf79VZWYsE5YsjIw"
r = httpx.get("https://drive.google.com/embeddedfolderview", params={"id": fid}, headers={"User-Agent": "ClipForge/0.8"}, follow_redirects=True, timeout=20)
print("carpeta", r.status_code, len(r.text))
for m in re.finditer(r'href="(https://drive\.google\.com/[^"]+)"[^>]*>.*?flip-entry-title">([^<]+)<', r.text, re.S):
    print("  ", m.group(2).strip(), "|", m.group(1)[:90])
print(r.text[:600] if r.status_code != 200 or 'flip-entry' not in r.text else "")
d = httpx.get("https://docs.google.com/document/d/16YcZ5EqoV8yhbcScnm72K9R_gZAdO-sDfcPkwgP9dhw/export", params={"format": "txt"}, follow_redirects=True, timeout=20)
print("doc", d.status_code, d.headers.get("content-type"), len(d.text))
print(d.text[:4000])

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 150
Remove-Item $f
