# Solo lectura: espacio en disco y tamaño de carpetas de ClipForge.
$ErrorActionPreference = "SilentlyContinue"
"== discos"
Get-PSDrive -PSProvider FileSystem | ForEach-Object { "{0}: libre {1:N1} GB de {2:N1} GB" -f $_.Name, ($_.Free/1GB), (($_.Used+$_.Free)/1GB) }
function Size($p) { if (Test-Path $p) { "{0,9:N2} GB  {1}" -f ((Get-ChildItem $p -Recurse -Force -File | Measure-Object Length -Sum).Sum/1GB), $p } else { "      ---  $p" } }
$d = Join-Path $env:LOCALAPPDATA 'ClipForge'
"== ClipForge"
Size $d
Get-ChildItem $d -Directory -Force | ForEach-Object { Size $_.FullName }
Get-ChildItem (Join-Path $d 'media') -Directory -Force | ForEach-Object { Size $_.FullName }
"== otros"
Size 'C:\Users\fenri\proyectos\clipforge\models'
Size 'C:\Users\fenri\proyectos\clipforge\engine\.venv'
Size "$env:USERPROFILE\.ollama"
Size "$env:LOCALAPPDATA\ms-playwright"
Size $env:TEMP
Size "$env:LOCALAPPDATA\pip\Cache"
Size "$env:LOCALAPPDATA\npm-cache"
Size "$env:USERPROFILE\.cache"
Size "$env:LOCALAPPDATA\Packages\AnthropicPBC.Claude_pzs8sxrjxfjjc\LocalCache"
"== TEMP: lo más grande"
Get-ChildItem $env:TEMP -Force | ForEach-Object { $s = if ($_.PSIsContainer) { (Get-ChildItem $_.FullName -Recurse -Force -File | Measure-Object Length -Sum).Sum } else { $_.Length }; [pscustomobject]@{ GB = [math]::Round($s/1GB,2); N = $_.Name; T = $_.LastWriteTime } } | Sort-Object GB -Descending | Select-Object -First 12 | Format-Table -AutoSize | Out-String -Width 200
"== media: archivos más grandes"
Get-ChildItem (Join-Path $d 'media') -Recurse -File -Force | Sort-Object Length -Descending | Select-Object -First 10 | ForEach-Object { "{0,7:N0} MB  {1}  {2}" -f ($_.Length/1MB), $_.LastWriteTime, $_.FullName.Replace($d,'') }
"== conteo"
(Get-ChildItem (Join-Path $d 'media\sources') -File -Recurse -Force).Count
(Get-ChildItem (Join-Path $d 'media\clips') -File -Recurse -Force).Count
