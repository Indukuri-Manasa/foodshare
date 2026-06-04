# FoodBridge - Smart Cloud Food Donation System

FoodBridge now includes advanced geo, admin, profile, expiry-cleanup, and cloud-ready capabilities.

## Highlights

- Expiry auto-deletion using APScheduler (`expiry_at` based cleanup)
- Donor/NGO location enforcement with a dedicated `Location Required` flow
- Google Maps navigation with transport modes (driving, walking, bicycling, transit)
- User profile system (name, email, mobile, username/password update, profile image upload)
- Admin panel (admin login, users/NGOs/donors/donations view, delete actions)
- Session timeout + cookie persistence support
- RDS-ready MySQL support with SQLite fallback for local development
- NGO notifications on new donations (SMTP + optional Amazon SNS)
- Optional S3 profile image storage (with local fallback)
- Local load-balancer stack (Nginx -> app1/app2) for high-traffic simulation
- Modern dark + gradient UI with lightweight transitions
- Video-first homepage with lazy/adaptive loading

## Project Structure

```text
C:\bittu
|-- app.py
|-- worker.py
|-- Dockerfile
|-- docker-compose.lb.yml
|-- docker
|   `-- nginx
|       `-- foodbridge-lb.conf
|-- requirements.txt
|-- .env.example
|-- logs
|   `-- app.log
|-- queue
|   `-- (Redis-backed task queue)
|-- scripts
|   `-- migrate_sqlite_to_rds.py
|-- static
|   |-- media
|   `-- uploads
`-- templates
    |-- base.html
    |-- home.html
    |-- login.html
    |-- register.html
    |-- donor_dashboard.html
    |-- ngo_dashboard.html
    |-- profile.html
    |-- location_required.html
    |-- admin_login.html
    `-- admin_dashboard.html
```

## Setup

1. Create and activate virtualenv
2. Install dependencies:

```bash
pip install -r requirements.txt
```

`.env` values are auto-loaded by the app (via `python-dotenv`) if the file exists.

3. Configure env vars (see `.env.example`):

```bash
APP_ENV=development
FLASK_SECRET_KEY=replace-with-random-secret
FLASK_DEBUG=true
FLASK_RUN_HOST=0.0.0.0
PORT=5000
INSTANCE_ID=local

DATABASE_URL=
SQLITE_DB_FILE=C:/bittu/foodbridge.db
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USER=
EMAIL_PASS=
AWS_SNS_TOPIC_ARN=
USE_S3_PROFILE_UPLOADS=false
USE_S3_PRESIGNED_URLS=true
S3_PRESIGNED_EXPIRES_SECONDS=600
AWS_REGION=
S3_BUCKET=
S3_PROFILE_PREFIX=profiles
S3_PUBLIC_BASE_URL=

MATCH_RADIUS_KM=10
SESSION_TIMEOUT_SECONDS=600
EXPIRY_CLEAN_INTERVAL_MINUTES=5
ENABLE_EXPIRY_SCHEDULER=true
PROFILE_UPLOAD_DIR=uploads/profiles
ADMIN_USERNAME=admin
ADMIN_PASSWORD=admin123
TRUST_PROXY_HEADERS=false
REQUIRE_LOCATION=true
ALLOW_INSECURE_LOCATION_BYPASS=true
```

4. Run:

```bash
python app.py
```

Open: `http://127.0.0.1:5000`

## Local AWS Sandbox Simulation

This project now supports a production-like local architecture:

- EC2 simulation: Flask app (`app.py`)
- SQS simulation: Redis list queue (`REDIS_TASK_QUEUE`, default `task_queue`)
- Lambda simulation: worker process (`worker.py`)
- SNS simulation: console + warning alerts (`send_alert`)
- CloudWatch simulation: centralized file logs (`logs/app.log`)
- Optional realtime channel: Flask-SocketIO event `new_event`

### Run the full stack (3 terminals)

1. Terminal 1 (Redis):

```bash
redis-server
```

2. Terminal 2 (Flask app):

```bash
python app.py
```

3. Terminal 3 (Worker):

```bash
python worker.py
```

### Test queue behavior

When a donor adds a donation, the app pushes a task payload to Redis and logs it.

```bash
redis-cli
LRANGE task_queue 0 -1
```

### Useful env vars for sandbox queue mode

```bash
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=0
REDIS_TASK_QUEUE=task_queue
WORKER_POLL_SECONDS=2
APP_LOG_FILE=logs/app.log
```

## Local Load Balancer Simulation (Nginx)

This simulates AWS ALB-style routing with two app replicas.

### Start stack

```bash
docker compose -f docker-compose.lb.yml up --build
```

Open app through load balancer:

```text
http://127.0.0.1:8080
```

### What runs

- `lb`: Nginx load balancer (round-robin/least-conn)
- `app1`: FoodBridge instance 1
- `app2`: FoodBridge instance 2
- `worker`: queue processor
- `redis`: task queue backend

Note:
- This load-balanced stack uses a Docker volume DB (`/data/foodbridge.db`) and may differ from your host `C:/bittu/foodbridge.db`.

### Verify balancing

1. Hit health endpoint multiple times:

```bash
curl http://127.0.0.1:8080/health
```

2. Check response header:

```bash
curl -I http://127.0.0.1:8080/
```

You will see `X-FoodBridge-Instance: app1` or `app2`.

### Stop stack

```bash
docker compose -f docker-compose.lb.yml down
```

## Enable S3 Profile Uploads

Use this if you want profile images stored in S3 instead of local `static/uploads`.
By default, this project now supports private buckets with presigned URL rendering.

1. Create a bucket in S3 (same region as your app).
2. Give your app IAM permissions for:
   - `s3:PutObject`
   - `s3:GetObject`
   - `s3:DeleteObject` (optional, for cleanup)
3. Set env vars:

```bash
USE_S3_PROFILE_UPLOADS=true
USE_S3_PRESIGNED_URLS=true
S3_PRESIGNED_EXPIRES_SECONDS=600
AWS_REGION=ap-south-1
S3_BUCKET=your-foodbridge-media-bucket
S3_PROFILE_PREFIX=profiles
# Optional only when not using presigned mode and serving public CDN URLs:
S3_PUBLIC_BASE_URL=https://cdn.yourdomain.com
```

Notes:
- If S3 upload fails, app automatically falls back to local file storage.
- With presigned mode enabled, app stores `s3://bucket/key` and generates temporary secure view links.

## Key Features Implemented

### 1. Expiry Auto Deletion
- `Donation.expiry_at` stores real datetime
- Background APScheduler job removes expired rows every few minutes
- Expired donations are also filtered from dashboard/API views

### 2. Performance Optimization
- Defer Bootstrap JS loading
- Reduced heavy full-page re-render behavior
- Static asset cache headers (`/static/*`)
- Lazy/adaptive homepage video behavior
- Lightweight transitions instead of heavy JS animation loops

### 3. Location Enforcement
- On authenticated pages, browser geolocation updates location via `/update_location`
- If denied on protected pages (`dashboard`, `profile`), user is redirected to `/location-required`
- Location is stored in DB and displayed across dashboards/profile

### 4. Google Maps Auto Open + Transport Mode
- NGO dashboard provides transport mode selector
- Route card navigation links use:
  - `https://www.google.com/maps/dir/?api=1&destination=LAT,LONG&travelmode=MODE`

### 5. User Profile System
- `/profile` page includes:
  - Name/organization
  - Email
  - Mobile number
  - Username
  - Password update (with current password verification)
  - Profile image upload (local `static/uploads/profiles` or S3 with presigned URL mode)

### 6. Admin Panel
- `/admin/login` with env-based credentials
- `/admin` dashboard with:
  - all users
  - donors and NGOs counts
  - all donations
  - delete user/delete donation actions

### 7. Session & Cookies
- Session timeout enforced (`SESSION_TIMEOUT_SECONDS`, default 600 sec)
- Inactivity auto-logout
- Remember-me checkbox for cookie persistence behavior

### 8. Database Improvements
- `User.mobile_number`
- `User.profile_image`
- `Donation.expiry_at`
- schema auto-upgrade for existing DBs at startup

### 9. Notifications
- SMTP email alerts to NGOs on new donation
- Optional SNS publish if `AWS_SNS_TOPIC_ARN` is set

### 10. UI Improvements
- Dark gradient theme and faster transitions
- Improved cards/buttons/nav layout
- Modern homepage storytelling section

## API Routes

- `GET /health`
- `POST /update_location`
- `GET /api/donations`

## Admin Routes

- `GET/POST /admin/login`
- `GET /admin`
- `POST /admin/delete/user/<id>`
- `POST /admin/delete/donation/<id>`

## SQLite -> RDS Migration

```bash
py scripts/migrate_sqlite_to_rds.py --sqlite-path instance/foodbridge.db --target-url "mysql+pymysql://USERNAME:PASSWORD@RDS-ENDPOINT:3306/foodbridge"
```

Use `--truncate` to replace existing target rows.

## SQLite Persistence Tip

If users seem to disappear after restart, your app is likely reading a different SQLite file path.
Set a fixed path in `.env`:

```bash
DATABASE_URL=
SQLITE_DB_FILE=C:/bittu/foodbridge.db
```

Then always run from the same project copy and virtualenv.

## Production Notes

- Set `APP_ENV=production`
- Set strong `FLASK_SECRET_KEY`
- Set `FLASK_DEBUG=false`
- Use RDS MySQL (SQLite blocked in production)
- Use HTTPS + secure cookie settings
- Run behind Gunicorn + Nginx on EC2
- CloudFront can be added in front of static/media delivery

### EC2 Public IP (HTTP) Loop Fix

If you are testing directly on `http://<EC2_PUBLIC_IP>:5000` (no HTTPS yet), set:

- `SESSION_COOKIE_SECURE=false`
- `REMEMBER_COOKIE_SECURE=false`
- `ALLOW_INSECURE_LOCATION_BYPASS=true`

Then restart the Flask/Gunicorn process. Without these settings, login/location redirects can loop on plain HTTP.
