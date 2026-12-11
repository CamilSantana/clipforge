# Modo música: puntaje base 60 (el autopiloto exige 55); sube los clips de música ya hechos.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-score.py'
@'
import os, sqlite3, json
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
n = c.execute("update clips set score = score + 10 where status='ready' and json_extract(score_detail,'$.modo') is not null").rowcount
c.commit(); print("clips de musica subidos de puntaje", n)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1
Remove-Item $f
