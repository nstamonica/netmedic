import json
from fastapi import BackgroundTasks, FastAPI, Request
from engine import db, runbooks

app = FastAPI()
db.init_db()


def investigate(incident_id, name, site):
    """Run the matching runbook and save what it found."""
    try:
        if name == "SiteUnreachable":
            cause, evidence = runbooks.diagnose_site_unreachable(site)
        elif name == "AppDown":
            cause, evidence = runbooks.diagnose_app_down()
        else:
            return  # no runbook yet (HostUnreachable, ...)
    except Exception as e:
        cause, evidence = f"runbook error: {e}", []
    print(f"DIAGNOSIS #{incident_id}: {cause}")
    for line in evidence:
        print(f"   - {line}")
    db.set_diagnosis(incident_id, json.dumps({"cause": cause, "evidence": evidence}))


@app.post("/alerts")
async def receive_alerts(request: Request, background: BackgroundTasks):
    payload = await request.json()
    for alert in payload["alerts"]:
        name = alert["labels"]["alertname"]
        site = alert["labels"].get("site")
        if alert["status"] == "firing":
            incident_id = db.open_incident(alert)
            if incident_id:
                print(f"NEW incident #{incident_id}: {name} site={site}")
                background.add_task(investigate, incident_id, name, site)
            else:
                print(f"repeat, already open: {name} site={site}")
        else:
            db.resolve_incident(alert)
            print(f"resolved: {name} site={site}")
    return {"ok": True}