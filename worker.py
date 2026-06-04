import json
import logging
import os
import time
from pathlib import Path

import redis

try:
    from dotenv import load_dotenv
except Exception:
    load_dotenv = None


Path("logs").mkdir(parents=True, exist_ok=True)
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

REDIS_HOST = os.getenv("REDIS_HOST", "localhost").strip()
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_DB = int(os.getenv("REDIS_DB", "0"))
REDIS_TASK_QUEUE = os.getenv("REDIS_TASK_QUEUE", "task_queue").strip() or "task_queue"
WORKER_POLL_SECONDS = float(os.getenv("WORKER_POLL_SECONDS", "2"))


def send_alert(message):
    alert_line = f"[ALERT] {message}"
    print(alert_line)
    logging.warning(alert_line)


def process_task(raw_task):
    try:
        task = json.loads(raw_task)
    except (TypeError, json.JSONDecodeError):
        task = raw_task

    print("Processing:", task)
    logging.info("Processing task: %s", task)
    send_alert(f"Task processed: {task}")


def connect_redis():
    while True:
        try:
            client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=True)
            client.ping()
            logging.info("Worker connected to Redis at %s:%s (db=%s)", REDIS_HOST, REDIS_PORT, REDIS_DB)
            return client
        except Exception as exc:
            logging.warning("Worker Redis connection failed: %s", exc)
            print("Waiting for Redis...")
            time.sleep(max(1, WORKER_POLL_SECONDS))


def run_worker():
    r = connect_redis()
    print(f"Worker started. Listening on queue: {REDIS_TASK_QUEUE}")
    logging.info("Worker started on queue: %s", REDIS_TASK_QUEUE)

    while True:
        try:
            task = r.lpop(REDIS_TASK_QUEUE)
            if task:
                process_task(task)
        except Exception as exc:
            logging.warning("Worker loop error: %s", exc)
            send_alert(f"Worker loop error: {exc}")
            r = connect_redis()
        time.sleep(max(0.5, WORKER_POLL_SECONDS))


if __name__ == "__main__":
    run_worker()
