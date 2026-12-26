import calendar
import json
import logging
import sqlite3
import time
from datetime import date, datetime, timedelta
from flask import Flask, g, request, render_template

app = Flask(__name__)

DB_PATH = "data/expenses.db"


def run(sql, values=()):
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    with con:
        cur = con.execute(sql, values)
        rows = [dict(r) for r in cur.fetchall()]
    con.close()
    return rows


def init_db():
    run(
        """
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY,
            item TEXT NOT NULL,
            amount REAL NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        )
        """
    )
    cols = {row["name"] for row in run("PRAGMA table_info(expenses)")}
    if "created_at" not in cols:
        run("ALTER TABLE expenses ADD COLUMN created_at TEXT")
        run(
            "UPDATE expenses SET created_at = datetime('now', 'localtime') WHERE created_at IS NULL"
        )


init_db()


def today_local() -> date:
    return datetime.now().date()


def validate_create(data):
    if not isinstance(data, dict):
        return "send a JSON object"
    if "date" in data or "created_at" in data:
        return "expenses can only be added for today; past or future dates are not allowed"
    item = data.get("item")
    amount = data.get("amount")
    if not isinstance(item, str) or not item.strip():
        return "item must be non-empty text"
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not (0 < amount <= 1_000_000):
        return "amount must be a number above 0, up to 1000000"
    return None


def validate_update(data):
    if not isinstance(data, dict):
        return "send a JSON object"
    item = data.get("item")
    amount = data.get("amount")
    if not isinstance(item, str) or not item.strip():
        return "item must be non-empty text"
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not (0 < amount <= 1_000_000):
        return "amount must be a number above 0, up to 1000000"
    return None


def exists(expense_id):
    return bool(run("SELECT id FROM expenses WHERE id = ?", (expense_id,)))


@app.route("/expenses")
def list_expenses():
    period = request.args.get("period", "day").lower()
    today = today_local()
    if period == "day":
        d = today.isoformat()
        return run(
            "SELECT id, item, amount, created_at FROM expenses WHERE date(created_at) = ? ORDER BY id DESC",
            (d,),
        )
    return run("SELECT id, item, amount, created_at FROM expenses ORDER BY id DESC")


@app.route("/expenses", methods=["POST"])
def add_expense():
    data = request.get_json(silent=True)
    error = validate_create(data)
    if error:
        return {"error": error}, 400
    item = data["item"].strip()
    amount = float(data["amount"])
    # Server always assigns today's local timestamp so clients cannot set past/future dates
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row = run(
        "INSERT INTO expenses (item, amount, created_at) VALUES (?, ?, ?) RETURNING id, item, amount, created_at",
        (item, amount, now_str),
    )[0]
    return row, 201


@app.route("/expenses/<int:expense_id>", methods=["PUT"])
def update_expense(expense_id):
    data = request.get_json(silent=True)
    error = validate_update(data)
    if error:
        return {"error": error}, 400
    existing = run("SELECT id, created_at FROM expenses WHERE id = ?", (expense_id,))
    if not existing:
        return {"error": "expense not found"}, 404
    item = data["item"].strip()
    amount = float(data["amount"])
    created_at = existing[0]["created_at"]
    run(
        "UPDATE expenses SET item = ?, amount = ? WHERE id = ?",
        (item, amount, expense_id),
    )
    return {"id": expense_id, "item": item, "amount": amount, "created_at": created_at}


@app.route("/expenses/<int:expense_id>", methods=["DELETE"])
def delete_expense(expense_id):
    if not exists(expense_id):
        return {"error": "expense not found"}, 404
    run("DELETE FROM expenses WHERE id = ?", (expense_id,))
    return {"deleted_id": expense_id}


@app.route("/expenses/tracker")
def tracker_data():
    today = today_local()
    week_offset = request.args.get("week_offset", 0, type=int)
    month_offset = request.args.get("month_offset", 0, type=int)

    # Prevent sliding into future weeks/months
    week_offset = min(0, week_offset)
    month_offset = min(0, month_offset)

    rows = run("SELECT id, item, amount, created_at FROM expenses ORDER BY created_at DESC, id DESC")

    by_date = {}
    for r in rows:
        d_str = (r["created_at"] or "")[:10]
        by_date.setdefault(d_str, []).append(r)

    # 1. Day: today's expenses
    today_str = today.isoformat()
    day_items = by_date.get(today_str, [])
    day_total = round(sum(x["amount"] for x in day_items), 2)

    # 2. Week: Sunday -> Saturday with week_offset (0 = current, -1 = previous)
    days_since_sun = (today.weekday() + 1) % 7
    current_week_start = today - timedelta(days=days_since_sun)
    week_start = current_week_start + timedelta(weeks=week_offset)
    day_names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    week_days = []
    week_total = 0.0
    for i in range(7):
        d = week_start + timedelta(days=i)
        d_str = d.isoformat()
        items = by_date.get(d_str, [])
        total = round(sum(x["amount"] for x in items), 2)
        week_total += total
        week_days.append({
            "label": day_names[i],
            "date": d_str,
            "is_today": d == today,
            "total": total,
            "items": items,
        })

    # 3. Month: week-by-week breakdown with month_offset (0 = current, -1 = previous)
    month_index = (today.year * 12 + (today.month - 1)) + month_offset
    year, month = divmod(month_index, 12)
    month += 1
    _, num_days = calendar.monthrange(year, month)
    month_weeks = []
    month_total = 0.0
    week_num = 1
    cur = date(year, month, 1)
    while cur.month == month:
        seg_start = cur
        days_to_sat = (5 - cur.weekday()) % 7
        seg_end = min(date(year, month, num_days), cur + timedelta(days=days_to_sat))
        seg_items = []
        seg_total = 0.0
        d = seg_start
        while d <= seg_end:
            items = by_date.get(d.isoformat(), [])
            seg_items.extend(items)
            seg_total += sum(x["amount"] for x in items)
            d += timedelta(days=1)
        seg_total = round(seg_total, 2)
        month_total += seg_total
        month_weeks.append({
            "week": week_num,
            "start": seg_start.isoformat(),
            "end": seg_end.isoformat(),
            "total": seg_total,
            "count": len(seg_items),
            "items": seg_items,
        })
        week_num += 1
        cur = seg_end + timedelta(days=1)

    return {
        "today": today_str,
        "day": {"date": today_str, "total": day_total, "items": day_items},
        "week": {
            "offset": week_offset,
            "has_next": week_offset < 0,
            "start": week_start.isoformat(),
            "end": (week_start + timedelta(days=6)).isoformat(),
            "total": round(week_total, 2),
            "days": week_days,
        },
        "month": {
            "offset": month_offset,
            "has_next": month_offset < 0,
            "month": f"{year:04d}-{month:02d}",
            "total": round(month_total, 2),
            "weeks": month_weeks,
        },
    }


logger = logging.getLogger("expenses")
logger.setLevel(logging.INFO)
logger.addHandler(logging.FileHandler("data/app.log"))


@app.before_request
def start_timer():
    g.start = time.time()


@app.after_request
def log_request(response):
    logger.info(
        json.dumps(
            {
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "method": request.method,
                "path": request.path,
                "status": response.status_code,
                "ms": round((time.time() - g.start) * 1000, 2),
            }
        )
    )
    return response


from dashboard import dashboard

app.register_blueprint(dashboard)


@app.route("/tracker")
def tracker_page():
    return render_template("tracker.html")


@app.route("/")
def home():
    return render_template("client.html")


if __name__ == "__main__":
    app.run(port=5000)