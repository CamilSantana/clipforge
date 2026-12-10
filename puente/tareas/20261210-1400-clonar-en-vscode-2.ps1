# Clona CamilSantana/clipforge en C:\Users\fenri\proyectos\clipforge-git y lo abre en VS Code.
# Usa el token de Puente solo para esta descarga (no queda guardado en el repo clonado).
$dest = 'C:\Users\fenri\proyectos\clipforge-git'
$gitExe = $null
$g = Get-Command git -ErrorAction SilentlyContinue
if ($g) { $gitExe = $g.Source }
else { foreach ($c in @('C:\Program Files\Git\cmd\git.exe', (Join-Path $env:LOCALAPPDATA 'Programs\Git\cmd\git.exe'))) { if (Test-Path $c) { $gitExe = $c; break } } }
if (-not $gitExe) { "git NO esta instalado"; exit 2 }
Set-Alias git $gitExe
"git: $((& git --version))"
if (Test-Path (Join-Path $dest '.git')) {
    "Ya existe $dest; actualizo"
} else {
    $sec = Get-Content (Join-Path $env:LOCALAPPDATA 'Puente\token.dat') | ConvertTo-SecureString
    $tok = [System.Net.NetworkCredential]::new('', $sec).Password
    $b64 = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("x-access-token:$tok"))
    & git -c "http.extraHeader=Authorization: Basic $b64" clone https://github.com/CamilSantana/clipforge.git $dest 2>&1 | ForEach-Object { "$_" }
    $tok = $null; $b64 = $null
}
& git -C $dest log --oneline -3 2>&1 | ForEach-Object { "$_" }
$codePath = $null
$cmd = Get-Command code -ErrorAction SilentlyContinue
if ($cmd) { $codePath = $cmd.Source }
else {
    foreach ($c in @((Join-Path $env:LOCALAPPDATA 'Programs\Microsoft VS Code\Code.exe'), 'C:\Program Files\Microsoft VS Code\Code.exe')) {
        if (Test-Path $c) { $codePath = $c; break }
    }
}
if ($codePath) { Start-Process -FilePath $codePath -ArgumentList "`"$dest`""; "VS Code abierto con $codePath" } else { "No encontre VS Code" }
