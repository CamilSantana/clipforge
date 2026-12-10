# Diagnóstico de la sincronización de Clipeamos (solo lectura; no muestra tokens).
$py = @'
import sqlite3, os, json
db = os.path.join(os.environ["LOCALAPPDATA"], "ClipForge", "clipforge.db")
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
print("== jobs campañas")
for r in c.execute("select id,kind,status,attempts,substr(coalesce(last_error,''),1,900),substr(coalesce(json(result),''),1,400),created_at,run_after from jobs where kind like 'campaign%' or kind like '%sync%' order by id desc limit 8"):
    print(r)
print("== auditoría")
for r in c.execute("select at,action,substr(json(detail),1,700) from audit_events where action like '%campaign%' or action like '%clipeamos%' or action like '%oauth%' or action like '%connect%' order by id desc limit 15"):
    print(r)
print("== secretos (solo nombres)")
for r in c.execute("select * from secrets limit 0"): pass
cols = [d[1] for d in c.execute("pragma table_info(secrets)")]
print(cols)
for r in c.execute("select " + ",".join(x for x in cols if x in ("owner","name","kind","key","updated_at")) + " from secrets"):
    print(r)
print("== campañas", c.execute("select count(*) from campaigns").fetchone())
'@
$py | & C:\Users\fenri\proyectos\clipforge\engine\.venv\Scripts\python.exe - 2>&1 | ForEach-Object { "$_" }
"== engine.log"
Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log') -Tail 4000 |
  Select-String -Pattern 'clipeamos|mcp|campaign|Traceback|Error|error|oauth' |
  Select-Object -Last 80 | ForEach-Object { $_.Line }
