# DecMobile Flask + MySQL

A standalone Flask version of DecMobile for five or more field engineers. Managers see an automatically refreshing team map, live/offline status, the last location time, accuracy, and a Google Maps link for each current coordinate. Employees sign in, give consent, and start or stop browser location sharing. Location pings are saved to MySQL and can be viewed as a travel line.

Employee browser tracking requests GPS every 5 seconds while the page remains active. The manager page fetches the team view every 15 seconds. This is browser-based sharing: mobile browsers and operating systems can suspend GPS while a phone is locked or its tab is backgrounded. For guaranteed background tracking, use a native mobile app.

## Requirements

- Python 3.11 or later
- MySQL 8.0+ (MySQL 8.4 recommended)
- For the bundled local setup, Docker Desktop or another Docker Compose compatible runtime

This workspace did not have the MySQL command-line server or Docker executable available when the project was created. The included Compose file starts a local MySQL 8.4 service when Docker Desktop is installed and running. For a native Windows installation, install MySQL Server 8.4 using Oracle's MySQL Installer, then use the `.env` database URL below. The Flask project itself includes the PyMySQL driver; it does not bundle or silently install a database server.

## Local setup on Windows PowerShell

From this folder:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env`. Set a long random `FLASK_SECRET_KEY` and a MySQL password. For example, generate a secret with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Put the generated value into `.env` (do not commit `.env`). If Docker Desktop is available, start MySQL:

```powershell
docker compose up -d mysql
```

Set the local database URL in `.env` to match the compose password:

```text
DATABASE_URL=mysql+pymysql://decmobile:local-dev-change-this@127.0.0.1:3306/decmobile?charset=utf8mb4
```

You can change `MYSQL_PASSWORD` in `.env` for Compose and use the same password in `DATABASE_URL`. Initialize the tables and create accounts:

```powershell
flask --app app init-db
flask --app app create-manager
flask --app app create-employee
flask --app app create-employee
flask --app app create-employee
flask --app app create-employee
flask --app app create-employee
flask --app app run --debug
```

The account commands prompt for names and passwords without putting passwords in shell history. Use a different username for each account. Open `http://127.0.0.1:5000`. The employee can share GPS only when using HTTPS or localhost and after granting browser permission.

## Free-trial deployment with Railway

Railway currently offers a $5 usage grant for the first 30 days on its trial. It also has a $0 Free plan with monthly usage credits; services can sleep when idle and stop if the included credits are exhausted. Its Free plan supports MySQL. Check the current plan limits before sharing the live app with a customer. See [Railway Free plan](https://docs.railway.com/pricing/free-plan).

1. In Railway, create a project and choose **Deploy from GitHub Repo**. Connect `Palanikarthikeyan/DecMobileApp`.
2. Open the new Flask service settings and set its **Root Directory** to `/decmobile-flask-mysql`.
3. Add a MySQL service to the same Railway project using **New → Database → MySQL**. Railway exposes `MYSQL_URL` for service-to-service connections.
4. In the Flask service variables, set `DATABASE_URL` to `${{MySQL.MYSQL_URL}}` (use the exact MySQL service name if Railway calls it something else). Set `FLASK_SECRET_KEY` to a newly generated random value, and set `COOKIE_SECURE=1`.
5. Set the service start command to `gunicorn --workers 2 --threads 4 --timeout 60 app:app`. The included `Procfile` contains the same command.
6. Deploy, then open the Flask service's deployment shell and run `flask --app app init-db` once. Run `flask --app app create-manager` once, then run `flask --app app create-employee` five times. Use unique usernames and strong passwords.
7. Under service networking, generate a public HTTPS domain. Give employees the same URL and their own credentials. Managers sign in at the same URL and see the manager dashboard.

Railway's MySQL service is private to its project by default; the Flask service can connect through Railway's internal variables. See [Railway's MySQL connection guide](https://docs.railway.com/databases/mysql), [GitHub deployment guide](https://docs.railway.com/quick-start), and [start command guide](https://docs.railway.com/deployments/start-command).

## General deployment

Deploy both parts: the Flask web service and a **persistent MySQL database**. Do not use SQLite or an ephemeral filesystem for live location history. Set these environment variables in the hosting service's private environment/secrets settings:

- `FLASK_SECRET_KEY`: a unique random value, at least 32 random bytes
- `DATABASE_URL`: `mysql+pymysql://USER:PASSWORD@HOST:3306/DATABASE?charset=utf8mb4`
- `COOKIE_SECURE=1` when the hosted site uses HTTPS
- Optionally `EMPLOYEE_UPDATE_SECONDS=5`, `MANAGER_REFRESH_SECONDS=15`, and `LOCATION_STALE_SECONDS=45`

Use the provider's HTTPS URL for employee phones. Configure a persistent MySQL instance and backups, then run `flask --app app init-db` once against the production database and create the manager and five employee accounts using a one-off shell/console. Keep database credentials and Flask secret out of GitHub. Do not expose MySQL's port publicly unless the provider explicitly requires it; permit connections from the web service only.

## GitHub repository folder

This project is in `decmobile-flask-mysql/` beside the existing Streamlit application. Its `.env` and local database files are ignored by Git. The old Flask folder elsewhere in the workspace is not part of this project.

## Privacy and tracking limits

Collect employee locations only with notice, consent, and authorized manager access. Set a suitable retention and deletion policy before using the app with real staff. A fresh manager page never invents a location: an employee is marked live only when both its heartbeat and GPS location were received within the configured stale interval. Otherwise the latest saved point remains visible with Offline status.
