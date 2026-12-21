from __future__ import annotations
import math, sqlite3
import html
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from security import configured_users, require_login

ROOT=Path(__file__).resolve().parent
DB=ROOT/"data"/"decmobile.sqlite3"
TEAM=[("E01","Field Employee 01"),("E02","Field Employee 02"),("E03","Field Employee 03"),("E04","Field Employee 04"),("E05","Field Employee 05")]
COLORS={"E01":(20,109,104),"E02":(226,101,74),"E03":(61,112,196),"E04":(204,146,35),"E05":(139,82,178)}
STALE=timedelta(seconds=30); DWELL_GAP=timedelta(minutes=10); DWELL_M=140
st.set_page_config(page_title="DecMobile Field Tracker",page_icon="🧭",layout="wide")
st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@500;600;700;800&display=swap');
:root{--ink:#172526;--muted:#687879;--teal:#146d68;--canvas:#f4f7f4}
html,body,[class*="css"]{font-family:'DM Sans',sans-serif}.stApp{background:var(--canvas)}
[data-testid="stSidebar"]{background:#edf4ef;border-right:1px solid #dce7df}
h1,h2,h3{font-family:'Manrope',sans-serif;color:var(--ink);letter-spacing:-.035em}
h1{font-size:2.35rem!important}.eyebrow{color:var(--teal);font-weight:700;font-size:.74rem;letter-spacing:.13em;text-transform:uppercase}
.subtle{color:var(--muted)}.hero{background:linear-gradient(120deg,#e5f2eb,#f8f6ed);border:1px solid #d8e8dd;border-radius:22px;padding:1.2rem 1.5rem;margin-bottom:1rem}
div[data-testid="stMetric"]{background:white;border:1px solid #e5ebe7;padding:1rem;border-radius:16px}
.legend{display:flex;flex-wrap:wrap;gap:1rem;margin:.5rem 0 1rem}.legend-item{display:flex;align-items:center;gap:.45rem}
.legend-dot{width:12px;height:12px;border-radius:50%;display:inline-block}.stButton>button{border-radius:12px;font-weight:700}
</style>""",unsafe_allow_html=True)

def conn():
    DB.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(DB,timeout=10); db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db
def now(): return datetime.now(timezone.utc)
def iso(t): return t.astimezone(timezone.utc).isoformat()
def dt(s):
    if not s:return None
    try:
        x=datetime.fromisoformat(s.replace("Z","+00:00"))
        return (x if x.tzinfo else x.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (ValueError,TypeError):return None
def init_db():
    with conn() as d:
        d.execute("PRAGMA journal_mode=WAL")
        d.execute("CREATE TABLE IF NOT EXISTS employees(employee_id TEXT PRIMARY KEY,name TEXT NOT NULL)")
        d.execute("""CREATE TABLE IF NOT EXISTS presence(employee_id TEXT PRIMARY KEY,client_id TEXT,
          online_reported INTEGER NOT NULL DEFAULT 0,sharing INTEGER NOT NULL DEFAULT 0,last_seen TEXT)""")
        d.execute("""CREATE TABLE IF NOT EXISTS tracking_events(employee_id TEXT NOT NULL,client_id TEXT NOT NULL,
          client_seq INTEGER NOT NULL,event_type TEXT NOT NULL,session_id TEXT,latitude REAL,longitude REAL,
          accuracy_m REAL,state TEXT,recorded_at TEXT NOT NULL,received_at TEXT NOT NULL,
          UNIQUE(employee_id,client_id,client_seq))""")
        d.execute("""CREATE TABLE IF NOT EXISTS tracking_sessions(session_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL,
          client_id TEXT NOT NULL,started_at TEXT NOT NULL,stopped_at TEXT,start_latitude REAL,start_longitude REAL,
          stop_latitude REAL,stop_longitude REAL)""")
        d.execute("""CREATE TABLE IF NOT EXISTS connectivity_log(log_id INTEGER PRIMARY KEY,event_key TEXT UNIQUE,
          employee_id TEXT NOT NULL,session_id TEXT,state TEXT NOT NULL,recorded_at TEXT NOT NULL,
          returned_at TEXT,source TEXT NOT NULL)""")
        d.execute("""CREATE TABLE IF NOT EXISTS access_audit(audit_id INTEGER PRIMARY KEY,username TEXT NOT NULL,
          action TEXT NOT NULL,recorded_at TEXT NOT NULL)""")
        d.execute("""CREATE TABLE IF NOT EXISTS customers(
          customer_id TEXT PRIMARY KEY,customer_name TEXT NOT NULL,
          latitude REAL NOT NULL CHECK(latitude BETWEEN -90 AND 90),
          longitude REAL NOT NULL CHECK(longitude BETWEEN -180 AND 180),
          radius_m REAL NOT NULL DEFAULT 100 CHECK(radius_m BETWEEN 25 AND 5000),
          is_active INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)""")
        d.execute("""CREATE TABLE IF NOT EXISTS customer_visits(
          visit_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL REFERENCES employees(employee_id),
          customer_id TEXT NOT NULL REFERENCES customers(customer_id),session_id TEXT,
          source_event_key TEXT NOT NULL,reached_at TEXT NOT NULL,
          latitude REAL NOT NULL,longitude REAL NOT NULL,accuracy_m REAL NOT NULL,distance_m REAL NOT NULL,
          received_at TEXT NOT NULL,departed_at TEXT)""")
        d.execute("""CREATE TABLE IF NOT EXISTS trip_sheets(
          sheet_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL REFERENCES employees(employee_id),
          service_date TEXT NOT NULL,created_at TEXT NOT NULL,created_by TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'assigned',UNIQUE(employee_id,service_date))""")
        d.execute("""CREATE TABLE IF NOT EXISTS trip_sheet_stops(
          stop_id TEXT PRIMARY KEY,sheet_id TEXT NOT NULL REFERENCES trip_sheets(sheet_id) ON DELETE CASCADE,
          stop_order INTEGER NOT NULL,customer_id TEXT NOT NULL REFERENCES customers(customer_id),
          status TEXT NOT NULL DEFAULT 'planned',reached_at TEXT,done_at TEXT,visit_id TEXT,
          UNIQUE(sheet_id,stop_order))""")
        d.execute("CREATE INDEX IF NOT EXISTS idx_trip_sheets_employee_date ON trip_sheets(employee_id,service_date DESC)")
        d.execute("""CREATE TABLE IF NOT EXISTS factory_departures(
          journey_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL REFERENCES employees(employee_id),
          session_id TEXT,source_event_key TEXT NOT NULL,started_at TEXT NOT NULL,
          latitude REAL NOT NULL,longitude REAL NOT NULL,accuracy_m REAL NOT NULL,
          reached_visit_id TEXT)""")
        departure_columns={row["name"] for row in d.execute("PRAGMA table_info(factory_departures)")}
        for column,definition in {"origin_label":"TEXT NOT NULL DEFAULT 'Factory'","origin_visit_id":"TEXT"}.items():
            if column not in departure_columns:
                d.execute(f"ALTER TABLE factory_departures ADD COLUMN {column} {definition}")
        visit_columns={row["name"] for row in d.execute("PRAGMA table_info(customer_visits)")}
        for column,definition in {
          "arrival_source":"TEXT NOT NULL DEFAULT 'geofence'",
          "confirmation_status":"TEXT NOT NULL DEFAULT 'pending'",
          "confirmed_at":"TEXT",
          "confirmed_by":"TEXT",
          "travel_start_id":"TEXT"}.items():
            if column not in visit_columns:
                d.execute(f"ALTER TABLE customer_visits ADD COLUMN {column} {definition}")
        d.execute("CREATE INDEX IF NOT EXISTS idx_customer_visits_reached ON customer_visits(reached_at DESC)")
        d.execute("CREATE INDEX IF NOT EXISTS idx_customer_visits_active ON customer_visits(employee_id,customer_id,departed_at)")
        d.executemany("INSERT OR IGNORE INTO employees VALUES (?,?)",TEAM)
        d.executemany("INSERT OR IGNORE INTO presence(employee_id) VALUES (?)",[(e,) for e,_ in TEAM])

def open_offline(d,eid,sid,started,key,source):
    row=d.execute("SELECT * FROM connectivity_log WHERE employee_id=? ORDER BY log_id DESC LIMIT 1",(eid,)).fetchone()
    if row and row["state"]=="offline" and not row["returned_at"]:
        old,new=dt(row["recorded_at"]),dt(started)
        if old and new and new<old:
            d.execute("UPDATE connectivity_log SET recorded_at=?,source='device + stale check-in' WHERE log_id=?",(iso(new),row["log_id"]))
        return
    d.execute("""INSERT OR IGNORE INTO connectivity_log(event_key,employee_id,session_id,state,recorded_at,source)
      VALUES(?,?,?,'offline',?,?)""",(key,eid,sid,started,source))
def close_offline(d,eid,returned,source):
    row=d.execute("""SELECT * FROM connectivity_log WHERE employee_id=? AND state='offline' AND returned_at IS NULL
      ORDER BY log_id DESC LIMIT 1""",(eid,)).fetchone()
    if row:
        start,end=dt(row["recorded_at"]),dt(returned)
        if start and end and end<start: returned=row["recorded_at"]
        d.execute("UPDATE connectivity_log SET returned_at=?,source=source || ? WHERE log_id=?",
                  (returned,"; "+source,row["log_id"]))

def reconcile():
    t=now()
    with conn() as d:
        rows=d.execute("SELECT employee_id,client_id,sharing,last_seen FROM presence WHERE last_seen IS NOT NULL").fetchall()
        for r in rows:
            seen=dt(r["last_seen"])
            if seen and t-seen>STALE and r["sharing"]:
                key=f"stale:{r['employee_id']}:{r['client_id']}:{r['last_seen']}"
                open_offline(d,r["employee_id"],None,iso(seen+STALE),key,"stale check-in estimate")


def record_customer_arrivals(db,eid,session_id,event_key,lat,lon,accuracy,recorded_at):
    """Create one REACHED visit on geofence entry; close it after a confirmed exit."""
    if lat is None or lon is None or accuracy is None or accuracy > 150:
        return
    customers=db.execute("SELECT * FROM customers WHERE is_active=1").fetchall()
    for customer in customers:
        distance_m=dist((lat,lon),(customer["latitude"],customer["longitude"]))
        open_visit=db.execute("""SELECT visit_id FROM customer_visits
          WHERE employee_id=? AND customer_id=? AND departed_at IS NULL
          ORDER BY reached_at DESC LIMIT 1""",(eid,customer["customer_id"])).fetchone()
        radius=float(customer["radius_m"])
        if open_visit:
            exit_radius=radius+max(25.0,min(float(accuracy),50.0))
            if distance_m>exit_radius:
                db.execute("UPDATE customer_visits SET departed_at=? WHERE visit_id=? AND departed_at IS NULL",
                           (iso(recorded_at),open_visit["visit_id"]))
        elif distance_m<=radius and accuracy<=max(50.0,min(150.0,radius)):
            db.execute("""INSERT INTO customer_visits
              (visit_id,employee_id,customer_id,session_id,source_event_key,reached_at,
               latitude,longitude,accuracy_m,distance_m,received_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
              (str(uuid.uuid4()),eid,customer["customer_id"],session_id,event_key,iso(recorded_at),
               lat,lon,accuracy,distance_m,iso(now())))


def get_customers(active_only=False):
    sql="SELECT * FROM customers"
    if active_only:sql+=" WHERE is_active=1"
    sql+=" ORDER BY customer_name COLLATE NOCASE"
    with conn() as db:return [dict(row) for row in db.execute(sql).fetchall()]


def get_customer_visits(employee_ids=None,since=None,until=None,reported_since=None,limit=500):
    if employee_ids is not None and not employee_ids:return []
    sql="""SELECT v.*,e.name AS employee_name,c.customer_name,c.latitude AS customer_latitude,
      c.longitude AS customer_longitude,c.radius_m,f.started_at AS travel_started_at,
      f.latitude AS factory_latitude,f.longitude AS factory_longitude,f.accuracy_m AS factory_accuracy_m,x.done_at AS job_done_at,
      f.origin_label AS travel_start_location
      FROM customer_visits v JOIN employees e USING(employee_id) JOIN customers c USING(customer_id)
      LEFT JOIN factory_departures f ON f.journey_id=v.travel_start_id
      LEFT JOIN trip_sheet_stops x ON x.visit_id=v.visit_id WHERE 1=1"""
    args=[]
    if employee_ids is not None:
        sql+=f" AND v.employee_id IN ({','.join('?' for _ in employee_ids)})"
        args.extend(employee_ids)
    if since:sql+=" AND v.reached_at>=?";args.append(iso(since))
    if until:sql+=" AND v.reached_at<?";args.append(iso(until))
    if reported_since:sql+=" AND v.received_at>=?";args.append(iso(reported_since))
    sql+=" ORDER BY v.reached_at DESC LIMIT ?";args.append(int(limit))
    with conn() as db:return [dict(row) for row in db.execute(sql,args).fetchall()]


def get_trip_status():
    """Return the latest open trip and latest customer stop for each employee."""
    with conn() as db:
        open_trips=db.execute("""SELECT f.*,e.name FROM factory_departures f JOIN employees e USING(employee_id)
          WHERE f.reached_visit_id IS NULL ORDER BY f.started_at DESC""").fetchall()
        visits=db.execute("""SELECT v.employee_id,v.visit_id,v.reached_at,v.departed_at,c.customer_name,x.done_at
          FROM customer_visits v JOIN customers c USING(customer_id)
          LEFT JOIN trip_sheet_stops x ON x.visit_id=v.visit_id
          ORDER BY v.reached_at DESC""").fetchall()
    trips={}
    for trip in open_trips:trips.setdefault(trip["employee_id"],dict(trip))
    latest_visits={}
    for visit in visits:latest_visits.setdefault(visit["employee_id"],dict(visit))
    return trips,latest_visits


def get_employee_trip_sheet(eid):
    today=now().astimezone().date().isoformat()
    with conn() as db:
        sheet=db.execute("""SELECT * FROM trip_sheets WHERE employee_id=? AND service_date=?
          ORDER BY created_at DESC LIMIT 1""",(eid,today)).fetchone()
        if not sheet:return None,[]
        stops=db.execute("""SELECT s.*,c.customer_name,c.latitude,c.longitude,c.radius_m
          FROM trip_sheet_stops s JOIN customers c USING(customer_id)
          WHERE s.sheet_id=? ORDER BY s.stop_order""",(sheet["sheet_id"],)).fetchall()
    return dict(sheet),[dict(stop) for stop in stops]


def get_today_trip_sheets():
    today=now().astimezone().date().isoformat()
    with conn() as db:
        rows=db.execute("""SELECT s.sheet_id,s.service_date,s.status,e.name AS employee_name,
          x.stop_order,c.customer_name,x.status AS stop_status,x.reached_at,x.done_at
          FROM trip_sheets s JOIN employees e USING(employee_id)
          JOIN trip_sheet_stops x USING(sheet_id) JOIN customers c USING(customer_id)
          WHERE s.service_date=? ORDER BY e.name,x.stop_order""",(today,)).fetchall()
    return [dict(row) for row in rows]


def clear_reached_data():
    """Clear customer arrival records and their employee-created endpoint rows."""
    with conn() as db:
        generated=db.execute("""SELECT DISTINCT c.customer_id FROM customers c JOIN customer_visits v USING(customer_id)
          WHERE v.arrival_source='employee_button' AND c.is_active=0""").fetchall()
        deleted=db.execute("SELECT COUNT(*) n FROM customer_visits").fetchone()["n"]
        db.execute("DELETE FROM customer_visits")
        journeys=db.execute("SELECT COUNT(*) n FROM factory_departures").fetchone()["n"]
        db.execute("DELETE FROM factory_departures")
        for row in generated:
            db.execute("DELETE FROM customers WHERE customer_id=? AND is_active=0",(row["customer_id"],))
    return int(deleted),len(generated),int(journeys)


def employee_start_trip(eid,origin_label=None,origin_visit_id=None):
    """Record a trip departure from the factory or the employee's latest customer visit."""
    t=now()
    with conn() as db:
        presence=db.execute("SELECT client_id,sharing,last_seen FROM presence WHERE employee_id=?",(eid,)).fetchone()
        if not presence or not presence["sharing"] or not presence["last_seen"] or t-(dt(presence["last_seen"]) or t)>STALE:
            return False,"Location sharing is not active or the latest phone update is stale. Keep sharing and try again."
        fix=db.execute("""SELECT * FROM tracking_events WHERE employee_id=? AND client_id=? AND event_type='location'
          ORDER BY recorded_at DESC LIMIT 1""",(eid,presence["client_id"])).fetchone()
        if not fix or fix["latitude"] is None or fix["longitude"] is None or fix["accuracy_m"] is None:
            return False,"A current GPS location is not available yet. Wait for a location update and try again."
        captured=dt(fix["recorded_at"])
        if not captured or t-captured>STALE or t<captured-timedelta(seconds=10):
            return False,"The latest GPS fix is stale. Wait for a new location update and try again."
        active=db.execute("SELECT started_at FROM factory_departures WHERE employee_id=? AND reached_visit_id IS NULL ORDER BY started_at DESC LIMIT 1",(eid,)).fetchone()
        if active:
            stamp=dt(active["started_at"])
            return True,f"Trip is already in progress{(' since '+stamp.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')) if stamp else ''}. Press REACHED when you arrive."
        if origin_label is None:
            origin=db.execute("SELECT visit_id,customer_id FROM customer_visits WHERE employee_id=? ORDER BY reached_at DESC LIMIT 1",(eid,)).fetchone()
            origin_label="Factory"
            if origin:
                origin_visit_id=origin["visit_id"]
                customer=db.execute("SELECT customer_name FROM customers WHERE customer_id=?",(origin["customer_id"],)).fetchone()
                origin_label=customer["customer_name"] if customer else "Previous service location"
        if origin_visit_id:
            db.execute("UPDATE customer_visits SET departed_at=? WHERE visit_id=? AND employee_id=? AND departed_at IS NULL",(iso(captured),origin_visit_id,eid))
        db.execute("""INSERT INTO factory_departures(journey_id,employee_id,session_id,source_event_key,started_at,
          latitude,longitude,accuracy_m,origin_label,origin_visit_id) VALUES(?,?,?,?,?,?,?,?,?,?)""",
          (str(uuid.uuid4()),eid,fix["session_id"],f"{fix['client_id']}:{fix['client_seq']}",iso(captured),
           float(fix["latitude"]),float(fix["longitude"]),float(fix["accuracy_m"]),origin_label,origin_visit_id))
        return True,f"Trip started from {origin_label} at {captured.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}. Press REACHED at the next customer."


def employee_reached(eid,employee_name,customer_name,trip_stop_id=None):
    """Save the employee's current location as a new customer visit endpoint."""
    t=now()
    with conn() as db:
        presence=db.execute("SELECT client_id,sharing,last_seen FROM presence WHERE employee_id=?",(eid,)).fetchone()
        if not presence or not presence["sharing"] or not presence["last_seen"] or t-(dt(presence["last_seen"]) or t)>STALE:
            return False,"Location sharing is not active or the latest phone update is stale. Keep sharing and try again."
        fix=db.execute("""SELECT * FROM tracking_events WHERE employee_id=? AND client_id=? AND event_type='location'
          ORDER BY recorded_at DESC LIMIT 1""",(eid,presence["client_id"])).fetchone()
        if not fix or fix["latitude"] is None or fix["longitude"] is None or fix["accuracy_m"] is None:
            return False,"A current GPS location is not available yet. Wait for a location update and try again."
        captured=dt(fix["recorded_at"])
        if not captured or t-captured>STALE or t<captured-timedelta(seconds=10):
            return False,"The latest GPS fix is stale. Wait for a new location update and try again."
        accuracy=float(fix["accuracy_m"]); lat=float(fix["latitude"]);lon=float(fix["longitude"])
        if trip_stop_id:
            stop=db.execute("""SELECT x.customer_id,x.status,c.customer_name,c.latitude,c.longitude
              FROM trip_sheet_stops x JOIN trip_sheets s USING(sheet_id) JOIN customers c USING(customer_id)
              WHERE x.stop_id=? AND s.employee_id=?""",(trip_stop_id,eid)).fetchone()
            if not stop or stop["status"]!="planned":
                return False,"This trip-sheet stop is no longer waiting for REACHED. Refresh the page and try again."
            customer_id=stop["customer_id"];label=stop["customer_name"]
            distance_m=dist((lat,lon),(float(stop["latitude"]),float(stop["longitude"])))
        else:
            label=customer_name.strip()[:120] if customer_name and customer_name.strip() else f"Visit · {employee_name} · {captured.astimezone().strftime('%Y-%m-%d %H:%M')}"
            customer_id=str(uuid.uuid4())
            db.execute("""INSERT INTO customers(customer_id,customer_name,latitude,longitude,radius_m,is_active,created_at,updated_at)
              VALUES(?,?,?,?,25,0,?,?)""",(customer_id,label,lat,lon,iso(t),iso(t)))
            distance_m=0.0
        visit_id=str(uuid.uuid4())
        db.execute("""INSERT INTO customer_visits(visit_id,employee_id,customer_id,session_id,source_event_key,reached_at,
          latitude,longitude,accuracy_m,distance_m,received_at,arrival_source,confirmation_status,travel_start_id)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,'employee_button','pending',?)""",
          (visit_id,eid,customer_id,fix["session_id"],f"{fix['client_id']}:{fix['client_seq']}",iso(captured),
           lat,lon,accuracy,distance_m,iso(t),None))
        journey=db.execute("SELECT journey_id FROM factory_departures WHERE employee_id=? AND reached_visit_id IS NULL ORDER BY started_at DESC LIMIT 1",(eid,)).fetchone()
        if journey:
            db.execute("UPDATE customer_visits SET travel_start_id=? WHERE visit_id=?",(journey["journey_id"],visit_id))
            db.execute("UPDATE factory_departures SET reached_visit_id=? WHERE journey_id=?",(visit_id,journey["journey_id"]))
        if trip_stop_id:
            db.execute("UPDATE trip_sheet_stops SET status='reached',reached_at=?,visit_id=? WHERE stop_id=? AND status='planned'",(iso(captured),visit_id,trip_stop_id))
            sheet_id=db.execute("SELECT sheet_id FROM trip_sheet_stops WHERE stop_id=?",(trip_stop_id,)).fetchone()["sheet_id"]
            db.execute("UPDATE trip_sheets SET status='in_progress' WHERE sheet_id=?",(sheet_id,))
        return True,f"REACHED saved at {lat:.6f}, {lon:.6f}. Your manager can review this visit."


def employee_done_job(eid,trip_stop_id):
    t=now()
    with conn() as db:
        row=db.execute("""SELECT x.sheet_id,x.status FROM trip_sheet_stops x JOIN trip_sheets s USING(sheet_id)
          WHERE x.stop_id=? AND s.employee_id=?""",(trip_stop_id,eid)).fetchone()
        if not row or row["status"]!="reached":return False,"Press REACHED for this stop before marking the job done."
        db.execute("UPDATE trip_sheet_stops SET status='done',done_at=? WHERE stop_id=?",(iso(t),trip_stop_id))
        remaining=db.execute("SELECT COUNT(*) n FROM trip_sheet_stops WHERE sheet_id=? AND status!='done'",(row["sheet_id"],)).fetchone()["n"]
        if not remaining:db.execute("UPDATE trip_sheets SET status='completed' WHERE sheet_id=?",(row["sheet_id"],))
    return True,f"DONE JOB saved at {t.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}."


def save_update(eid,payload):
    if not isinstance(payload,dict) or payload.get("employee_id")!=eid:return
    cid=str(payload.get("client_id",""))[:100]
    if not cid:return
    received=now(); observed=dt(payload.get("observed_at")) or received
    with conn() as d:
        prior=d.execute("SELECT * FROM presence WHERE employee_id=?",(eid,)).fetchone()
        if prior and prior["sharing"] and prior["last_seen"]:
            seen=dt(prior["last_seen"])
            if seen and received-seen>STALE:
                has_off=any(isinstance(x,dict) and x.get("type")=="network" and x.get("state")=="offline" for x in payload.get("events",[]))
                if not has_off:
                    key=f"stale:{eid}:{prior['client_id']}:{prior['last_seen']}"
                    open_offline(d,eid,None,iso(seen+STALE),key,"stale check-in estimate")
        d.execute("UPDATE presence SET client_id=?,online_reported=?,sharing=?,last_seen=? WHERE employee_id=?",
          (cid,int(bool(payload.get("online"))),int(bool(payload.get("sharing"))),iso(received),eid))
        for ev in payload.get("events",[])[:100]:
            if not isinstance(ev,dict):continue
            typ=ev.get("type")
            if typ not in {"session_start","session_stop","location","network"}:continue
            recorded=dt(ev.get("recorded_at"))
            if not recorded:continue
            try:
                seq=int(ev.get("seq")); lat=float(ev["latitude"]) if ev.get("latitude") is not None else None
                lon=float(ev["longitude"]) if ev.get("longitude") is not None else None
                acc=float(ev["accuracy_m"]) if ev.get("accuracy_m") is not None else None
            except (KeyError,TypeError,ValueError):continue
            if lat is not None and not -90<=lat<=90:continue
            if lon is not None and not -180<=lon<=180:continue
            sid=str(ev.get("session_id") or "")[:100] or None
            state=ev.get("state") if typ=="network" else None
            if typ=="network" and state not in {"online","offline"}:continue
            cur=d.execute("""INSERT OR IGNORE INTO tracking_events
              (employee_id,client_id,client_seq,event_type,session_id,latitude,longitude,accuracy_m,state,recorded_at,received_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
              (eid,cid,seq,typ,sid,lat,lon,acc,state,iso(recorded),iso(received)))
            if cur.rowcount==0:continue
            if typ=="location" and lat is not None and lon is not None:
                record_customer_arrivals(d,eid,sid,f"{cid}:{seq}",lat,lon,acc,recorded)
            if typ=="session_start" and sid:
                d.execute("""INSERT OR IGNORE INTO tracking_sessions(session_id,employee_id,client_id,started_at,start_latitude,start_longitude)
                  VALUES(?,?,?,?,?,?)""",(sid,eid,cid,iso(recorded),lat,lon))
            elif typ=="session_stop" and sid:
                d.execute("""UPDATE tracking_sessions SET stopped_at=?,stop_latitude=?,stop_longitude=?
                  WHERE session_id=? AND employee_id=? AND stopped_at IS NULL""",(iso(recorded),lat,lon,sid,eid))
            elif typ=="network":
                key=f"client:{eid}:{cid}:{seq}"
                if state=="offline":
                    recent=d.execute("""SELECT recorded_at,returned_at FROM connectivity_log WHERE employee_id=?
                      AND state='offline' AND returned_at IS NOT NULL ORDER BY log_id DESC LIMIT 1""",(eid,)).fetchone()
                    start,end=(dt(recent["recorded_at"]),dt(recent["returned_at"])) if recent else (None,None)
                    if not(start and end and start<=recorded<=end):
                        open_offline(d,eid,sid,iso(recorded),key,"device connectivity event")
                else:
                    recent=d.execute("""SELECT recorded_at,returned_at FROM connectivity_log WHERE employee_id=?
                      AND state='offline' AND returned_at IS NOT NULL ORDER BY log_id DESC LIMIT 1""",(eid,)).fetchone()
                    start,end=(dt(recent["recorded_at"]),dt(recent["returned_at"])) if recent else (None,None)
                    if not(start and end and start<=recorded<=end):
                        close_offline(d,eid,iso(recorded),"device reconnection event")
        if payload.get("online"):close_offline(d,eid,iso(observed),"server check-in")

def ack_seq(eid,cid):
    if not cid:return 0
    with conn() as d:r=d.execute("SELECT COALESCE(MAX(client_seq),0) n FROM tracking_events WHERE employee_id=? AND client_id=?",(eid,cid)).fetchone()
    return int(r["n"])
def team_data():
    t=now()
    with conn() as d:
        rows=d.execute("""SELECT e.employee_id,e.name,p.online_reported,p.sharing,p.last_seen,
          (SELECT latitude FROM tracking_events x WHERE x.employee_id=e.employee_id AND x.event_type='location' ORDER BY recorded_at DESC LIMIT 1) latitude,
          (SELECT longitude FROM tracking_events x WHERE x.employee_id=e.employee_id AND x.event_type='location' ORDER BY recorded_at DESC LIMIT 1) longitude,
          (SELECT recorded_at FROM tracking_events x WHERE x.employee_id=e.employee_id AND x.event_type='location' ORDER BY recorded_at DESC LIMIT 1) location_at
          FROM employees e JOIN presence p USING(employee_id) ORDER BY e.employee_id""").fetchall()
        fixes={}
        for r in rows:
            fixes[r["employee_id"]]=d.execute("""SELECT latitude,longitude,accuracy_m,recorded_at FROM tracking_events
              WHERE employee_id=? AND event_type='location' ORDER BY recorded_at DESC LIMIT 2""",(r["employee_id"],)).fetchall()
    result=[]
    for r in rows:
        x=dict(r);seen=dt(x["last_seen"])
        x["online"]=bool(x["online_reported"]) and bool(seen and t-seen<=STALE)
        x["sharing_now"]=x["online"] and bool(x["sharing"])
        x["speed_kmh"]=0.0
        pair=fixes.get(x["employee_id"],[])
        if len(pair)>1:
            newest,previous=pair[0],pair[1]
            elapsed=(dt(newest["recorded_at"])-dt(previous["recorded_at"])).total_seconds()
            if elapsed>0:
                metres=dist((previous["latitude"],previous["longitude"]),(newest["latitude"],newest["longitude"]))
                x["speed_kmh"]=metres/elapsed*3.6 if metres>=max(8,min(float(newest["accuracy_m"] or 0)*0.5,25)) else 0.0
        loc=dt(x["location_at"])
        if not x["online"]:
            x["travel_state"]="Offline" if seen else "Not connected";x["state_color"]="#d4474f"
        elif not x["sharing_now"]:
            x["travel_state"]="Sharing paused";x["state_color"]="#7b8794"
        elif loc is None:
            x["travel_state"]="Waiting for location";x["state_color"]="#7b8794"
        elif t-loc>STALE:
            x["travel_state"]="Location stale";x["state_color"]="#7b8794"
        elif x["speed_kmh"]>=2.0:
            x["travel_state"]="Moving";x["state_color"]="#15966b"
        else:
            x["travel_state"]="Stationary";x["state_color"]="#e28a2b"
        result.append(x)
    return result
def get_points(cutoff):
    sql="""SELECT x.*,e.name FROM tracking_events x JOIN employees e USING(employee_id)
      WHERE event_type='location'""";args=()
    if cutoff:sql+=" AND recorded_at>=?";args=(iso(cutoff),)
    sql+=" ORDER BY recorded_at,client_seq"
    with conn() as d:return [dict(x) for x in d.execute(sql,args).fetchall()]
def get_sessions():
    with conn() as d:return [dict(x) for x in d.execute("""SELECT s.*,e.name,
      (SELECT COUNT(*) FROM tracking_events x WHERE x.session_id=s.session_id AND x.event_type='location') points
      FROM tracking_sessions s JOIN employees e USING(employee_id) ORDER BY started_at DESC""").fetchall()]
def get_offline():
    with conn() as d:rows=d.execute("SELECT c.*,e.name FROM connectivity_log c JOIN employees e USING(employee_id) ORDER BY recorded_at DESC").fetchall()
    out=[]
    for r in rows:
        x=dict(r);start=dt(x["recorded_at"]);end=dt(x["returned_at"]) or now()
        x["seconds"]=max(0,(end-start).total_seconds()) if start else 0;out.append(x)
    return out
def dist(a,b):
    la,lo=map(math.radians,a);lb,lbo=map(math.radians,b);dl=lb-la;do=lbo-lo
    h=math.sin(dl/2)**2+math.cos(la)*math.cos(lb)*math.sin(do/2)**2
    return 6371000*2*math.atan2(math.sqrt(h),math.sqrt(1-h))
def duration(seconds):
    m=max(0,int(seconds//60));h,m=divmod(m,60)
    return f"{h}h {m}m" if h else f"{m}m"


def stay_rows(points,team):
    grouped={}
    for p in points:
        if p.get("session_id"):grouped.setdefault((p["employee_id"],p["session_id"]),[]).append(p)
    live={x["employee_id"]:x["sharing_now"] for x in team};names={x["employee_id"]:x["name"] for x in team};rows=[]
    for (eid,sid),pts in grouped.items():
        visits=[]
        for p in pts:
            p["_dt"]=dt(p["recorded_at"])
            if not p["_dt"]:continue
            if not visits:visits.append([p]);continue
            prev=visits[-1][-1]
            if p["_dt"]-prev["_dt"]<=DWELL_GAP and dist((prev["latitude"],prev["longitude"]),(p["latitude"],p["longitude"]))<=DWELL_M:visits[-1].append(p)
            else:visits.append([p])
        for i,v in enumerate(visits):
            first,last=v[0],v[-1];end=last["_dt"]
            if i==len(visits)-1 and live.get(eid) and now()-end<DWELL_GAP:end=min(now(),end+DWELL_GAP)
            rows.append({"Employee":names[eid],"Location area":f"{last['latitude']:.5f}, {last['longitude']:.5f}",
              "Arrived":first["_dt"].astimezone().strftime("%b %d %H:%M:%S"),"Latest point":last["_dt"].astimezone().strftime("%H:%M:%S"),
              "Time at area":duration(max(0,(end-first["_dt"]).total_seconds())),"Points":len(v),"Session":sid[:8],"_sort":last["_dt"]})
    return sorted(rows,key=lambda x:x["_sort"],reverse=True)

def draw_map(points, team, style="Street", customers=None, arrival_points=None):
    customers=customers or []
    arrival_points=arrival_points or []
    if not points and not any(x["latitude"] is not None for x in team) and not customers and not arrival_points:
        st.info("No locations yet. Employees can start a sharing session on their phones.");return
    import folium
    from folium.plugins import Fullscreen
    from streamlit_folium import st_folium
    latest={x["employee_id"]:x for x in team if x["latitude"] is not None}
    centers=[[x["latitude"],x["longitude"]] for x in latest.values()]
    if not centers and points:centers=[[points[-1]["latitude"],points[-1]["longitude"]]]
    centers.extend([[x["latitude"],x["longitude"]] for x in customers])
    centers.extend([[x["latitude"],x["longitude"]] for x in arrival_points])
    if not centers:centers=[[points[-1]["latitude"],points[-1]["longitude"]]]
    if style=="Satellite imagery":
        fmap=folium.Map(location=centers[0],zoom_start=12,tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",attr="Tiles © Esri",control_scale=True)
    else:
        fmap=folium.Map(location=centers[0],zoom_start=12,tiles="OpenStreetMap",control_scale=True)
    Fullscreen(position="topright",title="View full screen",title_cancel="Exit full screen",force_separate_button=True).add_to(fmap)
    paths={}
    for point in points:
        if point.get("session_id"):
            paths.setdefault((point["employee_id"],point["session_id"]),[]).append(point)
    palette={eid:f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}" for eid,rgb in COLORS.items()}
    for (eid,sid),items in paths.items():
        if len(items)>1:
            stride=max(1,len(items)//1200)
            coords=[[v["latitude"],v["longitude"]] for v in items[::stride]]
            if coords[-1]!=[items[-1]["latitude"],items[-1]["longitude"]]:coords.append([items[-1]["latitude"],items[-1]["longitude"]])
            folium.PolyLine(coords,color=palette.get(eid,"#3b7180"),weight=4,opacity=.8,tooltip=f"{items[0]['name']} · route {sid[:8]}").add_to(fmap)
    for customer in customers:
        lat,lon=float(customer["latitude"]),float(customer["longitude"])
        name=html.escape(str(customer["customer_name"]))
        radius=float(customer["radius_m"])
        folium.Circle([lat,lon],radius=radius,color="#2563eb",weight=2,fill=True,fill_color="#3b82f6",fill_opacity=.12,tooltip=f"{name} · {radius:.0f} m arrival zone").add_to(fmap)
        popup=(f"<b>Customer: {name}</b><br>Arrival radius: {radius:.0f} m<br>"
               f"{lat:.6f}, {lon:.6f}<br><a target='_blank' href='https://www.google.com/maps?q={lat},{lon}'>Open customer in Google Maps</a>")
        folium.Marker([lat,lon],tooltip=f"Customer · {name}",popup=folium.Popup(popup,max_width=300),icon=folium.Icon(color="blue",icon="info-sign")).add_to(fmap)
    for visit in arrival_points:
        lat,lon=float(visit["latitude"]),float(visit["longitude"])
        name=html.escape(str(visit["customer_name"]));employee=html.escape(str(visit["employee_name"]))
        stamp=dt(visit["reached_at"]);when=stamp.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if stamp else "Unknown"
        popup=(f"<b>REACHED: {name}</b><br>{employee} · {when}<br>GPS accuracy ±{visit['accuracy_m']:.0f} m<br>"
               f"{lat:.6f}, {lon:.6f}<br><a target='_blank' href='https://www.google.com/maps?q={lat},{lon}'>Open in Google Maps</a>")
        folium.Marker([lat,lon],tooltip=f"REACHED · {name} · {employee}",popup=folium.Popup(popup,max_width=330),icon=folium.Icon(color="green",icon="flag")).add_to(fmap)
    for eid,x in latest.items():
        color=x["state_color"]
        lat,lon=x["latitude"],x["longitude"]
        stamp=dt(x["location_at"])
        when=stamp.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if stamp else "Unknown"
        popup=(f"<b>{x['name']}</b><br>{x['travel_state']} · {x['speed_kmh']:.1f} km/h<br>"
               f"{lat:.6f}, {lon:.6f}<br>Last fix: {when}<br>"
               f"<a target='_blank' href='https://www.google.com/maps?q={lat},{lon}'>Open location in Google Maps</a>")
        folium.CircleMarker([lat,lon],radius=10,color=color,weight=3,fill=True,fill_color=color,fill_opacity=.9,tooltip=f"{x['name']} · {x['travel_state']}",popup=folium.Popup(popup,max_width=300)).add_to(fmap)
    if len(centers)>1:fmap.fit_bounds(centers,padding=(28,28))
    st_folium(fmap,height=500,use_container_width=True,returned_objects=[])
    st.caption("Route colors identify employees; marker colors show status: green moving · orange stationary · red offline · gray sharing paused.")


def delete_customer_record(customer_id):
    """Delete an unused customer; preserve customer references in trips and visit history."""
    with conn() as db:
        customer=db.execute("SELECT customer_name FROM customers WHERE customer_id=?",(customer_id,)).fetchone()
        if not customer:return False,"Customer record was not found. Refresh the manager page."
        visits=db.execute("SELECT COUNT(*) n FROM customer_visits WHERE customer_id=?",(customer_id,)).fetchone()["n"]
        stops=db.execute("SELECT COUNT(*) n FROM trip_sheet_stops WHERE customer_id=?",(customer_id,)).fetchone()["n"]
        if visits or stops:
            return False,"This customer is used by visit or trip-sheet history and cannot be permanently deleted. Uncheck Monitor this customer to archive it."
        db.execute("DELETE FROM customers WHERE customer_id=?",(customer_id,))
    return True,f"Deleted customer record: {customer['customer_name']}."


def customer_admin():
    with st.expander("Register and manage customer locations"):
        add_tab,manage_tab=st.tabs(["Add a customer","Manage customers"])
        with add_tab:
            st.caption("Enter the customer's actual map coordinates. New entries start with a 100 m arrival radius, which you can adjust.")
            with st.form("add_customer_location"):
                customer_name=st.text_input("Customer name",max_chars=120)
                col_lat,col_lon=st.columns(2)
                latitude=col_lat.number_input("Customer latitude",min_value=-90.0,max_value=90.0,value=0.0,format="%.6f")
                longitude=col_lon.number_input("Customer longitude",min_value=-180.0,max_value=180.0,value=0.0,format="%.6f")
                radius_m=st.number_input("Arrival radius (metres)",min_value=25.0,max_value=5000.0,value=100.0,step=25.0)
                add_customer=st.form_submit_button("Save customer location")
            if add_customer:
                if not customer_name.strip():
                    st.error("Enter a customer name.")
                else:
                    timestamp=iso(now())
                    with conn() as db:
                        db.execute("""INSERT INTO customers
                          (customer_id,customer_name,latitude,longitude,radius_m,is_active,created_at,updated_at)
                          VALUES(?,?,?,?,?,1,?,?)""",
                          (str(uuid.uuid4()),customer_name.strip(),latitude,longitude,radius_m,timestamp,timestamp))
                    st.rerun()
        with manage_tab:
            customers=get_customers()
            if not customers:
                st.caption("No customers registered yet.")
            else:
                customer_ids=[x["customer_id"] for x in customers]
                customer_id=st.selectbox("Customer to edit",customer_ids,format_func=lambda key:next((x["customer_name"] for x in customers if x["customer_id"]==key),key))
                customer=next(x for x in customers if x["customer_id"]==customer_id)
                with st.form("edit_customer_location"):
                    edit_name=st.text_input("Customer name",value=customer["customer_name"],max_chars=120)
                    c1,c2=st.columns(2)
                    edit_lat=c1.number_input("Customer latitude",min_value=-90.0,max_value=90.0,value=float(customer["latitude"]),format="%.6f")
                    edit_lon=c2.number_input("Customer longitude",min_value=-180.0,max_value=180.0,value=float(customer["longitude"]),format="%.6f")
                    edit_radius=st.number_input("Arrival radius (metres)",min_value=25.0,max_value=5000.0,value=float(customer["radius_m"]),step=25.0)
                    edit_active=st.checkbox("Monitor this customer",value=bool(customer["is_active"]))
                    save_customer=st.form_submit_button("Update customer")
                if save_customer:
                    if not edit_name.strip():
                        st.error("Customer name cannot be empty.")
                    else:
                        with conn() as db:
                            db.execute("""UPDATE customers SET customer_name=?,latitude=?,longitude=?,radius_m=?,
                              is_active=?,updated_at=? WHERE customer_id=?""",
                              (edit_name.strip(),edit_lat,edit_lon,edit_radius,int(edit_active),iso(now()),customer_id))
                        st.rerun()
                rows=[{"Customer":x["customer_name"],"Latitude":x["latitude"],"Longitude":x["longitude"],"Arrival radius (m)":x["radius_m"],"Monitoring":"Active" if x["is_active"] else "Paused"} for x in customers]
                st.caption("Registered customer sites, coordinates, arrival radii, and monitoring state.")
                st.dataframe(rows,hide_index=True)
                with st.expander("Delete customer record"):
                    st.warning("Deletion is permanent. Customers used in visit history or any trip sheet are protected; pause monitoring instead to keep their history.")
                    confirm_name=st.text_input("Type the customer name to confirm",key=f"delete-customer-confirm-{customer_id}")
                    if st.button("Delete customer permanently",type="primary",disabled=confirm_name!=customer["customer_name"],key=f"delete-customer-{customer_id}"):
                        deleted,message=delete_customer_record(customer_id)
                        if deleted:st.success(message);st.rerun()
                        else:st.error(message)


def trip_sheet_admin():
    with st.expander("Assign engineer trip sheets"):
        customers=get_customers(active_only=True)
        if not customers:
            st.info("Register active customer locations before assigning a trip sheet.")
            return
        customer_ids=[x["customer_id"] for x in customers]
        today=now().astimezone().date()
        stop_count=int(st.number_input("Number of customer stops",min_value=1,max_value=20,value=3,step=1,key="trip_sheet_stop_count"))
        customer_label=lambda key:"Choose a customer…" if key is None else next((f"{x['customer_name']} · {x['latitude']:.6f}, {x['longitude']:.6f}" for x in customers if x["customer_id"]==key),key)
        with st.form("assign_engineer_trip_sheet"):
            employee_id=st.selectbox("Field engineer",[x[0] for x in TEAM],format_func=lambda key:next((x[1] for x in TEAM if x[0]==key),key))
            service_date=st.date_input("Trip date",value=today)
            stop_ids=[st.selectbox(f"Stop {index}",[None]+customer_ids,index=0,format_func=customer_label,key=f"trip-sheet-stop-{index}") for index in range(1,stop_count+1)]
            assign=st.form_submit_button("Save trip sheet",type="primary")
        if assign:
            stop_ids=[customer_id for customer_id in stop_ids if customer_id]
            if not stop_ids:
                st.error("Choose at least one customer stop.")
            elif len(stop_ids)!=len(set(stop_ids)):
                st.error("Choose a different customer for each stop, or reduce the number of stops.")
            else:
                assignment_error=None
                assignment_saved=False
                with conn() as db:
                    existing=db.execute("SELECT sheet_id,status FROM trip_sheets WHERE employee_id=? AND service_date=?",(employee_id,service_date.isoformat())).fetchone()
                    if existing and existing["status"]!="assigned":
                        assignment_error="This trip sheet has already started. Its stop list is locked to preserve the engineer's job records."
                    else:
                        sheet_id=existing["sheet_id"] if existing else str(uuid.uuid4());stamp=iso(now())
                        if existing:
                            db.execute("DELETE FROM trip_sheet_stops WHERE sheet_id=?",(sheet_id,))
                            db.execute("UPDATE trip_sheets SET created_at=?,created_by=? WHERE sheet_id=?",(stamp,auth_user["username"],sheet_id))
                        else:
                            db.execute("INSERT INTO trip_sheets(sheet_id,employee_id,service_date,created_at,created_by,status) VALUES(?,?,?,?,?,'assigned')",
                              (sheet_id,employee_id,service_date.isoformat(),stamp,auth_user["username"]))
                        db.executemany("INSERT INTO trip_sheet_stops(stop_id,sheet_id,stop_order,customer_id) VALUES(?,?,?,?)",
                          [(str(uuid.uuid4()),sheet_id,index,customer_id) for index,customer_id in enumerate(stop_ids,1)])
                        assignment_saved=True
                if assignment_error:
                    st.error(assignment_error)
                elif assignment_saved:
                    st.success("Trip sheet saved. The engineer can refresh their app to see it.")
                    st.rerun()
        sheets=get_today_trip_sheets()
        if sheets:
            st.caption("Today's assigned trip-sheet progress")
            st.dataframe([{"Engineer":row["employee_name"],"Stop":row["stop_order"],"Customer":row["customer_name"],
              "Status":row["stop_status"].replace("_"," ").title(),
              "Reached at":dt(row["reached_at"]).astimezone().strftime("%H:%M:%S") if row["reached_at"] else "—",
              "Done job at":dt(row["done_at"]).astimezone().strftime("%H:%M:%S") if row["done_at"] else "—"} for row in sheets],hide_index=True,use_container_width=True)


def manager():
    st.button("Refresh live status now",key="refresh-live-status",help="Fetch employee status and location points again immediately.")
    reconcile();team=team_data()
    st.markdown('<div class="hero"><span class="eyebrow">FIELD SERVICE · LIVE TEAM VIEW</span><h2>Employee locations and travel history</h2><span class="subtle">Only consented sharing sessions create location reports. Latest status refreshes every five seconds.</span></div>',unsafe_allow_html=True)
    with conn() as d:
        count=d.execute("SELECT COUNT(*) n FROM tracking_events WHERE event_type='location'").fetchone()["n"]
        active_customer_count=d.execute("SELECT COUNT(*) n FROM customers WHERE is_active=1").fetchone()["n"]
        arrivals_24h=d.execute("SELECT COUNT(*) n FROM customer_visits WHERE reached_at>=?",(iso(now()-timedelta(hours=24)),)).fetchone()["n"]
    a,b,c,d,e=st.columns(5);a.metric("Employees",len(team));b.metric("Sharing now",f"{sum(x['sharing_now'] for x in team)} / {len(team)}");c.metric("Moving",sum(x["travel_state"]=="Moving" for x in team));d.metric("Customers monitored",active_customer_count);e.metric("REACHED · 24h",arrivals_24h)
    st.caption(f"Manager data refreshed at {now().astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')} · automatic refresh every five seconds")
    with st.expander("Set your employee names"):
        choices=[x["employee_id"] for x in team]
        with st.form("rename_employee"):
            eid=st.selectbox("Employee profile",choices,format_func=lambda k:next((x["name"] for x in team if x["employee_id"]==k),k))
            existing=next((x["name"] for x in team if x["employee_id"]==eid),eid)
            new_name=st.text_input("Display name",value=existing,max_chars=80)
            rename=st.form_submit_button("Save employee name")
        if rename and new_name.strip():
            with conn() as db:db.execute("UPDATE employees SET name=? WHERE employee_id=?",(new_name.strip(),eid))
            global TEAM
            TEAM=[(key,new_name.strip() if key==eid else name) for key,name in TEAM]
            st.rerun()
    customer_admin()
    trip_sheet_admin()
    selected=st.multiselect("Employees on map and history",[x["employee_id"] for x in team],default=[x["employee_id"] for x in team],format_func=lambda k:next((x["name"] for x in team if x["employee_id"]==k),k))
    period=st.selectbox("Travel history range",["Last 24 hours","Last 7 days","Choose dates","All recorded history"])
    cutoff=None;end=now()+timedelta(seconds=1)
    if period=="Last 24 hours":cutoff=now()-timedelta(hours=24)
    elif period=="Last 7 days":cutoff=now()-timedelta(days=7)
    elif period=="Choose dates":
        span=st.date_input("Travel dates",value=(now().astimezone().date()-timedelta(days=6),now().astimezone().date()))
        if isinstance(span,tuple) and len(span)==2:
            start=datetime.combine(span[0],datetime.min.time()).astimezone(timezone.utc)
            end=datetime.combine(span[1]+timedelta(days=1),datetime.min.time()).astimezone(timezone.utc)
            cutoff=start
        else:end=now()+timedelta(seconds=1)
    else:end=now()+timedelta(seconds=1)
    style=st.radio("Map layer",["Street","Satellite imagery"],horizontal=True)
    points=get_points(cutoff)
    if period=="Choose dates" and isinstance(span,tuple) and len(span)==2:points=[x for x in points if (dt(x["recorded_at"]) or now())<end]
    points=[x for x in points if x["employee_id"] in selected]
    active_customers=get_customers(active_only=True)
    recent_arrivals=get_customer_visits(selected,reported_since=now()-timedelta(minutes=15),limit=20)
    if recent_arrivals:
        latest_arrival=recent_arrivals[0]
        arrived=dt(latest_arrival["reached_at"])
        arrived_text=arrived.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if arrived else latest_arrival["reached_at"]
        state_label={"pending":"awaiting manager confirmation","confirmed":"manager confirmed","rejected":"rejected by manager"}.get(latest_arrival["confirmation_status"],"awaiting manager confirmation")
        st.success(f"REACHED · {latest_arrival['employee_name']} reached {latest_arrival['customer_name']} at {arrived_text} (GPS accuracy ±{latest_arrival['accuracy_m']:.0f} m; {state_label}).")
    else:
        st.caption("No customer arrival recorded in the last 15 minutes.")
    st.subheader("Team map")
    route_legend='<div class="legend">'+"".join(f'<span class="legend-item"><i class="legend-dot" style="background:#{COLORS.get(e,(84,120,112))[0]:02x}{COLORS.get(e,(84,120,112))[1]:02x}{COLORS.get(e,(84,120,112))[2]:02x}"></i>{name}</span>' for e,name in TEAM if e in selected)+'</div>'
    status_legend='<div class="legend"><span class="legend-item"><i class="legend-dot" style="background:#15966b"></i>Moving</span><span class="legend-item"><i class="legend-dot" style="background:#e28a2b"></i>Stationary</span><span class="legend-item"><i class="legend-dot" style="background:#d4474f"></i>Offline</span><span class="legend-item"><i class="legend-dot" style="background:#7b8794"></i>Paused or stale</span></div>'
    st.markdown(route_legend+status_legend,unsafe_allow_html=True)
    map_team=[x for x in team if x["employee_id"] in selected]
    visits=get_customer_visits(selected,since=cutoff,until=end,limit=1000)
    draw_map(points,map_team,style,active_customers,visits)
    open_trips,latest_visits=get_trip_status()
    st.subheader("Customer arrival report")
    with st.expander("Clear test REACHED data"):
        st.warning("This removes all customer arrival records, employee-created endpoint points, and factory departure records from every employee. GPS travel history, employee accounts, and manager-registered customer sites are kept.")
        clear_phrase=st.text_input('Type "CLEAR REACHED DATA" to enable the delete button',key="clear_reached_phrase")
        if st.button("Delete all REACHED data",type="primary",disabled=clear_phrase!="CLEAR REACHED DATA",key="delete_reached_data"):
            visits_deleted,endpoints_deleted,journeys_deleted=clear_reached_data()
            st.session_state.pop("clear_reached_phrase",None)
            st.success(f"Cleared {visits_deleted} REACHED record(s), {endpoints_deleted} generated endpoint point(s), and {journeys_deleted} factory departure record(s).")
            st.rerun()
    if visits:
        pending_visits=[visit for visit in visits if visit["confirmation_status"]=="pending"]
        if pending_visits:
            st.markdown("**Arrivals awaiting your confirmation**")
            for visit in pending_visits[:20]:
                arrived=dt(visit["reached_at"])
                arrived_label=arrived.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if arrived else visit["reached_at"]
                st.write(f"{visit['employee_name']} · {visit['customer_name']} · {arrived_label} · employee at {visit['latitude']:.6f}, {visit['longitude']:.6f} · {visit['distance_m']:.0f} m from customer · GPS ±{visit['accuracy_m']:.0f} m")
                c1,c2=st.columns(2)
                if c1.button("Confirm arrival",key=f"confirm-{visit['visit_id']}",type="primary"):
                    with conn() as db:db.execute("UPDATE customer_visits SET confirmation_status='confirmed',confirmed_at=?,confirmed_by=? WHERE visit_id=? AND confirmation_status='pending'",(iso(now()),auth_user["username"],visit["visit_id"]))
                    st.rerun()
                if c2.button("Reject arrival",key=f"reject-{visit['visit_id']}"):
                    with conn() as db:db.execute("UPDATE customer_visits SET confirmation_status='rejected',confirmed_at=?,confirmed_by=? WHERE visit_id=? AND confirmation_status='pending'",(iso(now()),auth_user["username"],visit["visit_id"]))
                    st.rerun()
        visit_rows=[]
        for visit in visits:
            reached=dt(visit["reached_at"]);left=dt(visit["departed_at"])
            travel_start=dt(visit["travel_started_at"])
            travel_seconds=max(0,(reached-travel_start).total_seconds()) if reached and travel_start else None
            service_end=dt(visit["job_done_at"]) or left or now()
            service_seconds=max(0,(service_end-reached).total_seconds()) if reached else None
            visit_rows.append({"Event":"REACHED","Employee":visit["employee_name"],"Customer":visit["customer_name"],
              "Reached at":reached.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if reached else visit["reached_at"],
              "Travel start time":travel_start.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if travel_start else "Not recorded",
              "Travel start location":visit["travel_start_location"] or "Factory",
              "Travel duration":duration(travel_seconds) if travel_seconds is not None else "Not recorded",
              "Travel start coordinates":f"{visit['factory_latitude']:.6f}, {visit['factory_longitude']:.6f}" if visit["factory_latitude"] is not None else "—",
              "Arrival source":"Employee button" if visit["arrival_source"]=="employee_button" else "GPS geofence",
              "Service duration":duration(service_seconds) if service_seconds is not None else "Not recorded",
              "Job status":"Done" if visit["job_done_at"] else ("In service" if visit["arrival_source"]=="employee_button" else "—"),
              "Done job time":dt(visit["job_done_at"]).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if visit["job_done_at"] else "—",
              "Employee coordinates":f"{visit['latitude']:.6f}, {visit['longitude']:.6f}",
              "Customer coordinates":f"{visit['customer_latitude']:.6f}, {visit['customer_longitude']:.6f}",
              "Distance at arrival (m)":round(visit["distance_m"],1),"GPS accuracy (m)":round(visit["accuracy_m"],1),
              "Manager review":{"pending":"Pending","confirmed":"Confirmed","rejected":"Rejected"}.get(visit["confirmation_status"],"Pending"),
              "Reviewed by":visit["confirmed_by"] or "—",
              "Reviewed at":(dt(visit["confirmed_at"]).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if dt(visit["confirmed_at"]) else "—"),
              "Visit state":"At customer" if not left else "Departed",
              "Departed at":left.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if left else "—"})
        st.caption("Recorded customer arrivals with the capture time, employee, distance, and visit state.")
        st.dataframe(visit_rows,hide_index=True)
        st.download_button("Download customer arrival report (CSV)",pd.DataFrame(visit_rows).to_csv(index=False).encode("utf-8"),"decmobile_customer_arrivals.csv","text/csv")
    else:
        st.info("No customer arrivals match these employees and dates. Register customer coordinates and monitor an active sharing session to record REACHED events.")
    st.subheader("Employee status")
    rows=[]
    for x in team:
        seen,loc=dt(x["last_seen"]),dt(x["location_at"])
        trip=open_trips.get(x["employee_id"]);visit=latest_visits.get(x["employee_id"])
        trip_start=dt(trip["started_at"]) if trip else None
        reached=dt(visit["reached_at"]) if visit else None
        if trip:
            activity="Travelling";activity_detail=f"From {trip['origin_label']}"
        elif visit and visit["done_at"]:
            activity="Service complete";activity_detail=visit["customer_name"]
        elif visit and not visit["departed_at"]:
            activity="At customer · service";activity_detail=visit["customer_name"]
        else:
            activity=x["travel_state"];activity_since=None;activity_detail=""
        rows.append({"Employee":x["name"],"Status":x["travel_state"],"Trip / service":activity,
          "Customer / origin":activity_detail or "—",
          "Trip start":trip_start.astimezone().strftime("%b %d %H:%M:%S") if trip_start else "—",
          "Travel time":duration(max(0,(now()-trip_start).total_seconds())) if trip_start else "—",
          "Last reached":reached.astimezone().strftime("%b %d %H:%M:%S") if reached else "—",
          "Service time":duration(max(0,((dt(visit['done_at']) if visit and visit['done_at'] else (dt(visit['departed_at']) if visit and visit['departed_at'] else now()))-reached).total_seconds())) if reached else "—",
          "Speed (km/h)":round(x["speed_kmh"],1),"Latest location":f"{x['latitude']:.6f}, {x['longitude']:.6f}" if x["latitude"] is not None else "—","Open map":f"https://www.google.com/maps?q={x['latitude']},{x['longitude']}" if x["latitude"] is not None else "—","Location time":loc.astimezone().strftime("%b %d %H:%M:%S") if loc else "—","Last app contact":seen.astimezone().strftime("%H:%M:%S") if seen else "—"})
    st.dataframe(rows,use_container_width=True,hide_index=True,column_config={"Open map":st.column_config.LinkColumn("Open map")})
    st.subheader("Sharing sessions and hours");sessions=get_sessions();session_rows=[]
    for item in sessions:
        if item["employee_id"] not in selected:continue
        start,stop=dt(item["started_at"]),dt(item["stopped_at"]);seconds=max(0,((stop or now())-start).total_seconds()) if start else 0
        session_rows.append({"Employee":item["name"],"Status":"Stopped" if stop else "Session open","Started":start.astimezone().strftime("%Y-%m-%d %H:%M:%S") if start else "—","Stopped":stop.astimezone().strftime("%Y-%m-%d %H:%M:%S") if stop else "Still sharing","Sharing time":duration(seconds),"Points":item["points"],"Session":item["session_id"][:8]})
    if session_rows:st.dataframe(session_rows,use_container_width=True,hide_index=True)
    else:st.caption("No sharing sessions recorded for this selection.")
    stays=stay_rows(points,map_team);st.subheader("Time spent at each location")
    if stays:st.dataframe([{k:v for k,v in row.items() if k!="_sort"} for row in stays[:100]],use_container_width=True,hide_index=True);st.caption("Stops group reports within 140 m and a 10-minute sampling gap; estimated time is approximate.")
    else:st.caption("A stop appears after multiple reports near the same location.")
    offline=[x for x in get_offline() if x["employee_id"] in selected];st.subheader("Offline history")
    if offline:
        rows=[]
        for item in offline[:100]:
            start,finish=dt(item["recorded_at"]),dt(item["returned_at"])
            rows.append({"Employee":item["name"],"Offline since":start.astimezone().strftime("%Y-%m-%d %H:%M:%S") if start else "—","Reconnected":finish.astimezone().strftime("%Y-%m-%d %H:%M:%S") if finish else "Still offline","Offline duration":duration(item["seconds"]),"Detection":item["source"]})
        st.dataframe(rows,use_container_width=True,hide_index=True)
        st.caption("Offline starts use device network events when available; a missing heartbeat is marked as an estimate after 30 seconds.")
    else:st.caption("No offline intervals recorded.")
    st.subheader("Travel history point log")
    if points:
        logs=[]
        for item in reversed(points):
            t=dt(item["recorded_at"])
            logs.append({"Time":t.astimezone().strftime("%Y-%m-%d %H:%M:%S") if t else item["recorded_at"],"Employee":item["name"],"Session":(item.get("session_id") or "")[:8],"Latitude":item["latitude"],"Longitude":item["longitude"],"Accuracy (m)":round(item["accuracy_m"],1) if item["accuracy_m"] is not None else None})
        st.dataframe(logs,use_container_width=True,hide_index=True,height=350)
        st.download_button("Download selected travel history (CSV)",pd.DataFrame(logs).to_csv(index=False).encode("utf-8"),"decmobile_travel_history.csv","text/csv")
    else:st.info("No location reports match these employees and dates.")

@st.fragment(run_every="5s")
def live_dashboard():manager()

init_db()
configured_accounts=configured_users()
new_profiles=[]
for account in configured_accounts:
    if account.get("role")=="employee" and account.get("employee_id"):
        employee_id=str(account["employee_id"])
        employee_name=str(account.get("display_name") or account.get("username") or employee_id)
        if employee_id not in dict(TEAM):TEAM.append((employee_id,employee_name))
        COLORS.setdefault(employee_id,(84,120,112))
        new_profiles.append((employee_id,employee_name))
if new_profiles:
    with conn() as d:
        d.executemany("INSERT OR IGNORE INTO employees(employee_id,name) VALUES(?,?)",new_profiles)
        d.executemany("INSERT OR IGNORE INTO presence(employee_id) VALUES(?)",[(profile[0],) for profile in new_profiles])
auth_user=require_login()
if auth_user is None:st.stop()
if auth_user.get("role")=="employee" and auth_user.get("employee_id") not in dict(TEAM):
    st.error("Your assigned employee profile is not configured. Contact the system administrator.");st.stop()
if not st.session_state.get("access_audited"):
    with conn() as d:d.execute("INSERT INTO access_audit(username,action,recorded_at) VALUES(?,?,?)",(auth_user["username"],"login",iso(now())))
    st.session_state["access_audited"]=True
with st.sidebar:
    st.markdown("## 📍 DecMobile");st.caption(f"Signed in: {auth_user['username']} · {auth_user['role']}")
    if st.button("Sign out",use_container_width=True):
        if auth_user["role"]=="employee":
            with conn() as d:current=d.execute("SELECT sharing FROM presence WHERE employee_id=?",(auth_user["employee_id"],)).fetchone()
        else:current=None
        if current and current["sharing"]:st.warning("Stop location sharing before signing out.")
        else:
            with conn() as d:d.execute("INSERT INTO access_audit(username,action,recorded_at) VALUES(?,?,?)",(auth_user["username"],"logout",iso(now())))
            st.session_state.pop("authenticated_user",None);st.session_state.pop("access_audited",None);st.rerun()
    page="Manager dashboard" if auth_user["role"]=="manager" else "Employee sharing"
    if auth_user["role"]=="employee":
        employee_id=auth_user["employee_id"];employee_name=dict(TEAM)[employee_id]
        st.caption(f"Assigned profile: {employee_name}")
if auth_user["role"]=="manager":
    st.markdown('<div class="eyebrow">FIELD TEAM · LIVE TRACKING</div><h1>Every route, every session</h1><p class="subtle">Different employee colors mark each movement trail; session hours and offline time are logged below.</p>',unsafe_allow_html=True)
    live_dashboard()
else:
    st.markdown('<div class="eyebrow">EMPLOYEE · LOCATION SHARING</div><h1>Start a location session</h1><p class="subtle">Reports are saved from Start sharing until Stop sharing.</p>',unsafe_allow_html=True)
    st.markdown('<div class="hero"><b>Your location is private until you choose to share.</b><br><span class="subtle">When active, your assigned manager can view your current location and route history. Use Stop sharing to end the session. Offline points queue on this device until reconnection.</span></div>',unsafe_allow_html=True)
    st.markdown(f"**Profile:** {employee_name} · {employee_id}")
    consent=st.checkbox("I understand and consent to sharing my live location with the authorized manager while I keep sharing active.")
    if consent:
        with conn() as d:prior=d.execute("SELECT client_id FROM presence WHERE employee_id=?",(employee_id,)).fetchone()
        tracker=components.declare_component("decmobile_location_tracker",path=str(ROOT/"components"/"location_tracker"))
        payload=tracker(employee_id=employee_id,employee_name=employee_name,ack_seq=ack_seq(employee_id,prior["client_id"] if prior else None),key=f"decmobile-tracker-{employee_id}",default=None)
        save_update(employee_id,payload)
        trip_notice=st.session_state.pop("trip_notice",None)
        if trip_notice:st.success(trip_notice)
        st.subheader("My trip sheet")
        sheet,stops=get_employee_trip_sheet(employee_id)
        if not sheet:
            st.info("No trip sheet is assigned to you for today. Ask your manager to assign one.")
            st.caption("You can still record a customer visit below if your manager has not assigned a trip sheet.")
            visit_name=st.text_input("Customer or service location name (optional)",max_chars=120,placeholder="Enter a customer or service location")
            if st.button("REACHED",type="primary",use_container_width=True,key=f"unplanned-reached-{employee_id}"):
                ok,message=employee_reached(employee_id,employee_name,visit_name)
                (st.success if ok else st.error)(message)
        else:
            st.caption(f"Trip sheet for {sheet['service_date']} · {sheet['status'].replace('_',' ').title()}")
            st.dataframe([{"Stop":stop["stop_order"],"Customer":stop["customer_name"],
              "Status":stop["status"].replace("_"," ").title(),
              "Reached at":dt(stop["reached_at"]).astimezone().strftime("%H:%M:%S") if stop["reached_at"] else "—",
              "Done job at":dt(stop["done_at"]).astimezone().strftime("%H:%M:%S") if stop["done_at"] else "—"} for stop in stops],hide_index=True,use_container_width=True)
            current_index=next((i for i,stop in enumerate(stops) if stop["status"]!="done"),None)
            if current_index is None:
                st.success("All assigned customer jobs are done.")
            else:
                stop=stops[current_index]
                st.markdown(f"### Stop {stop['stop_order']} · {stop['customer_name']}")
                st.caption(f"Destination: {stop['latitude']:.6f}, {stop['longitude']:.6f}")
                nav_url=f"https://www.google.com/maps/dir/?api=1&destination={stop['latitude']:.6f}%2C{stop['longitude']:.6f}"
                st.link_button("Navigate in Google Maps",nav_url,use_container_width=True)
                if stop["status"]=="planned":
                    previous=stops[current_index-1] if current_index else None
                    origin_label=previous["customer_name"] if previous else "Factory"
                    origin_visit_id=previous.get("visit_id") if previous else None
                    if st.button("START TRIP",use_container_width=True,key=f"sheet-start-{stop['stop_id']}"):
                        ok,message=employee_start_trip(employee_id,origin_label,origin_visit_id)
                        (st.success if ok else st.error)(message)
                    if st.button("REACHED",type="primary",use_container_width=True,key=f"sheet-reached-{stop['stop_id']}"):
                        ok,message=employee_reached(employee_id,employee_name,stop["customer_name"],stop["stop_id"])
                        if ok:st.session_state["trip_notice"]=message;st.rerun()
                        else:st.error(message)
                elif stop["status"]=="reached":
                    reached=dt(stop["reached_at"])
                    st.success(f"REACHED saved at {reached.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z') if reached else 'recorded time'}. Mark the service complete when finished.")
                    if st.button("DONE JOB",type="primary",use_container_width=True,key=f"sheet-done-{stop['stop_id']}"):
                        ok,message=employee_done_job(employee_id,stop["stop_id"])
                        if ok:st.session_state["trip_notice"]=message;st.rerun()
                        else:st.error(message)
        st.caption("Keep this page open for reliable updates. Browser tracking may pause if the phone locks or suspends this tab.")
    else:st.info("Location access is not requested until you check consent and press Start sharing.")
st.divider();st.caption("Employee GPS is shared only during an active, consented session. History is stored in the local SQLite database on this server.")



