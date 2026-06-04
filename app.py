import json
import logging
import math
import os
import re
import shutil
import smtplib
import uuid
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

try:
    from dotenv import load_dotenv
except Exception:
    load_dotenv = None

try:
    import redis
except Exception:
    redis = None

try:
    from flask_socketio import SocketIO
except Exception:
    SocketIO = None

try:
    from apscheduler.schedulers.background import BackgroundScheduler
except Exception:
    BackgroundScheduler = None

try:
    import boto3
except Exception:
    boto3 = None


def env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def ensure_runtime_directories():
    Path("logs").mkdir(parents=True, exist_ok=True)
    Path("queue").mkdir(parents=True, exist_ok=True)


ensure_runtime_directories()
if load_dotenv is not None:
    load_dotenv()

LOG_FILE = os.getenv("APP_LOG_FILE", "logs/app.log")
LOGGING_KWARGS = {
    "filename": LOG_FILE,
    "level": logging.INFO,
    "format": "%(asctime)s - %(levelname)s - %(message)s",
}
try:
    logging.basicConfig(encoding="utf-8", **LOGGING_KWARGS)
except (TypeError, ValueError):
    # Python < 3.9 does not support basicConfig(encoding=...)
    logging.basicConfig(**LOGGING_KWARGS)

APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
IS_PRODUCTION = APP_ENV == "production"
DEFAULT_SECRET_KEY = "foodbridge-secret-key-change-in-production"
BASE_DIR = Path(__file__).resolve().parent
SHOW_DEBUG_BADGE = env_bool("UI_DEBUG_BADGE", default=not IS_PRODUCTION)
SESSION_TIMEOUT_SECONDS = int(os.getenv("SESSION_TIMEOUT_SECONDS", "600"))
EXPIRY_CLEAN_INTERVAL_MINUTES = int(os.getenv("EXPIRY_CLEAN_INTERVAL_MINUTES", "5"))
ENABLE_EXPIRY_SCHEDULER = env_bool("ENABLE_EXPIRY_SCHEDULER", default=True)
INSTANCE_ID = (os.getenv("INSTANCE_ID") or os.getenv("HOSTNAME") or "local").strip() or "local"
UPLOAD_DIR = os.getenv("PROFILE_UPLOAD_DIR", "uploads/profiles").replace("\\", "/").strip("/")
ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")
REQUIRE_LOCATION = env_bool("REQUIRE_LOCATION", default=True)
ALLOW_INSECURE_LOCATION_BYPASS = env_bool("ALLOW_INSECURE_LOCATION_BYPASS", default=True)
TRUST_PROXY_HEADERS = env_bool("TRUST_PROXY_HEADERS", default=False)
SESSION_COOKIE_SECURE_SET = os.getenv("SESSION_COOKIE_SECURE") is not None
REMEMBER_COOKIE_SECURE_SET = os.getenv("REMEMBER_COOKIE_SECURE") is not None

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", DEFAULT_SECRET_KEY)
if IS_PRODUCTION and app.secret_key == DEFAULT_SECRET_KEY:
    raise RuntimeError("FLASK_SECRET_KEY must be set to a strong value when APP_ENV=production.")

database_uri = os.getenv("DATABASE_URL", "").strip()
if database_uri.startswith("SQLITE_DB_FILE="):
    sqlite_hint = database_uri.split("=", 1)[1].strip()
    if sqlite_hint:
        os.environ["SQLITE_DB_FILE"] = sqlite_hint
    logging.warning(
        "DATABASE_URL appears misconfigured as SQLITE_DB_FILE. Falling back to SQLITE_DB_FILE=%s",
        os.environ.get("SQLITE_DB_FILE", ""),
    )
    database_uri = ""
if database_uri.startswith("mysql://"):
    database_uri = database_uri.replace("mysql://", "mysql+pymysql://", 1)
if not database_uri:
    if IS_PRODUCTION:
        raise RuntimeError("DATABASE_URL is required when APP_ENV=production.")
    sqlite_db_file = os.getenv("SQLITE_DB_FILE", str(BASE_DIR / "foodbridge.db")).strip()
    sqlite_db_path = Path(sqlite_db_file).expanduser()
    if not sqlite_db_path.is_absolute():
        sqlite_db_path = (BASE_DIR / sqlite_db_path).resolve()

    # One-time migration helper: if old instance DB exists, seed the canonical DB path.
    legacy_instance_db = BASE_DIR / "instance" / "foodbridge.db"
    if not sqlite_db_path.exists() and legacy_instance_db.exists():
        try:
            sqlite_db_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(legacy_instance_db), str(sqlite_db_path))
            logging.info("Seeded SQLite DB from legacy instance path: %s -> %s", legacy_instance_db, sqlite_db_path)
        except Exception as exc:
            logging.warning("Could not seed SQLite DB from legacy path: %s", exc)

    database_uri = f"sqlite:///{sqlite_db_path.as_posix()}"
if IS_PRODUCTION and database_uri.startswith("sqlite"):
    raise RuntimeError("SQLite is not allowed when APP_ENV=production. Use Amazon RDS MySQL.")

app.config["SQLALCHEMY_DATABASE_URI"] = database_uri
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True, "pool_recycle": 300}
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")
app.config["SESSION_COOKIE_SECURE"] = env_bool("SESSION_COOKIE_SECURE", default=IS_PRODUCTION)
app.config["REMEMBER_COOKIE_SECURE"] = env_bool("REMEMBER_COOKIE_SECURE", default=IS_PRODUCTION)
app.config["REMEMBER_COOKIE_HTTPONLY"] = True
app.config["PREFERRED_URL_SCHEME"] = "https" if IS_PRODUCTION else "http"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(seconds=SESSION_TIMEOUT_SECONDS)
app.config["SESSION_REFRESH_EACH_REQUEST"] = True
app.permanent_session_lifetime = timedelta(seconds=SESSION_TIMEOUT_SECONDS)
logging.info("Database URI initialized: %s", app.config["SQLALCHEMY_DATABASE_URI"])

EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USER = os.getenv("EMAIL_USER", "")
EMAIL_PASS = os.getenv("EMAIL_PASS", "")
AWS_SNS_TOPIC_ARN = os.getenv("AWS_SNS_TOPIC_ARN", "").strip()
USE_S3_PROFILE_UPLOADS = env_bool("USE_S3_PROFILE_UPLOADS", default=False)
USE_S3_PRESIGNED_URLS = env_bool("USE_S3_PRESIGNED_URLS", default=True)
S3_PRESIGNED_EXPIRES_SECONDS = int(os.getenv("S3_PRESIGNED_EXPIRES_SECONDS", "600"))
AWS_REGION = os.getenv("AWS_REGION", "").strip()
S3_BUCKET = os.getenv("S3_BUCKET", "").strip()
S3_PROFILE_PREFIX = os.getenv("S3_PROFILE_PREFIX", "profiles").strip().strip("/")
S3_PUBLIC_BASE_URL = os.getenv("S3_PUBLIC_BASE_URL", "").strip().rstrip("/")
MATCH_RADIUS_KM = float(os.getenv("MATCH_RADIUS_KM", "10"))
REDIS_HOST = os.getenv("REDIS_HOST", "localhost").strip()
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_DB = int(os.getenv("REDIS_DB", "0"))
REDIS_TASK_QUEUE = os.getenv("REDIS_TASK_QUEUE", "task_queue").strip() or "task_queue"

scheduler = None
db = SQLAlchemy(app)
socketio = SocketIO(app, async_mode="threading", cors_allowed_origins="*") if SocketIO is not None else None
if socketio is None:
    logging.info("Flask-SocketIO not available; realtime events are disabled.")


def init_redis_client():
    if redis is None:
        logging.warning("redis package is not installed. Queue operations are disabled.")
        return None
    try:
        client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=True)
        client.ping()
        logging.info("Connected to Redis at %s:%s (db=%s)", REDIS_HOST, REDIS_PORT, REDIS_DB)
        return client
    except Exception as exc:
        logging.warning("Redis unavailable at %s:%s (db=%s): %s", REDIS_HOST, REDIS_PORT, REDIS_DB, exc)
        return None


r = init_redis_client()


def init_s3_client():
    if not USE_S3_PROFILE_UPLOADS:
        return None
    if boto3 is None:
        logging.warning("USE_S3_PROFILE_UPLOADS is enabled but boto3 is unavailable.")
        return None
    if not S3_BUCKET:
        logging.warning("USE_S3_PROFILE_UPLOADS is enabled but S3_BUCKET is empty.")
        return None
    try:
        kwargs = {"region_name": AWS_REGION} if AWS_REGION else {}
        client = boto3.client("s3", **kwargs)
        logging.info("S3 profile upload mode enabled. bucket=%s region=%s", S3_BUCKET, AWS_REGION or "default")
        return client
    except Exception as exc:
        logging.warning("Could not initialize S3 client: %s", exc)
        return None


s3_client = init_s3_client()


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    organization_name = db.Column(db.String(150), unique=True, nullable=False)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    mobile_number = db.Column(db.String(20), nullable=True)
    profile_image = db.Column(db.String(255), nullable=True)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    location_text = db.Column(db.String(255), nullable=True)
    user_type = db.Column(db.String(10), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    donations = db.relationship(
        "Donation",
        foreign_keys="Donation.donor_id",
        back_populates="donor",
        lazy=True,
        cascade="all, delete-orphan",
    )
    collected_donations = db.relationship(
        "Donation",
        foreign_keys="Donation.collected_by",
        back_populates="collector",
        lazy=True,
    )


class Donation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    donor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    food_type = db.Column(db.String(150), nullable=False)
    quantity = db.Column(db.String(100), nullable=False)
    expiry_time = db.Column(db.String(100), nullable=False)
    expiry_at = db.Column(db.DateTime, nullable=True, index=True)
    pickup_location = db.Column(db.String(255), nullable=False)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    status = db.Column(db.String(20), default="available")
    collected_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    donor = db.relationship("User", foreign_keys=[donor_id], back_populates="donations")
    collector = db.relationship("User", foreign_keys=[collected_by], back_populates="collected_donations")


def ensure_upload_directories():
    (Path(app.static_folder) / UPLOAD_DIR).mkdir(parents=True, exist_ok=True)


def ensure_schema_updates():
    inspector = inspect(db.engine)
    user_columns = {col["name"] for col in inspector.get_columns("user")}
    donation_columns = {col["name"] for col in inspector.get_columns("donation")}

    with db.engine.begin() as connection:
        if "mobile_number" not in user_columns:
            connection.execute(text("ALTER TABLE user ADD COLUMN mobile_number VARCHAR(20)"))
        if "profile_image" not in user_columns:
            connection.execute(text("ALTER TABLE user ADD COLUMN profile_image VARCHAR(255)"))
        if "expiry_at" not in donation_columns:
            connection.execute(text("ALTER TABLE donation ADD COLUMN expiry_at DATETIME"))


def parse_timestamp(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def update_activity_timestamp(key):
    session[key] = datetime.utcnow().isoformat()
    session.modified = True


def user_has_location(user):
    return user is not None and user.latitude is not None and user.longitude is not None


def normalize_next_url(next_url):
    if not next_url:
        return url_for("dashboard")
    if next_url.startswith("http://") or next_url.startswith("https://"):
        return url_for("dashboard")
    return next_url


def is_request_https():
    if TRUST_PROXY_HEADERS:
        forwarded_proto = (request.headers.get("X-Forwarded-Proto") or "").strip().lower()
        if forwarded_proto:
            return forwarded_proto.split(",")[0].strip() == "https"
    return request.is_secure


def location_enforcement_active():
    if not REQUIRE_LOCATION:
        return False
    if ALLOW_INSECURE_LOCATION_BYPASS and not is_request_https():
        return False
    return True


def admin_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("admin_logged_in"):
            flash("Admin login required.", "danger")
            return redirect(url_for("admin_login"))
        return view_func(*args, **kwargs)

    return wrapped


def parse_expiry_value(raw_value):
    if not raw_value:
        return None
    text_value = str(raw_value).strip()
    if not text_value:
        return None

    formats = [
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d/%m/%Y %H:%M",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(text_value, fmt)
        except ValueError:
            continue

    try:
        parsed = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        pass

    rel = re.match(
        r"^(?P<count>\d+)\s*(?P<unit>hour|hours|hr|hrs|minute|minutes|min|mins|day|days)$",
        text_value.lower(),
    )
    if rel:
        count = int(rel.group("count"))
        unit = rel.group("unit")
        if unit.startswith(("hour", "hr")):
            return datetime.utcnow() + timedelta(hours=count)
        if unit.startswith(("minute", "min")):
            return datetime.utcnow() + timedelta(minutes=count)
        return datetime.utcnow() + timedelta(days=count)
    return None


def format_expiry_for_ui(donation):
    if donation.expiry_at:
        return donation.expiry_at.strftime("%d %b %Y | %H:%M")
    return donation.expiry_time


def google_maps_link(lat, lng, mode="driving"):
    valid_modes = {"driving", "walking", "bicycling", "transit"}
    travel_mode = mode if mode in valid_modes else "driving"
    return f"https://www.google.com/maps/dir/?api=1&destination={lat},{lng}&travelmode={travel_mode}"


def delete_expired_donations():
    with app.app_context():
        now_utc = datetime.utcnow()

        # Backfill missing expiry_at for legacy rows where expiry_time was stored as text.
        legacy_rows = Donation.query.filter(Donation.expiry_at.is_(None)).all()
        legacy_updated = 0
        for row in legacy_rows:
            parsed = parse_expiry_value(row.expiry_time)
            if parsed is not None:
                row.expiry_at = parsed
                legacy_updated += 1
        if legacy_updated:
            db.session.commit()

        expired = Donation.query.filter(Donation.expiry_at.isnot(None), Donation.expiry_at < now_utc).all()
        if not expired:
            return 0
        count = len(expired)
        for item in expired:
            db.session.delete(item)
        db.session.commit()
        app.logger.info("Expiry cleanup removed %s donation(s).", count)
        return count


def start_expiry_scheduler():
    global scheduler
    if scheduler is not None or BackgroundScheduler is None:
        return
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        func=delete_expired_donations,
        trigger="interval",
        minutes=max(1, EXPIRY_CLEAN_INTERVAL_MINUTES),
        id="expiry_cleanup",
        replace_existing=True,
    )
    scheduler.start()
    app.logger.info("APScheduler started. Cleanup interval: %s minute(s).", EXPIRY_CLEAN_INTERVAL_MINUTES)


def haversine_distance_km(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2):
        return None
    radius = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lon / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return radius * c


def is_allowed_profile_extension(filename):
    if "." not in filename:
        return False
    return filename.rsplit(".", 1)[1].lower() in ALLOWED_IMAGE_EXTENSIONS


def make_s3_profile_reference(object_key, bucket_name=None):
    bucket = (bucket_name or S3_BUCKET).strip()
    return f"s3://{bucket}/{object_key}"


def parse_s3_profile_reference(value):
    if not value or not isinstance(value, str) or not value.startswith("s3://"):
        return None, None
    compact = value[5:]
    if "/" not in compact:
        return None, None
    bucket_name, object_key = compact.split("/", 1)
    if not bucket_name or not object_key:
        return None, None
    return bucket_name, object_key


def build_s3_public_url(object_key, bucket_name=None):
    bucket = (bucket_name or S3_BUCKET).strip()
    if not bucket:
        return None
    if S3_PUBLIC_BASE_URL:
        return f"{S3_PUBLIC_BASE_URL}/{object_key}"
    if AWS_REGION and AWS_REGION != "us-east-1":
        return f"https://{bucket}.s3.{AWS_REGION}.amazonaws.com/{object_key}"
    return f"https://{bucket}.s3.amazonaws.com/{object_key}"


def generate_s3_presigned_get_url(bucket_name, object_key):
    if s3_client is None:
        return None
    try:
        expires = max(60, int(S3_PRESIGNED_EXPIRES_SECONDS))
        return s3_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket_name, "Key": object_key},
            ExpiresIn=expires,
        )
    except Exception as exc:
        logging.warning(
            "Could not generate presigned URL for s3://%s/%s: %s",
            bucket_name,
            object_key,
            exc,
        )
        return None


def resolve_profile_image_url(stored_value):
    if not stored_value:
        return None
    if stored_value.startswith("http://") or stored_value.startswith("https://"):
        return stored_value

    bucket_name, object_key = parse_s3_profile_reference(stored_value)
    if bucket_name and object_key:
        if USE_S3_PRESIGNED_URLS:
            signed = generate_s3_presigned_get_url(bucket_name, object_key)
            if signed:
                return signed
            send_alert(f"Presigned URL generation failed for {stored_value}")
        return build_s3_public_url(object_key, bucket_name=bucket_name)

    return url_for("static", filename=stored_value)


def save_profile_image(file_storage, user_id):
    if not file_storage or not file_storage.filename:
        return None
    filename = secure_filename(file_storage.filename)
    if not filename or not is_allowed_profile_extension(filename):
        return None

    extension = filename.rsplit(".", 1)[1].lower()
    generated = f"user_{user_id}_{uuid.uuid4().hex[:12]}.{extension}"
    if s3_client is not None and USE_S3_PROFILE_UPLOADS:
        object_key = f"{S3_PROFILE_PREFIX}/{generated}" if S3_PROFILE_PREFIX else generated
        try:
            content_type = file_storage.mimetype or f"image/{extension}"
            file_storage.stream.seek(0)
            s3_client.upload_fileobj(
                file_storage.stream,
                S3_BUCKET,
                object_key,
                ExtraArgs={"ContentType": content_type},
            )
            logging.info("Profile image uploaded to S3. user_id=%s key=%s", user_id, object_key)
            if USE_S3_PRESIGNED_URLS:
                return make_s3_profile_reference(object_key)
            return build_s3_public_url(object_key)
        except Exception as exc:
            logging.warning("S3 upload failed for user_id=%s key=%s: %s", user_id, object_key, exc)
            send_alert(f"S3 upload failed for profile image. Falling back to local storage for user {user_id}")

    absolute_target = Path(app.static_folder) / UPLOAD_DIR / generated
    file_storage.save(str(absolute_target))
    return f"{UPLOAD_DIR}/{generated}"


def email_enabled():
    return bool(EMAIL_USER and EMAIL_PASS)


def send_email(to_email, subject, html_body):
    if not email_enabled():
        return False
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = EMAIL_USER
        msg["To"] = to_email
        msg.attach(MIMEText(html_body, "html"))
        with smtplib.SMTP(EMAIL_HOST, EMAIL_PORT) as server:
            server.starttls()
            server.login(EMAIL_USER, EMAIL_PASS)
            server.sendmail(EMAIL_USER, to_email, msg.as_string())
        return True
    except Exception as exc:
        app.logger.warning("SMTP send failed for %s: %s", to_email, exc)
        return False


def send_alert(message):
    alert_line = f"[ALERT] {message}"
    print(alert_line)
    logging.warning(alert_line)


def add_to_queue(task):
    payload = json.dumps(task, default=str)
    if r is None:
        logging.warning("Redis queue unavailable. Task dropped: %s", payload)
        return False
    try:
        r.rpush(REDIS_TASK_QUEUE, payload)
        return True
    except Exception as exc:
        logging.warning("Failed to push task to Redis queue '%s': %s", REDIS_TASK_QUEUE, exc)
        return False


def emit_realtime_event(event_name, payload):
    if socketio is None:
        return False
    try:
        socketio.emit(event_name, payload)
        return True
    except Exception as exc:
        logging.warning("SocketIO emit failed for event '%s': %s", event_name, exc)
        return False

def send_sns_message(subject, message):
    if not AWS_SNS_TOPIC_ARN or boto3 is None:
        return False
    try:
        sns_client = boto3.client("sns")
        sns_client.publish(TopicArn=AWS_SNS_TOPIC_ARN, Subject=subject[:100], Message=message)
        return True
    except Exception as exc:
        app.logger.warning("SNS publish failed: %s", exc)
        return False


def send_login_email(user_email, user_name):
    html_body = f"""
    <html><body style='font-family:Arial,sans-serif;background:#0d1117;color:#e6edf3;padding:24px;'>
      <div style='max-width:600px;margin:auto;background:#161b22;border:1px solid #30363d;border-radius:12px;padding:24px;'>
        <h2 style='color:#00d4aa;'>FoodBridge</h2>
        <p>Hello <strong>{user_name}</strong>,</p>
        <p>You have successfully logged into FoodBridge.</p>
        <p style='color:#8b949e;'>FoodBridge Team</p>
      </div>
    </body></html>
    """
    send_email(user_email, "FoodBridge Login Confirmation", html_body)


def get_nearby_ngos(donor_user, radius_km=MATCH_RADIUS_KM):
    ngos = User.query.filter_by(user_type="NGO").all()
    nearby = []
    for ngo in ngos:
        distance_km = haversine_distance_km(donor_user.latitude, donor_user.longitude, ngo.latitude, ngo.longitude)
        if distance_km is None:
            continue
        if distance_km <= radius_km:
            nearby.append({"ngo": ngo, "distance_km": round(distance_km, 2)})
    nearby.sort(key=lambda item: item["distance_km"])
    return nearby


def sort_donations_for_ngo(ngo_user, donations):
    ranked = []
    for donation in donations:
        route_lat = donation.latitude
        route_lng = donation.longitude
        if route_lat is None or route_lng is None:
            donor_user = User.query.get(donation.donor_id)
            if donor_user:
                route_lat = donor_user.latitude
                route_lng = donor_user.longitude
        donation.route_lat = route_lat
        donation.route_lng = route_lng
        donation.display_expiry = format_expiry_for_ui(donation)
        donation.distance_km = None
        if user_has_location(ngo_user):
            distance_km = haversine_distance_km(ngo_user.latitude, ngo_user.longitude, route_lat, route_lng)
            donation.distance_km = round(distance_km, 2) if distance_km is not None else None
        ranked.append(donation)
    ranked.sort(key=lambda d: d.distance_km if d.distance_km is not None else float("inf"))
    return ranked


def notify_ngos_about_donation(donation):
    donor = User.query.get(donation.donor_id)
    ngos = User.query.filter_by(user_type="NGO").all()
    if not ngos or donor is None:
        return

    route_lat = donation.latitude if donation.latitude is not None else donor.latitude
    route_lng = donation.longitude if donation.longitude is not None else donor.longitude
    maps_destination = google_maps_link(route_lat, route_lng, "driving") if route_lat is not None and route_lng is not None else ""
    expiry_label = format_expiry_for_ui(donation)

    plain = (
        f"New donation available\n"
        f"Donor: {donor.organization_name}\n"
        f"Food: {donation.food_type}\n"
        f"Quantity: {donation.quantity}\n"
        f"Expiry: {expiry_label}\n"
        f"Pickup: {donation.pickup_location}\n"
        f"Navigate: {maps_destination if maps_destination else 'Coordinates unavailable'}"
    )
    send_sns_message(f"New Food Donation from {donor.organization_name}", plain)

    html_body = f"""
    <html><body style='font-family:Arial,sans-serif;background:#0d1117;color:#e6edf3;padding:20px;'>
      <div style='max-width:620px;margin:auto;background:#161b22;border:1px solid #30363d;border-radius:12px;padding:20px;'>
        <h2 style='color:#00d4aa;margin-top:0;'>New Food Donation Alert</h2>
        <p><strong>{donor.organization_name}</strong> just listed a donation.</p>
        <p><strong>Food:</strong> {donation.food_type}</p>
        <p><strong>Quantity:</strong> {donation.quantity}</p>
        <p><strong>Expiry:</strong> {expiry_label}</p>
        <p><strong>Pickup:</strong> {donation.pickup_location}</p>
        {f"<p><a href='{maps_destination}' style='color:#00d4aa;'>Open in Google Maps</a></p>" if maps_destination else ""}
      </div>
    </body></html>
    """
    for ngo in ngos:
        send_email(ngo.email, f"New Food Donation from {donor.organization_name}", html_body)


@app.context_processor
def inject_globals():
    return {
        "show_debug_badge": SHOW_DEBUG_BADGE,
        "location_enforcement_enabled": location_enforcement_active(),
    }


@app.before_request
def manage_session_timeout():
    if not SESSION_COOKIE_SECURE_SET:
        app.config["SESSION_COOKIE_SECURE"] = is_request_https()
    if not REMEMBER_COOKIE_SECURE_SET:
        app.config["REMEMBER_COOKIE_SECURE"] = is_request_https()

    now = datetime.utcnow()
    timeout = timedelta(seconds=SESSION_TIMEOUT_SECONDS)

    if session.get("admin_logged_in"):
        admin_last = parse_timestamp(session.get("admin_last_activity"))
        if admin_last and now - admin_last > timeout:
            session.pop("admin_logged_in", None)
            session.pop("admin_last_activity", None)
            flash("Admin session expired. Please log in again.", "info")
            return redirect(url_for("admin_login"))
        session["admin_last_activity"] = now.isoformat()
        session.modified = True
        return None

    if "user_id" in session:
        last = parse_timestamp(session.get("last_activity"))
        if last and now - last > timeout:
            session.clear()
            flash("Session expired due to inactivity.", "info")
            return redirect(url_for("login"))
        update_activity_timestamp("last_activity")
    return None


@app.after_request
def optimize_response(response):
    if request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=86400"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-FoodBridge-Instance", INSTANCE_ID)
    return response


@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    if session.get("admin_logged_in"):
        return redirect(url_for("admin_dashboard"))
    return render_template("home.html", show_debug_badge=SHOW_DEBUG_BADGE)


@app.route("/health")
def health():
    return (
        jsonify(
            {
                "ok": True,
                "instance": INSTANCE_ID,
                "time_utc": datetime.utcnow().isoformat(),
                "queue_connected": r is not None,
            }
        ),
        200,
    )


@app.route("/register", methods=["GET", "POST"])
def register():
    intent = (request.values.get("intent") or "").strip()
    preferred_user_type = (request.values.get("user_type") or "").strip()

    if "user_id" in session:
        if intent == "donate_now" and session.get("user_type") == "Donor":
            return redirect(url_for("dashboard", open_add="1"))
        return redirect(url_for("dashboard"))

    preselected_user_type = "Donor" if intent == "donate_now" else "NGO" if preferred_user_type == "NGO" else "Donor"

    if request.method == "POST":
        org_name = request.form.get("organization_name", "").strip()
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "").strip()
        mobile_number = request.form.get("mobile_number", "").strip()
        location_text = request.form.get("location_text", "").strip()
        user_type = request.form.get("user_type", "")
        lat = request.form.get("latitude")
        lng = request.form.get("longitude")

        if not all([org_name, username, email, password, user_type]):
            flash("All required fields must be filled.", "danger")
            return render_template("register.html", intent=intent, preselected_user_type=preselected_user_type)
        if User.query.filter_by(username=username).first():
            flash("Username already exists.", "danger")
            return render_template("register.html", intent=intent, preselected_user_type=preselected_user_type)
        if User.query.filter_by(organization_name=org_name).first():
            flash("Organization already registered.", "danger")
            return render_template("register.html", intent=intent, preselected_user_type=preselected_user_type)
        if "@" not in email or "." not in email.split("@")[-1]:
            flash("Invalid email format.", "danger")
            return render_template("register.html", intent=intent, preselected_user_type=preselected_user_type)

        new_user = User(
            organization_name=org_name,
            username=username,
            email=email,
            mobile_number=mobile_number or None,
            password_hash=generate_password_hash(password),
            location_text=location_text,
            latitude=float(lat) if lat else None,
            longitude=float(lng) if lng else None,
            user_type=user_type,
        )
        db.session.add(new_user)
        db.session.commit()
        flash("Registration successful! Please log in.", "success")
        if intent == "donate_now" and user_type == "Donor":
            return redirect(url_for("login", intent="add_donation"))
        return redirect(url_for("login"))

    return render_template("register.html", intent=intent, preselected_user_type=preselected_user_type)


@app.route("/login", methods=["GET", "POST"])
def login():
    intent = (request.values.get("intent") or "").strip()

    if "user_id" in session:
        if intent == "add_donation" and session.get("user_type") == "Donor":
            return redirect(url_for("dashboard", open_add="1"))
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        remember_me = request.form.get("remember_me") == "on"

        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password):
            session.clear()
            session["user_id"] = user.id
            session["username"] = user.username
            session["user_type"] = user.user_type
            session["org_name"] = user.organization_name
            session.permanent = remember_me
            update_activity_timestamp("last_activity")
            send_login_email(user.email, user.organization_name)

            target = url_for("dashboard")
            if intent == "add_donation" and user.user_type == "Donor":
                target = url_for("dashboard", open_add="1")
            elif intent == "add_donation":
                flash("Add Donation is available only for donors.", "info")

            if location_enforcement_active() and not user_has_location(user):
                return redirect(url_for("location_required", next=target))
            flash(f"Welcome back, {user.organization_name}!", "success")
            return redirect(target)
        flash("Invalid username or password.", "danger")

    return render_template("login.html", intent=intent)


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/location-required")
def location_required():
    if "user_id" not in session:
        return redirect(url_for("login"))
    user = User.query.get(session["user_id"])
    next_url = normalize_next_url(request.args.get("next") or url_for("dashboard"))
    if not location_enforcement_active():
        return redirect(next_url)
    if user_has_location(user):
        return redirect(next_url)
    return render_template("location_required.html", next_url=next_url)


def enforce_location_or_redirect(user, next_url):
    if not location_enforcement_active():
        return None
    if user_has_location(user):
        return None
    return redirect(url_for("location_required", next=normalize_next_url(next_url)))


@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = User.query.get(session["user_id"])
    if user is None:
        session.clear()
        return redirect(url_for("login"))

    guard = enforce_location_or_redirect(user, request.full_path or url_for("dashboard"))
    if guard is not None:
        return guard

    now_utc = datetime.utcnow()
    if user.user_type == "Donor":
        my_donations = Donation.query.filter_by(donor_id=user.id).order_by(Donation.created_at.desc()).all()
        for donation in my_donations:
            donation.display_expiry = format_expiry_for_ui(donation)
        nearby_ngos = get_nearby_ngos(user)
        open_add_modal = request.args.get("open_add") == "1"
        return render_template(
            "donor_dashboard.html",
            user=user,
            donations=my_donations,
            nearby_ngos=nearby_ngos,
            open_add_modal=open_add_modal,
        )

    available = (
        Donation.query.filter(
            Donation.status == "available",
            (Donation.expiry_at.is_(None)) | (Donation.expiry_at >= now_utc),
        )
        .order_by(Donation.created_at.desc())
        .all()
    )
    ranked_available = sort_donations_for_ngo(user, available)
    collected = (
        Donation.query.filter_by(status="collected", collected_by=user.id)
        .order_by(Donation.created_at.desc())
        .all()
    )
    for donation in collected:
        donation.display_expiry = format_expiry_for_ui(donation)
    return render_template("ngo_dashboard.html", user=user, available=ranked_available, collected=collected)


@app.route("/profile", methods=["GET", "POST"])
def profile():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = User.query.get_or_404(session["user_id"])
    guard = enforce_location_or_redirect(user, request.path)
    if guard is not None:
        return guard

    if request.method == "POST":
        organization_name = request.form.get("organization_name", "").strip()
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        mobile_number = request.form.get("mobile_number", "").strip()
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")
        image_file = request.files.get("profile_image")

        if not organization_name or not username or not email:
            flash("Name, username, and email are required.", "danger")
            return redirect(url_for("profile"))

        existing = User.query.filter_by(username=username).first()
        if existing and existing.id != user.id:
            flash("Username already taken.", "danger")
            return redirect(url_for("profile"))

        existing_org = User.query.filter_by(organization_name=organization_name).first()
        if existing_org and existing_org.id != user.id:
            flash("Organization name is already registered by another account.", "danger")
            return redirect(url_for("profile"))

        if "@" not in email or "." not in email.split("@")[-1]:
            flash("Invalid email format.", "danger")
            return redirect(url_for("profile"))

        if new_password or confirm_password:
            if not current_password or not check_password_hash(user.password_hash, current_password):
                flash("Current password is incorrect.", "danger")
                return redirect(url_for("profile"))
            if len(new_password) < 6:
                flash("New password must be at least 6 characters.", "danger")
                return redirect(url_for("profile"))
            if new_password != confirm_password:
                flash("Password confirmation does not match.", "danger")
                return redirect(url_for("profile"))
            user.password_hash = generate_password_hash(new_password)

        if image_file and image_file.filename:
            saved_path = save_profile_image(image_file, user.id)
            if saved_path is None:
                flash("Profile image must be PNG/JPG/JPEG/WEBP.", "danger")
                return redirect(url_for("profile"))
            user.profile_image = saved_path

        user.organization_name = organization_name
        user.username = username
        user.email = email
        user.mobile_number = mobile_number or None
        session["username"] = user.username
        session["org_name"] = user.organization_name
        db.session.commit()
        flash("Profile updated successfully.", "success")
        return redirect(url_for("profile"))

    return render_template("profile.html", user=user, profile_image_url=resolve_profile_image_url(user.profile_image))


@app.route("/add_donation", methods=["POST"])
def add_donation():
    if "user_id" not in session or session.get("user_type") != "Donor":
        return redirect(url_for("login"))

    user = User.query.get(session["user_id"])
    guard = enforce_location_or_redirect(user, url_for("dashboard", open_add="1"))
    if guard is not None:
        return guard

    food_type = request.form.get("food_type", "").strip()
    quantity = request.form.get("quantity", "").strip()
    expiry_time = request.form.get("expiry_time", "").strip()
    pickup_location = request.form.get("pickup_location", "").strip()
    lat = request.form.get("latitude")
    lng = request.form.get("longitude")
    expiry_at = parse_expiry_value(expiry_time)

    if not all([food_type, quantity, expiry_time, pickup_location]):
        flash("All donation fields are required.", "danger")
        return redirect(url_for("dashboard"))
    if expiry_at is None:
        flash("Please provide a valid expiry date/time.", "danger")
        return redirect(url_for("dashboard", open_add="1"))
    if expiry_at <= datetime.utcnow():
        flash("Expiry date/time must be in the future.", "danger")
        return redirect(url_for("dashboard", open_add="1"))

    donation = Donation(
        donor_id=session["user_id"],
        food_type=food_type,
        quantity=quantity,
        expiry_time=expiry_time,
        expiry_at=expiry_at,
        pickup_location=pickup_location,
        latitude=float(lat) if lat else None,
        longitude=float(lng) if lng else None,
        status="available",
    )
    db.session.add(donation)
    db.session.commit()

    task = {
        "type": "donation",
        "donation_id": donation.id,
        "donor_id": donation.donor_id,
        "food_type": donation.food_type,
        "quantity": donation.quantity,
        "pickup_location": donation.pickup_location,
        "created_at": datetime.utcnow().isoformat(),
        "message": "New donation added",
    }
    queued = add_to_queue(task)
    logging.info(
        "Donation added and pushed to queue. donation_id=%s queue=%s queued=%s",
        donation.id,
        REDIS_TASK_QUEUE,
        queued,
    )
    if queued:
        send_alert(f"Donation {donation.id} queued for background processing")
    else:
        send_alert(f"Queue push failed for donation {donation.id}")

    emit_realtime_event("new_event", {"msg": "Donation added", "donation_id": donation.id})
    notify_ngos_about_donation(donation)
    flash("Donation listed successfully and NGOs notified!", "success")
    return redirect(url_for("dashboard"))

@app.route("/collect/<int:donation_id>", methods=["POST"])
def collect_donation(donation_id):
    if "user_id" not in session or session.get("user_type") != "NGO":
        return redirect(url_for("login"))

    user = User.query.get(session["user_id"])
    guard = enforce_location_or_redirect(user, url_for("dashboard"))
    if guard is not None:
        return guard

    donation = Donation.query.get_or_404(donation_id)
    if donation.expiry_at and donation.expiry_at < datetime.utcnow():
        db.session.delete(donation)
        db.session.commit()
        flash("Donation expired and was removed.", "warning")
        return redirect(url_for("dashboard"))

    if donation.status == "available":
        donation.status = "collected"
        donation.collected_by = session["user_id"]
        db.session.commit()
        flash("Donation marked as collected!", "success")
    return redirect(url_for("dashboard"))


@app.route("/update_location", methods=["POST"])
def update_location():
    if "user_id" not in session:
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or request.form
    lat_raw = data.get("latitude")
    lng_raw = data.get("longitude")
    location_text = (data.get("location_text") or "").strip()
    travel_mode = (data.get("travel_mode") or "driving").strip().lower()

    try:
        lat = float(lat_raw)
        lng = float(lng_raw)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid latitude/longitude"}), 400

    user = User.query.get(session["user_id"])
    if user is None:
        return jsonify({"ok": False, "error": "User not found"}), 404

    user.latitude = lat
    user.longitude = lng
    user.location_text = location_text or f"{lat:.6f}, {lng:.6f}"
    db.session.commit()

    return jsonify(
        {
            "ok": True,
            "latitude": user.latitude,
            "longitude": user.longitude,
            "location_text": user.location_text,
            "maps_link": google_maps_link(lat, lng, travel_mode),
            "message": "Location updated",
        }
    )


@app.route("/api/donations")
def api_donations():
    now_utc = datetime.utcnow()
    donations = Donation.query.filter(
        Donation.status == "available",
        (Donation.expiry_at.is_(None)) | (Donation.expiry_at >= now_utc),
    ).all()
    current_user = User.query.get(session["user_id"]) if "user_id" in session else None

    result = []
    for donation in donations:
        donor = User.query.get(donation.donor_id)
        route_lat = donation.latitude if donation.latitude is not None else (donor.latitude if donor else None)
        route_lng = donation.longitude if donation.longitude is not None else (donor.longitude if donor else None)
        distance_km = None
        if current_user and current_user.user_type == "NGO":
            value = haversine_distance_km(current_user.latitude, current_user.longitude, route_lat, route_lng)
            distance_km = round(value, 2) if value is not None else None

        result.append(
            {
                "id": donation.id,
                "food_type": donation.food_type,
                "quantity": donation.quantity,
                "expiry_time": format_expiry_for_ui(donation),
                "pickup_location": donation.pickup_location,
                "donor": donor.organization_name if donor else "Unknown",
                "lat": route_lat,
                "lng": route_lng,
                "distance_km": distance_km,
                "maps_link": google_maps_link(route_lat, route_lng, "driving") if route_lat is not None and route_lng is not None else None,
                "created_at": donation.created_at.strftime("%Y-%m-%d %H:%M"),
            }
        )

    if current_user and current_user.user_type == "NGO":
        result.sort(key=lambda item: item["distance_km"] if item["distance_km"] is not None else float("inf"))

    return jsonify(result)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("admin_logged_in"):
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session.clear()
            session["admin_logged_in"] = True
            session["admin_last_activity"] = datetime.utcnow().isoformat()
            session.permanent = True
            flash("Admin login successful.", "success")
            return redirect(url_for("admin_dashboard"))
        flash("Invalid admin credentials.", "danger")
    return render_template("admin_login.html")


@app.route("/admin/logout")
@admin_required
def admin_logout():
    session.pop("admin_logged_in", None)
    session.pop("admin_last_activity", None)
    flash("Admin logged out.", "info")
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    users = User.query.order_by(User.created_at.desc()).all()
    donations = Donation.query.order_by(Donation.created_at.desc()).all()
    donors = [user for user in users if user.user_type == "Donor"]
    ngos = [user for user in users if user.user_type == "NGO"]
    return render_template(
        "admin_dashboard.html",
        users=users,
        donors=donors,
        ngos=ngos,
        donations=donations,
        now=datetime.utcnow(),
    )


@app.route("/admin/delete/user/<int:user_id>", methods=["POST"])
@admin_required
def admin_delete_user(user_id):
    user = User.query.get_or_404(user_id)
    Donation.query.filter((Donation.donor_id == user.id) | (Donation.collected_by == user.id)).delete(
        synchronize_session=False
    )
    db.session.delete(user)
    db.session.commit()
    flash("User and related donation records deleted.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/delete/donation/<int:donation_id>", methods=["POST"])
@admin_required
def admin_delete_donation(donation_id):
    donation = Donation.query.get_or_404(donation_id)
    db.session.delete(donation)
    db.session.commit()
    flash("Donation deleted.", "success")
    return redirect(url_for("admin_dashboard"))


def initialize_application(start_scheduler=False):
    with app.app_context():
        db.create_all()
        ensure_schema_updates()
        ensure_upload_directories()
        delete_expired_donations()
    if start_scheduler and ENABLE_EXPIRY_SCHEDULER:
        start_expiry_scheduler()
    elif start_scheduler and not ENABLE_EXPIRY_SCHEDULER:
        logging.info("Expiry scheduler disabled by ENABLE_EXPIRY_SCHEDULER=false")


if __name__ == "__main__":
    debug_mode = env_bool("FLASK_DEBUG", default=not IS_PRODUCTION)
    host = os.getenv("FLASK_RUN_HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "5000"))
    should_start_scheduler = (not debug_mode) or os.getenv("WERKZEUG_RUN_MAIN") == "true"
    initialize_application(start_scheduler=should_start_scheduler)
    logging.info("Starting FoodBridge app on %s:%s (debug=%s)", host, port, debug_mode)
    if socketio is not None:
        socketio.run(app, host=host, port=port, debug=debug_mode, allow_unsafe_werkzeug=True)
    else:
        app.run(host=host, port=port, debug=debug_mode)
else:
    initialize_application(start_scheduler=False)
