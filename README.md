# DecMobile field-service tracker

Streamlit app for **five consent-based employee location sessions** with a manager dashboard, live status, route history, stop duration, offline intervals, street/satellite maps, and CSV export. It uses real positions provided by each employee's phone browser. It does not generate simulated trips.

Employees do not need customer coordinates entered in advance. They may type a customer or service-location name and press **REACHED**; the app saves their latest fresh GPS fix as the visit endpoint and creates the corresponding customer location record automatically. If the name is blank, the app labels the endpoint with the employee and arrival time. The manager sees the endpoint marker on the map and its coordinates, time, and GPS accuracy in the report, then can confirm or reject the arrival. Existing manager-entered customer geofences remain optional and can also record automatic arrivals. The manager review status, reviewer, and time are retained in the report and CSV.

Managers can assign each engineer one dated trip sheet at a time, with registered customers arranged in visit order. Employees see today's trip sheet, customer coordinates, and a **Navigate in Google Maps** directions link. For every stop, they press **START TRIP** before leaving, **REACHED** upon arrival, and **DONE JOB** when service is complete. The report records trip start, travel duration, reached time, service duration, done-job time, coordinates, and manager confirmation. The manager can replace an unstarted sheet for that date; once the engineer starts work, the sheet is locked so its job records stay intact.

Managers can permanently delete a customer with no visit or trip-sheet history from **Register and manage customer locations → Manage customers → Delete customer record**. The manager must type the customer's name to unlock deletion. A customer referenced by visit or trip-sheet history cannot be deleted; uncheck **Monitor this customer** to archive it while retaining history.

Managers can clear test arrival records from the **Clear test REACHED data** section below the customer arrival report. This removes arrival records and employee-created endpoint points while preserving GPS travel history, employee accounts, and manager-registered customer sites. The manager must type the confirmation phrase before the delete button is enabled.

## Compare with the previous apps

- `demo1/smart_travel_tracker`: rich analytics and adaptive tracking examples, but its routes and readings are explicitly synthetic. Useful as a feature reference, not a source of real employee location data.
- `demo1/app2.py`: working opt-in employee sharing with manager/employee accounts, SQLite event storage, device-side offline queue, sessions, stay estimates, and access audit. DecMobile builds on this real-location design and adds a five-second sampling target, employee and date filters, status-colored markers, a satellite layer, point exports, and editable staff display names.
- Previous prototypes' core phone limitation remains: browsers may pause geolocation when locked or backgrounded. For dependable background service and direct control over GPS/cell positioning, use a native Android/iOS app.

## Setup

Use Python 3.11 or later. From this folder:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
```

Create one manager account and five employee accounts. Generate a password hash for each account:

```powershell
py create_auth_user.py
```

For the manager, enter role `manager` and leave Employee ID blank. For the employee accounts use role `employee` and IDs `E01` through `E05`. Add each printed stanza to `decmobile/.streamlit/secrets.toml`; create the `.streamlit` directory first. Add `display_name = "Employee's Name"` within each employee stanza. Keep this secrets file private.

Start the server:

```powershell
streamlit run app.py
```

The SQLite database is created at `data/decmobile.sqlite3`. The manager can also change display names from the dashboard. Give each employee their own account and phone link. The manager URL and employee URLs point to the same app; their account role opens the correct view.

## Employee workflow

1. Employee signs into their assigned account on their phone over HTTPS once for the work session.
2. They review consent, opt in, tap **Start sharing**, and grant location permission. Keep this sharing session active across the workday; starting or ending individual trips does not require restarting location sharing.
3. While the page stays open, the phone browser requests a location fix about every five seconds and reports it to the server.
4. The manager assigns a dated trip sheet with customer stops in visit order. At the factory or previous service location, tap **START TRIP**. Use **Navigate in Google Maps** for the current stop, then tap **REACHED** upon arrival and **DONE JOB** when service is complete. Repeat for each stop.
5. The manager sees engineer status, trip/service elapsed time, each trip's start and REACHED times, done-job times, duration, and coordinates. The employee taps **Stop sharing** only when their workday tracking session is finished.

This is still browser-based tracking: phone browsers can pause location collection when the screen locks, the tab is suspended, the browser is closed, or the operating system restricts it. A manager dashboard can show the last saved status but cannot keep collecting phone GPS while the employee's browser is paused. Reliable locked-screen/background tracking requires a native Android/iOS app with background-location permission and an appropriate deployment; the Streamlit web app alone cannot guarantee it. The employee should sign in and start sharing once, then leave the session available during the workday; trip changes only need the **START TRIP** and **REACHED** actions.

Use HTTPS for phone access. Browser location APIs are blocked on ordinary HTTP connections except localhost. Location collection begins only when the employee opts in and starts sharing.

## Movement and network rules

- Green markers mean movement detected; orange means stationary at the current sampling resolution; red means no recent connection; gray means sharing is paused.
- Movement speed is estimated from consecutive coordinates because browser geolocation does not reliably provide speed on every phone. GPS drift can misclassify small movements.
- The app asks the browser for low-power location while stationary and higher accuracy after movement. Browser APIs do not expose a reliable satellite signal metric or guarantee a switch to cell-tower positioning. This is a best-effort request to the phone's location provider, not direct hardware control.
- Customer arrival alerts are in the manager dashboard while it is open; this version does not send email, SMS, or push notifications. Arrival time is taken from the phone's location report. The configured radius and reported GPS accuracy affect whether an arrival can be recognized reliably.
- Offline location events are queued in the phone browser and synced when connectivity returns. The manager shows device network events when available; without one, a missing server heartbeat marks offline after 30 seconds and is labeled an estimate.
- Time at a location is estimated from reported points within 140 metres and a 10-minute gap. It does not prove that a person stayed there during missing samples.
- Map layers use OpenStreetMap street tiles and Esri satellite imagery. The map popup and status table link to Google Maps for a coordinate. Map tiles need internet access.

## Data and privacy

Location and account audit events are stored in local SQLite. Configure employee notice and consent, authorized access, retention/deletion, secure backups, HTTPS, and a protected deployment before operational use. The starter app has authentication and role separation but is not a complete production security review. Do not expose the Streamlit server directly to the public internet.
