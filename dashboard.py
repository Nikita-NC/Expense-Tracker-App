import json
import os
import sqlite3
from collections import Counter

import pymysql
from flask import Blueprint, render_template, request

dashboard = Blueprint("dashboard", __name__)

DB_PATH = "data/expenses.db"
LOG_PATH = "data/app.log"


def check_health():
    db_host = os.environ.get("DB_HOST")
    if db_host:
        try:
            con = pymysql.connect(
                host=db_host,
                user=os.environ.get("DB_USER", "admin"),
                password=os.environ.get("DB_PASS", "ExpensePass123!"),
                database=os.environ.get("DB_NAME", "expensedb"),
                connect_timeout=5,
            )
            with con.cursor() as cur:
                cur.execute("SELECT 1 FROM expenses LIMIT 1")
            con.close()
            return True, "RDS MySQL database reachable and queryable"
        except Exception as exc:
            return False, str(exc)
    else:
        try:
            con = sqlite3.connect(DB_PATH)
            con.execute("SELECT 1 FROM expenses LIMIT 1")
            con.close()
            return True, "SQLite database reachable and queryable"
        except sqlite3.Error as exc:
            return False, str(exc)


@dashboard.route("/health")
def health():
    ok, detail = check_health()
    payload = {
        "status": "healthy" if ok else "unhealthy",
        "database": "ok" if ok else "error",
        "detail": detail,
    }
    if request.args.get("format") == "html":
        return render_template("health.html", ok=ok, detail=detail), (200 if ok else 503)
    return payload, (200 if ok else 503)


@dashboard.route("/health/view")
def health_view():
    ok, detail = check_health()
    return render_template("health.html", ok=ok, detail=detail), (200 if ok else 503)


@dashboard.route("/logs")
def view_logs():
    if os.path.exists(LOG_PATH):
        with open(LOG_PATH, encoding="utf-8", errors="replace") as f:
            raw_log = f.read()
    else:
        raw_log = ""

    return render_template("logs.html", raw_log=raw_log, log_path=LOG_PATH)


@dashboard.route("/dashboard")
def show():
    logs = []
    if os.path.exists(LOG_PATH):
        with open(LOG_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    logs.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    logs = [x for x in logs if x.get("path") not in ("/health", "/health/view", "/dashboard", "/logs")]
    total = len(logs)
    errors = sum(x.get("status", 0) >= 400 for x in logs)
    five_xx = sum(x.get("status", 0) >= 500 for x in logs)
    rate = round(errors / total * 100, 1) if total else 0
    avg = round(sum(x.get("ms", 0) for x in logs) / total, 2) if total else 0
    methods = sorted(Counter(x.get("method", "UNKNOWN") for x in logs).items())

    ok, _ = check_health()

    return render_template(
        "dashboard.html",
        ok=ok,
        total=total,
        rate=rate,
        five_xx=five_xx,
        avg=avg,
        methods=methods,
    )
