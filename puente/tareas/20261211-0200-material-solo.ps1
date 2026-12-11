# Material de campaña sin limo: lee brief completo + recursos con su sesión de CR (solo lectura) y baja Drive/Dropbox.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
& .\.venv\Scripts\python.exe -m pytest -q tests/test_manual_rules.py tests/test_campaigns.py tests/test_cr_submitter.py 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
"== sesión CR"
try { (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/cr/status' -TimeoutSec 60) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
"== campañas unidas"
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/sync-joined' -TimeoutSec 120) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
"== prueba de lectura (BOXABL, solo lectura)"
$probe = @'
import asyncio, json
from pathlib import Path
from clipforge.config import Settings
from clipforge.campaigns.cr_submitter import read_campaign
s = Settings()
r = asyncio.run(read_campaign(s.data_dir, "https://contentrewards.com/c/campaigns/6e8cb2c6-7724-44a4-83da-66697acb20af"))
print("texto:", len(r["text"]), "caracteres; enlaces externos:", len(r["links"]))
print("\n".join(l[:90] for l in r["links"][:15]))
print(r["text"][:600].replace("\n", " | "))
'@
$probe | & .\.venv\Scripts\python.exe - 2>&1 | Select-Object -Last 20
"== AUDITORÍA DEL FLUJO"
foreach ($ep in 'health','overview','autopilot','storage/r2','providers') {
  "-- $ep"
  try { (Invoke-RestMethod -Headers $h "http://127.0.0.1:8765/api/$ep" -TimeoutSec 60) | ConvertTo-Json -Depth 3 -Compress | ForEach-Object { $_.Substring(0, [Math]::Min(1500, $_.Length)) } } catch { "ERROR: $($_.Exception.Message)" }
}
"-- cuentas"
try { (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/accounts' -TimeoutSec 60) | ForEach-Object { "$($_.id) $($_.platform) $($_.handle) status=$($_.status) auto=$($_.autopilot) lang=$($_.language) token=$($_.token_status) $($_.token_expires_at)" } } catch { "ERROR: $($_.Exception.Message)" }
"-- trabajos muertos o fallidos recientes"
try { (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/jobs?limit=200' -TimeoutSec 60) | Where-Object { $_.status -in 'dead','failed' } | Select-Object -First 15 | ForEach-Object { "$($_.id) $($_.kind) $($_.status) $($_.error)".Substring(0, [Math]::Min(200, "$($_.id) $($_.kind) $($_.status) $($_.error)".Length)) } } catch { "ERROR: $($_.Exception.Message)" }
"-- ollama"
try { (Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 10).models | ForEach-Object { $_.name } } catch { "ollama ERROR: $($_.Exception.Message)" }
"-- nvidia"
try { & nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader } catch { "sin nvidia-smi" }
"-- disco"
Get-PSDrive C | ForEach-Object { "libre: {0:N1} GB" -f ($_.Free/1GB) }
"-- últimos errores del motor"
Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log') -Tail 400 -ErrorAction SilentlyContinue | Select-String -Pattern 'ERROR|Traceback|Exception' | Select-Object -Last 12 | ForEach-Object { $_.Line.Substring(0, [Math]::Min(220, $_.Line.Length)) }
