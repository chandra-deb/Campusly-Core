import requests, json, sys
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

BASE = "http://localhost:8000"
PRES = {"email": "20240104@nuist.edu.cn", "password": "Student123"}
PASSWORD = "Student123"
PARTICIPANTS = [f"202401{i:02d}@nuist.edu.cn" for i in range(16, 26)]  # same 10 as activity 41
VOLUNTEER = "20240102@nuist.edu.cn"
IDLE = "20240103@nuist.edu.cn"

now = datetime.now(timezone.utc).replace(microsecond=0)
beijing = timezone(timedelta(hours=8))
bj_date = now.astimezone(beijing).date()
reg_open   = now - timedelta(seconds=10)
reg_close  = now + timedelta(seconds=60)    # 1 minute
sess_start = now + timedelta(minutes=2)    # 2 minutes after reg opens; waitlist expiry job fires 1h before this
# Will there be any problem for the waitlist expiry in such situation?
sess_end   = datetime(bj_date.year, bj_date.month, bj_date.day, 15, 50, 0, tzinfo=timezone.utc)  # 23:50 Beijing
assert sess_start < sess_end, f"end {sess_end} already passed (now={now})"

iso = lambda dt: dt.isoformat().replace("+00:00", "Z")
bj = lambda dt: dt.astimezone(beijing).strftime("%H:%M")
print("now", bj(now), "Beijing | reg", bj(reg_open), "->", bj(reg_close), "| session", bj(sess_start), "->", bj(sess_end))

def req(m, p, token=None, **kw):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    return requests.request(m, BASE + p, headers=h, timeout=30, **kw)

def ok(r, label):
    if r.status_code not in (200, 201):
        print(f"FAIL {label}: {r.status_code} {r.text[:400]}"); return None
    return r.json()

ptok = ok(req("POST", "/api/auth/login", json=PRES), "president login")["access_token"]

CAPACITY   = 5   # first 5 students get REGISTERED
WAITLIST   = 5   # next 5 students get WAITLIST

act = ok(req("POST", "/api/activities", token=ptok, json={
    "org_id": 3,
    "title": "Testing for notification",
    "description": "5 seats + 5 waitlist slots; 10 students race; 1-min registration; ends 23:50 Beijing",
    "category": "Technology", "type": "WORKSHOP",
    "max_participants": CAPACITY,
    "has_waitlist": True, "waitlist_max": WAITLIST,
    "requires_approval": False,
    "registration_open": iso(reg_open), "registration_close": iso(reg_close),
    "start_date": iso(sess_start), "end_date": iso(sess_end),
}), "create activity")
aid = act["id"]; print("activity:", aid, "created_by", act["created_by"])

sess = ok(req("POST", f"/api/activities/{aid}/sessions", token=ptok, json={
    "session_date": str(bj_date), "start_time": iso(sess_start), "end_time": iso(sess_end), "location": "Main Hall",
}), "add session")
sid = sess["id"]; print("session:", sid)
print("publish:", ok(req("PATCH", f"/api/activities/{aid}/publish", token=ptok), "publish").get("status"))

# login + register the 10 existing participants (no new accounts -> no delete path)
def do(email):
    tok = ok(req("POST", "/api/auth/login", json={"email": email, "password": PASSWORD}), f"login {email}")
    if not tok: return {"email": email, "name": "?", "code": "login-fail", "status": None, "ticket": None}
    token = tok["access_token"]

    # /auth/me carries the display name; login only returns tokens
    name = None
    me = req("GET", "/api/auth/me", token=token)
    if me.status_code == 200:
        try: name = me.json().get("name")
        except ValueError: name = None

    res = req("POST", f"/api/activities/{aid}/register", token=token)
    try: j = res.json()
    except: j = {"raw": res.text}
    return {
        "email": email,
        "name": name or "?",
        "code": res.status_code,
        "status": j.get("status") if isinstance(j, dict) else None,
        "ticket": j.get("ticket_number") if isinstance(j, dict) else None,
    }

with ThreadPoolExecutor(max_workers=10) as ex:
    results = list(ex.map(do, PARTICIPANTS))

# print in ticket order so "first 5" is visible
for r in sorted(results, key=lambda r: r["ticket"] or 10**9):
    print(f"  {str(r['status']):<10} {r['name']:<22} {r['email']:<26} ticket={r['ticket']}")

n_ok = sum(1 for r in results if r["code"] in (200, 201) and r["status"] == "REGISTERED")
n_wl = sum(1 for r in results if r["code"] in (200, 201) and r["status"] == "WAITLIST")
n_full = sum(1 for r in results if r["code"] not in (200, 201))
print(f"registered {n_ok}/{CAPACITY} | waitlisted {n_wl}/{WAITLIST} | rejected {n_full}")
assert n_ok == CAPACITY, f"expected {CAPACITY} registered, got {n_ok}"
assert n_wl == WAITLIST, f"expected {WAITLIST} waitlisted, got {n_wl}"

# volunteer: resolve DB id then assign
vs = ok(req("GET", "/api/students/search", token=ptok, params={"q": "20240102"}), "search volunteer")
vdb = vs["results"][0]["student_id"]
vres = ok(req("POST", f"/api/sessions/{sid}/volunteers", token=ptok, json={"student_ids": [vdb]}), "assign volunteer")
print("volunteer:", json.dumps(vres)[:250], "(db id", vdb, ")")
print("idle:", IDLE, "(unchanged)")

# Authoritative check straight from the DB: names as the president sees them
regs = ok(req("GET", f"/api/activities/{aid}/registrations", token=ptok), "list registrations")
if regs:
    print(f"\n-- REGISTERED ({regs['registered_count']}) --")
    for r in regs["registrations"]:
        print(f"  {r['student_name']:<22} {r['student_university_id']:<16} {r['student_department']}")
    print(f"-- WAITLIST ({regs['waitlist_count']}) --")
    for w in regs["waitlist_entries"]:
        print(f"  #{w['position']} {w['student_name']:<19} {w['student_university_id']:<16} {w['student_department']}")

json.dump({
    "activity_id": aid, "session_id": sid,
    "registered": n_ok, "waitlisted": n_wl,
    "students": sorted(results, key=lambda r: r["ticket"] or 10**9),
}, open("/tmp/opencode/demo_summary8.json", "w"), indent=1)
print("DONE activity", aid, "session", sid)
