# Despliega ClipForge v0.6.0 (el código ya lo copió Puente). El modo ensayo no se toca.
$ErrorActionPreference = 'Continue'
$root = 'C:\Users\fenri\proyectos\clipforge'
$data = Join-Path $env:LOCALAPPDATA 'ClipForge'
"== Parar ClipForge"
Stop-ScheduledTask -TaskName ClipForge -ErrorAction SilentlyContinue
Start-Sleep -Seconds 5
"== Copia de la base de datos"
$bk = Join-Path $root "models\deploy\db-backup-$(Get-Date -Format yyyyMMdd-HHmm)"
New-Item -ItemType Directory -Force -Path $bk | Out-Null
Get-ChildItem $data -Filter '*.db*' -ErrorAction SilentlyContinue | Copy-Item -Destination $bk
Get-ChildItem $bk | Select-Object Name, Length | Format-Table | Out-String
"== pip install"
Set-Location (Join-Path $root 'engine')
& .\.venv\Scripts\python.exe -m pip install -q -e '.[dev,ai]' 2>&1 | Select-Object -Last 5
"== Dashboard"
Set-Location (Join-Path $root 'apps\dashboard')
& npm.cmd ci --no-audit --no-fund 2>&1 | Select-Object -Last 3
if ($LASTEXITCODE -ne 0) { & npm.cmd install --no-audit --no-fund 2>&1 | Select-Object -Last 3 }
& npm.cmd run build 2>&1 | Select-Object -Last 3
"== Tests"
Set-Location (Join-Path $root 'engine')
& .\.venv\Scripts\python.exe -m pytest -q 2>&1 | Select-Object -Last 15
"== Arrancar ClipForge"
Start-ScheduledTask -TaskName ClipForge
Start-Sleep -Seconds 20
try { (Invoke-WebRequest -Uri 'http://127.0.0.1:8765/api/health' -UseBasicParsing -TimeoutSec 10).StatusCode } catch { "health ERROR: $($_.Exception.Message)" }
"== engine.log"
Get-Content (Join-Path $data 'logs\engine.log') -Tail 40 -ErrorAction SilentlyContinue
"== Whisper"
$py = @'
import subprocess, tempfile, pathlib
from clipforge.clips.transcribe import WhisperTranscriber
p = pathlib.Path(tempfile.gettempdir()) / "cf_sine.wav"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=5", str(p)], check=True)
t = WhisperTranscriber("large-v3-turbo", pathlib.Path(r"C:\Users\fenri\proyectos\clipforge\models"))
r = t.transcribe(p)
print("whisper", t.device, "ok, segmentos:", len(r.segments))
'@
$py | & .\.venv\Scripts\python.exe - 2>&1 | Select-Object -Last 5
"== Fin"
