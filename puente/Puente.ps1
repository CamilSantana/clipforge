<#
Puente: trae a Fenrir lo que Claude sube al repo privado y ejecuta sus tareas.

- Solo conexiones de salida a api.github.com: no abre puertos ni escucha nada.
- Token de GitHub de SOLO LECTURA para un repo, cifrado con DPAPI (solo tu usuario de Windows lo descifra).
- Copia el repo encima del proyecto sin borrar nada (no toca models, .venv, node_modules ni datos).
- Ejecuta cada script nuevo de puente\tareas\*.ps1 una sola vez, en orden, como tu usuario (sin admin).
- Pausa de emergencia: crea el archivo %LOCALAPPDATA%\Puente\PAUSA y no hace nada.
- Registro: %LOCALAPPDATA%\Puente\logs y C:\Users\fenri\proyectos\puente-logs (Claude lo lee).
#>
$ErrorActionPreference = 'Stop'
$Home_ = Join-Path $env:LOCALAPPDATA 'Puente'
$Cfg = Get-Content (Join-Path $Home_ 'config.json') -Raw | ConvertFrom-Json
$StateFile = Join-Path $Home_ 'estado.json'
$LogDir = Join-Path $Home_ 'logs'
$PubLog = $Cfg.logs_publicos
New-Item -ItemType Directory -Force -Path $LogDir, $PubLog | Out-Null

function Log([string]$msg) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg
    Add-Content -Path (Join-Path $LogDir 'puente.log') -Value $line -Encoding UTF8
    Add-Content -Path (Join-Path $PubLog 'puente.log') -Value $line -Encoding UTF8
}

if (Test-Path (Join-Path $Home_ 'PAUSA')) { exit 0 }

$mutex = New-Object System.Threading.Mutex($false, 'Global\PuenteClaude')
if (-not $mutex.WaitOne(0)) { exit 0 }
try {
    $sec = Get-Content (Join-Path $Home_ 'token.dat') | ConvertTo-SecureString
    $token = [System.Net.NetworkCredential]::new('', $sec).Password
    $headers = @{ Authorization = "Bearer $token"; 'User-Agent' = 'puente'; 'X-GitHub-Api-Version' = '2022-11-28' }
    $api = "https://api.github.com/repos/$($Cfg.repo)"

    $state = if (Test-Path $StateFile) { Get-Content $StateFile -Raw | ConvertFrom-Json } else { [pscustomobject]@{ sha = ''; hechas = @() } }
    $commit = Invoke-RestMethod -Uri "$api/commits/$($Cfg.rama)" -Headers $headers -TimeoutSec 30
    $sha = $commit.sha
    if ($sha -eq $state.sha) { exit 0 }
    Log "Nuevo commit $($sha.Substring(0,7)): $($commit.commit.message.Split("`n")[0])"

    $tmp = Join-Path $env:TEMP "puente-$($sha.Substring(0,7))"
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $zip = Join-Path $tmp 'repo.zip'
    Invoke-WebRequest -Uri "$api/zipball/$sha" -Headers $headers -OutFile $zip -TimeoutSec 600 -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath (Join-Path $tmp 'x') -Force
    $src = (Get-ChildItem (Join-Path $tmp 'x') -Directory | Select-Object -First 1).FullName

    # Copia sin borrar nada del destino.
    & robocopy $src $Cfg.proyecto /E /NFL /NDL /NJH /NJS /NP /XD models .venv node_modules data .svelte-kit build __pycache__ | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy falló ($LASTEXITCODE)" }
    Log "Código copiado a $($Cfg.proyecto)"

    $hechas = [System.Collections.Generic.List[string]]::new()
    foreach ($h in @($state.hechas)) { if ($h) { $hechas.Add($h) } }
    $tareas = Get-ChildItem (Join-Path $Cfg.proyecto 'puente\tareas') -Filter '*.ps1' -ErrorAction SilentlyContinue | Sort-Object Name
    foreach ($t in $tareas) {
        if ($hechas.Contains($t.Name)) { continue }
        $out = Join-Path $PubLog ($t.BaseName + '.log')
        Log "Ejecutando tarea $($t.Name)"
        $p = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $t.FullName) `
            -WorkingDirectory $Cfg.proyecto -RedirectStandardOutput $out -RedirectStandardError "$out.err" -NoNewWindow -PassThru
        $null = $p.Handle  # sin esto ExitCode sale vacío
        if (-not $p.WaitForExit(3600 * 1000)) { $p.Kill(); Log "Tarea $($t.Name): tiempo agotado (60 min)" }
        else { Log "Tarea $($t.Name): terminó con código $($p.ExitCode)" }
        $hechas.Add($t.Name)
        [pscustomobject]@{ sha = $state.sha; hechas = $hechas } | ConvertTo-Json | Set-Content $StateFile -Encoding UTF8
    }
    [pscustomobject]@{ sha = $sha; hechas = $hechas } | ConvertTo-Json | Set-Content $StateFile -Encoding UTF8
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
catch {
    Log "ERROR: $($_.Exception.Message)"
}
finally {
    $mutex.ReleaseMutex()
}
