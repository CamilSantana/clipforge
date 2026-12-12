# Despliega limpieza automática del disco + freno de descargas, y hace una primera limpieza.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_cleanup.py tests/test_platform_sources.py tests/test_manual_rules.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-clean.py'
@'
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.cleanup import run_cleanup
st = AppState.build(Settings())
print("limpieza", run_cleanup(st).to_dict())
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 3
Remove-Item $f
# Restos de instalaciones (pip) y pruebas en TEMP, de más de 1 día.
Get-ChildItem $env:TEMP -Directory -Force | Where-Object { ($_.Name -like 'pip-unpack-*' -or $_.Name -like 'pip-install-*' -or $_.Name -eq 'pytest-of-fenri') -and $_.LastWriteTime -lt (Get-Date).AddDays(-1) } | ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue; "borrado TEMP\$($_.Name)" }
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 20
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
$d = Join-Path $env:LOCALAPPDATA 'ClipForge\media'
foreach ($s in 'sources','clips') { "{0}: {1:N2} GB" -f $s, ((Get-ChildItem (Join-Path $d $s) -Recurse -File -Force | Measure-Object Length -Sum).Sum/1GB) }
"C: libre {0:N1} GB" -f ((Get-PSDrive C).Free/1GB)
