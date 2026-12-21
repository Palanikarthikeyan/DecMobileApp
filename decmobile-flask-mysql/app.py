from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import desc
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utc_aware(value: datetime | None) -> datetime | None:
    """MySQL DATETIME has no timezone field; application values are always UTC."""
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    display_name = db.Column(db.String(120), nullable=False)
    role = db.Column(db.String(16), nullable=False, default="employee")
    password_hash = db.Column(db.String(256), nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    presence = db.relationship("Presence", back_populates="user", uselist=False, cascade="all, delete-orphan")


class Presence(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True)
    sharing = db.Column(db.Boolean, nullable=False, default=False)
    online = db.Column(db.Boolean, nullable=False, default=False)
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    accuracy_m = db.Column(db.Float)
    location_at = db.Column(db.DateTime(timezone=True))
    last_seen = db.Column(db.DateTime(timezone=True))
    user = db.relationship("User", back_populates="presence")


class LocationPing(db.Model):
    id = db.Column(db.BigInteger, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    accuracy_m = db.Column(db.Float)
    recorded_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    received_at = db.Column(db.DateTime(timezone=True), nullable=False)


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.getenv("FLASK_SECRET_KEY", ""),
        SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL", "mysql+pymysql://decmobile:local-dev-change-this@127.0.0.1:3306/decmobile?charset=utf8mb4"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True, "pool_recycle": 280},
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "0") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        EMPLOYEE_UPDATE_SECONDS=int(os.getenv("EMPLOYEE_UPDATE_SECONDS", "5")),
        MANAGER_REFRESH_SECONDS=int(os.getenv("MANAGER_REFRESH_SECONDS", "15")),
        LOCATION_STALE_SECONDS=int(os.getenv("LOCATION_STALE_SECONDS", "45")),
    )
    if test_config:
        app.config.update(test_config)
    if not app.config.get("SECRET_KEY"):
        raise RuntimeError("Set FLASK_SECRET_KEY in the environment before starting Flask.")
    db.init_app(app)

    def current_user() -> User | None:
        uid = session.get("user_id")
        return db.session.get(User, uid) if uid else None

    def role_required(role: str):
        def decorate(fn):
            @wraps(fn)
            def wrapped(*args, **kwargs):
                user = current_user()
                if user is None or not user.active:
                    session.clear()
                    return redirect(url_for("login"))
                if user.role != role:
                    abort(403)
                return fn(*args, **kwargs)
            return wrapped
        return decorate

    @app.get("/")
    def home():
        user = current_user()
        if not user:
            return redirect(url_for("login"))
        return redirect(url_for("manager" if user.role == "manager" else "employee"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = request.form.get("username", "").strip().casefold()
            password = request.form.get("password", "")
            user = User.query.filter(db.func.lower(User.username) == username, User.active.is_(True)).first()
            if user and check_password_hash(user.password_hash, password):
                session.clear()
                session.permanent = True
                session["user_id"] = user.id
                return redirect(url_for("manager" if user.role == "manager" else "employee"))
            flash("Username or password is incorrect.", "error")
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        user = current_user()
        if user and user.role == "employee" and user.presence:
            user.presence.sharing = False
            user.presence.online = False
            user.presence.last_seen = utcnow()
            db.session.commit()
        session.clear()
        return redirect(url_for("login"))

    @app.get("/manager")
    @role_required("manager")
    def manager():
        employees = User.query.filter_by(role="employee", active=True).order_by(User.display_name).all()
        return render_template("manager.html", employees=employees,
                               refresh_seconds=app.config["MANAGER_REFRESH_SECONDS"],
                               stale_seconds=app.config["LOCATION_STALE_SECONDS"])

    def status_rows() -> list[dict]:
        t = utcnow()
        cutoff = t - timedelta(seconds=app.config["LOCATION_STALE_SECONDS"])
        employees = User.query.filter_by(role="employee", active=True).order_by(User.display_name).all()
        result = []
        for employee in employees:
            p = employee.presence
            last_seen = utc_aware(p.last_seen) if p else None
            location_at = utc_aware(p.location_at) if p else None
            current = bool(p and p.sharing and p.online and last_seen and last_seen >= cutoff and location_at and location_at >= cutoff)
            result.append({
                "id": employee.id,
                "name": employee.display_name,
                "status": "Offline" if not current else "Live location",
                "sharing": bool(p and p.sharing),
                "latitude": p.latitude if p else None,
                "longitude": p.longitude if p else None,
                "accuracy_m": p.accuracy_m if p else None,
                "location_at": location_at.isoformat() if location_at else None,
                "last_seen": last_seen.isoformat() if last_seen else None,
                "map_url": f"https://www.google.com/maps?q={p.latitude:.7f},{p.longitude:.7f}" if p and p.latitude is not None else None,
            })
        return result

    @app.get("/api/team")
    @role_required("manager")
    def team_api():
        return jsonify({"employees": status_rows(), "server_time": utcnow().isoformat()})

    @app.get("/api/history/<int:user_id>")
    @role_required("manager")
    def history_api(user_id: int):
        employee = db.session.get(User, user_id)
        if employee is None or employee.role != "employee":
            abort(404)
        rows = LocationPing.query.filter_by(user_id=user_id).order_by(desc(LocationPing.recorded_at)).limit(500).all()
        return jsonify([{"lat": x.latitude, "lng": x.longitude, "at": x.recorded_at.isoformat()} for x in reversed(rows)])

    @app.get("/employee")
    @role_required("employee")
    def employee():
        user = current_user()
        if user.presence is None:
            user.presence = Presence()
            db.session.commit()
        return render_template("employee.html", employee=user,
                               update_seconds=app.config["EMPLOYEE_UPDATE_SECONDS"])

    @app.post("/api/employee/location")
    @role_required("employee")
    def location_update():
        user = current_user()
        data = request.get_json(silent=True) or {}
        action = data.get("action")
        if action not in {"start", "ping", "stop"}:
            return jsonify(error="Unknown tracking action."), 400
        if user.presence is None:
            user.presence = Presence()
        presence = user.presence
        t = utcnow()
        if action == "stop":
            presence.sharing = False
            presence.online = False
            presence.last_seen = t
            db.session.commit()
            return jsonify(ok=True, message="Location sharing stopped.")
        if action == "start":
            if not data.get("consent"):
                return jsonify(error="Location sharing consent is required."), 400
            presence.sharing = True
        if not presence.sharing:
            return jsonify(error="Start sharing and consent before sending locations."), 409
        presence.online = True
        presence.last_seen = t
        lat, lon = data.get("latitude"), data.get("longitude")
        if lat is not None and lon is not None:
            try:
                lat, lon = float(lat), float(lon)
                accuracy = float(data.get("accuracy_m", 0) or 0)
            except (TypeError, ValueError):
                return jsonify(error="Invalid coordinates."), 400
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return jsonify(error="Coordinates are outside the valid range."), 400
            presence.latitude, presence.longitude = lat, lon
            presence.accuracy_m = max(0, accuracy)
            presence.location_at = t
            db.session.add(LocationPing(user_id=user.id, latitude=lat, longitude=lon,
                                        accuracy_m=presence.accuracy_m, recorded_at=t, received_at=t))
        db.session.commit()
        return jsonify(ok=True, server_time=t.isoformat())

    @app.cli.command("init-db")
    def init_db_command():
        """Create the tables in the configured MySQL database."""
        db.create_all()
        print("Database tables are ready.")

    @app.cli.command("create-manager")
    def create_manager_command():
        import getpass
        username = input("Manager username: ").strip()
        display_name = input("Manager display name: ").strip() or "Manager"
        password = getpass.getpass("Manager password: ")
        if len(password) < 12:
            raise SystemExit("Use a password with at least 12 characters.")
        if User.query.filter_by(username=username).first():
            raise SystemExit("That username already exists.")
        db.session.add(User(username=username, display_name=display_name, role="manager",
                            password_hash=generate_password_hash(password)))
        db.session.commit()
        print("Manager account created.")

    @app.cli.command("create-employee")
    def create_employee_command():
        import getpass
        username = input("Employee login username: ").strip()
        name = input("Employee display name: ").strip()
        password = getpass.getpass("Temporary password (12+ characters): ")
        if len(password) < 12 or not username or not name:
            raise SystemExit("Enter a username and name, and use a password with at least 12 characters.")
        if User.query.filter_by(username=username).first():
            raise SystemExit("That username already exists.")
        user = User(username=username, display_name=name, role="employee", password_hash=generate_password_hash(password), presence=Presence())
        db.session.add(user)
        db.session.commit()
        print("Employee account created.")

    return app


app = create_app()
