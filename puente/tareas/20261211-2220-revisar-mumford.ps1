# Solo lectura: ¿marcó limo la casilla de Mumford? ¿hay subidas y envíos a CR?
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-probe-ap2.py'
@'
from datetime import datetime, UTC
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge import autopilot
from clipforge.campaigns.manual import manual_pending
from clipforge.storage.models import Campaign, Clip, SourceVideo, Account, Publication
from sqlalchemy import select
st = AppState.build(Settings())
cfg = autopilot.load_config(st); print("config", cfg, "dry_run", st.settings.dry_run, "pausado", st.worker.paused)
print("freno", autopilot.check_brake(st, cfg, datetime.now(UTC)))
with st.sessions() as db:
    c = db.get(Campaign, 40)
    print("camp40 joined", c.joined, c.status, "pendiente", manual_pending(c.rules, c.brief_text or "", has_material=True), "lang", c.language, c.rules.get("language"), "ack", c.rules.get("manual_ack"))
    for cl in db.scalars(select(Clip).where(Clip.status == "ready")):
        s = db.get(SourceVideo, cl.source_id)
        print("clip", cl.id, cl.score, (cl.score_detail or {}).get("lang"), s.language, s.campaign_id)
    accs = db.scalars(select(Account).where(Account.status == "active", Account.autopilot.is_(True))).all()
    print("cuentas autopiloto", [(a.id, a.platform, a.language) for a in accs])
    print("pubs", [(p.id, p.account_id, p.status, str(getattr(p,'scheduled_at','')), p.url, p.dry_run, getattr(p,'error',None)) for p in db.scalars(select(Publication))][-15:])
    from clipforge.storage.models import Job
    print("jobs", [(j.id, j.kind, j.status, str(j.run_after), (j.last_error or '')[:120]) for j in db.scalars(select(Job).where(Job.kind.in_(["publish","cr_submit","autopilot"])).order_by(Job.id.desc()).limit(12))])
print("plan", autopilot.plan(st))

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 80
Remove-Item $f
