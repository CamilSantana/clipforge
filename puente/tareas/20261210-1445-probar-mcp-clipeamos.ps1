# Muestra qué devuelve el MCP de Clipeamos (herramientas y mis_campanas). No imprime tokens.
$py = @'
import asyncio, json
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.campaigns.mcp_client import McpConnector
async def main():
    st = AppState.build(Settings())
    m = McpConnector(st, st.settings.clipeamos_mcp_url)
    tools = await m.list_tools()
    for t in tools:
        if t["name"] in ("mis_campanas", "brief_campana", "mis_ganancias", "mis_clips", "reto", "clasificacion"):
            print("TOOL", t["name"], "|", (t.get("description") or "")[:500].replace("\n", " "))
            print("  schema", json.dumps(t.get("inputSchema"), ensure_ascii=False)[:600])
    for args in ({}, {"estado": "abiertas"}, {"solo_unidas": False}):
        try:
            r = await m.call("mis_campanas", args)
            s = r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
            print("CALL mis_campanas", args, type(r).__name__, len(s))
            print(s[:3500])
        except Exception as e:
            print("CALL mis_campanas", args, "ERROR", e)
asyncio.run(main())
'@
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$py | & .\.venv\Scripts\python.exe - 2>&1 | ForEach-Object { "$_" }
