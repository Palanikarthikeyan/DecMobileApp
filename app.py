from __future__ import annotations
import math, sqlite3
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
    db=sqlite3.connect(DB,timeout=10); db.row_factory=sqlite3.Row; return db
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

def draw_map(points, team, style="Street"):
    if not points and not any(x["latitude"] is not None for x in team):
        st.info("No real location reports yet. Employees must sign in and start a sharing session on their phones.");return
    import folium
    from streamlit_folium import st_folium
    latest={x["employee_id"]:x for x in team if x["latitude"] is not None}
    centers=[[x["latitude"],x["longitude"]] for x in latest.values()]
    if not centers and points:centers=[[points[-1]["latitude"],points[-1]["longitude"]]]
    if style=="Satellite imagery":
        fmap=folium.Map(location=centers[0],zoom_start=12,tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",attr="Tiles © Esri",control_scale=True)
    else:
        fmap=folium.Map(location=centers[0],zoom_start=12,tiles="OpenStreetMap",control_scale=True)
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


def manager():
    reconcile();team=team_data()
    st.markdown('<div class="hero"><span class="eyebrow">FIELD SERVICE · LIVE TEAM VIEW</span><h2>Employee locations and travel history</h2><span class="subtle">Only consented sharing sessions create location reports. Latest status refreshes every five seconds.</span></div>',unsafe_allow_html=True)
    with conn() as d:count=d.execute("SELECT COUNT(*) n FROM tracking_events WHERE event_type='location'").fetchone()["n"]
    a,b,c,d=st.columns(4);a.metric("Employees",len(team));b.metric("Sharing now",f"{sum(x['sharing_now'] for x in team)} / {len(team)}");c.metric("Moving",sum(x["travel_state"]=="Moving" for x in team));d.metric("Recorded points",f"{count:,}")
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
    selected=st.multiselect("Employees on map and history",[x["employee_id"] for x in team],default=[x["employee_id"] for x in team],format_func=lambda k:next((x["name"] for x in team if x["employee_id"]==k),k))
    period=st.selectbox("Travel history range",["Last 24 hours","Last 7 days","Choose dates","All recorded history"])
    cutoff=None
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
    st.subheader("Team map")
    route_legend='<div class="legend">'+"".join(f'<span class="legend-item"><i class="legend-dot" style="background:#{COLORS.get(e,(84,120,112))[0]:02x}{COLORS.get(e,(84,120,112))[1]:02x}{COLORS.get(e,(84,120,112))[2]:02x}"></i>{name}</span>' for e,name in TEAM if e in selected)+'</div>'
    status_legend='<div class="legend"><span class="legend-item"><i class="legend-dot" style="background:#15966b"></i>Moving</span><span class="legend-item"><i class="legend-dot" style="background:#e28a2b"></i>Stationary</span><span class="legend-item"><i class="legend-dot" style="background:#d4474f"></i>Offline</span><span class="legend-item"><i class="legend-dot" style="background:#7b8794"></i>Paused or stale</span></div>'
    st.markdown(route_legend+status_legend,unsafe_allow_html=True)
    map_team=[x for x in team if x["employee_id"] in selected]
    draw_map(points,map_team,style)
    st.subheader("Employee status")
    rows=[]
    for x in team:
        seen,loc=dt(x["last_seen"]),dt(x["location_at"])
        rows.append({"Employee":x["name"],"Travel state":x["travel_state"],"Speed (km/h)":round(x["speed_kmh"],1),"Latest location":f"{x['latitude']:.6f}, {x['longitude']:.6f}" if x["latitude"] is not None else "—","Open map":f"https://www.google.com/maps?q={x['latitude']},{x['longitude']}" if x["latitude"] is not None else "—","Location time":loc.astimezone().strftime("%b %d %H:%M:%S") if loc else "—","Last app contact":seen.astimezone().strftime("%H:%M:%S") if seen else "—"})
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
        st.caption("Keep this page open for reliable updates. Browser tracking may pause if the phone locks or suspends this tab.")
    else:st.info("Location access is not requested until you check consent and press Start sharing.")
st.divider();st.caption("Employee GPS is shared only during an active, consented session. History is stored in the local SQLite database on this server.")



