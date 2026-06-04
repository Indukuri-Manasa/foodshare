import argparse
import os
import sqlite3
import sys
from datetime import datetime


def normalize_database_url(url):
    value = (url or "").strip()
    if value.startswith("mysql://"):
        return value.replace("mysql://", "mysql+pymysql://", 1)
    return value


def parse_dt(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value

    text = str(value).strip().replace("T", " ")
    formats = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S")
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def resolve_sqlite_path(path):
    if path:
        return path
    default_candidates = [
        os.path.join("instance", "foodbridge.db"),
        "foodbridge.db",
    ]
    for candidate in default_candidates:
        if os.path.exists(candidate):
            return candidate
    return default_candidates[0]


def fetch_sqlite_rows(sqlite_path):
    conn = sqlite3.connect(sqlite_path)
    conn.row_factory = sqlite3.Row
    try:
        users = conn.execute(
            """
            SELECT
                id,
                organization_name,
                username,
                email,
                password_hash,
                latitude,
                longitude,
                location_text,
                user_type,
                created_at
            FROM user
            """
        ).fetchall()

        donations = conn.execute(
            """
            SELECT
                id,
                donor_id,
                food_type,
                quantity,
                expiry_time,
                pickup_location,
                latitude,
                longitude,
                status,
                collected_by,
                created_at
            FROM donation
            """
        ).fetchall()
        return users, donations
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(
        description="Migrate FoodBridge data from SQLite to Amazon RDS MySQL."
    )
    parser.add_argument(
        "--sqlite-path",
        default="",
        help="Path to source SQLite DB. Default tries instance/foodbridge.db then foodbridge.db.",
    )
    parser.add_argument(
        "--target-url",
        default="",
        help="Target MySQL URL. If omitted, DATABASE_URL env var is used.",
    )
    parser.add_argument(
        "--truncate",
        action="store_true",
        help="Delete existing target users and donations before import.",
    )
    args = parser.parse_args()

    sqlite_path = resolve_sqlite_path(args.sqlite_path)
    if not os.path.exists(sqlite_path):
        print(f"ERROR: SQLite DB not found at '{sqlite_path}'.", file=sys.stderr)
        sys.exit(1)

    target_url = normalize_database_url(args.target_url or os.getenv("DATABASE_URL", ""))
    if not target_url:
        print(
            "ERROR: Provide --target-url or set DATABASE_URL for your RDS MySQL connection.",
            file=sys.stderr,
        )
        sys.exit(1)
    if not target_url.startswith("mysql+pymysql://"):
        print(
            "ERROR: Target URL must be MySQL (mysql+pymysql://...).",
            file=sys.stderr,
        )
        sys.exit(1)

    # Force target DB for app model/session initialization.
    os.environ["DATABASE_URL"] = target_url
    os.environ["APP_ENV"] = "development"

    from app import Donation, User, app, db

    user_rows, donation_rows = fetch_sqlite_rows(sqlite_path)
    print(
        f"Loaded source data from {sqlite_path}: users={len(user_rows)}, donations={len(donation_rows)}"
    )

    with app.app_context():
        db.create_all()

        if args.truncate:
            db.session.query(Donation).delete()
            db.session.query(User).delete()
            db.session.commit()
            print("Target tables truncated.")

        for row in user_rows:
            db.session.merge(
                User(
                    id=row["id"],
                    organization_name=row["organization_name"],
                    username=row["username"],
                    email=row["email"],
                    password_hash=row["password_hash"],
                    latitude=row["latitude"],
                    longitude=row["longitude"],
                    location_text=row["location_text"],
                    user_type=row["user_type"],
                    created_at=parse_dt(row["created_at"]) or datetime.utcnow(),
                )
            )
        db.session.flush()

        for row in donation_rows:
            db.session.merge(
                Donation(
                    id=row["id"],
                    donor_id=row["donor_id"],
                    food_type=row["food_type"],
                    quantity=row["quantity"],
                    expiry_time=row["expiry_time"],
                    pickup_location=row["pickup_location"],
                    latitude=row["latitude"],
                    longitude=row["longitude"],
                    status=row["status"] or "available",
                    collected_by=row["collected_by"],
                    created_at=parse_dt(row["created_at"]) or datetime.utcnow(),
                )
            )
        db.session.commit()

        user_count = db.session.query(User).count()
        donation_count = db.session.query(Donation).count()

    print(f"Migration complete: target users={user_count}, donations={donation_count}")


if __name__ == "__main__":
    main()
