import calendar
import csv
import io
import json
import logging
import os
import sqlite3
import time
from collections import defaultdict
from datetime import date, datetime, timedelta

import boto3
import pymysql
import pymysql.cursors
from flask import Flask, Response, g, render_template, request, send_file

app = Flask(__name__)

DB_PATH = "data/expenses.db"
DB_HOST = os.environ.get("DB_HOST")
S3_BUCKET = os.environ.get("S3_BUCKET")
s3_client = boto3.client("s3") if S3_BUCKET else None


def run(sql, values=()):
    if DB_HOST:
        con = pymysql.connect(
            host=DB_HOST,
            user=os.environ.get("DB_USER", "admin"),
            password=os.environ.get("DB_PASS", "ExpensePass123!"),
            database=os.environ.get("DB_NAME", "expensedb"),
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
        )
        mysql_sql = sql.replace("?", "%s")
        try:
            with con.cursor() as cur:
                cur.execute(mysql_sql, values)
                if cur.description:
                    rows = list(cur.fetchall())
                elif mysql_sql.strip().upper().startswith("INSERT") and cur.lastrowid:
                    cur.execute(
                        "SELECT id, item, amount, created_at FROM expenses WHERE id = %s",
                        (cur.lastrowid,),
                    )
                    rows = list(cur.fetchall())
                else:
                    rows = []
            for r in rows:
                if "created_at" in r and r["created_at"] is not None:
                    r["created_at"] = str(r["created_at"])
            return rows
        finally:
            con.close()
    else:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        con = sqlite3.connect(DB_PATH)
        con.row_factory = sqlite3.Row
        with con:
            cur = con.execute(sql, values)
            rows = [dict(r) for r in cur.fetchall()]
        con.close()
        return rows


def init_db():
    if DB_HOST:
        run(
            """
            CREATE TABLE IF NOT EXISTS expenses (
                id INT AUTO_INCREMENT PRIMARY KEY,
                item VARCHAR(255) NOT NULL,
                amount DOUBLE NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    else:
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
            "SELECT id, item, amount, created_at FROM expenses WHERE DATE(created_at) = ? ORDER BY id DESC",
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
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if DB_HOST:
        row = run(
            "INSERT INTO expenses (item, amount, created_at) VALUES (?, ?, ?)",
            (item, amount, now_str),
        )[0]
    else:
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

    week_offset = min(0, week_offset)
    month_offset = min(0, month_offset)

    rows = run("SELECT id, item, amount, created_at FROM expenses ORDER BY created_at DESC, id DESC")

    by_date = {}
    for r in rows:
        d_str = (r["created_at"] or "")[:10]
        by_date.setdefault(d_str, []).append(r)

    today_str = today.isoformat()
    day_items = by_date.get(today_str, [])
    day_total = round(sum(x["amount"] for x in day_items), 2)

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


os.makedirs("data", exist_ok=True)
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


def build_simple_pdf(lines):
    """Build a valid multi-page A4 PDF from plain text lines with zero dependencies."""
    page_width, page_height = 595, 842
    margin_x = 42
    top_y = 795
    line_height = 14
    max_lines_per_page = int((top_y - 48) / line_height)

    def pdf_escape(text):
        ascii_text = text.encode("latin-1", "replace").decode("latin-1")
        return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    pages_lines = [
        lines[i : i + max_lines_per_page]
        for i in range(0, max(len(lines), 1), max_lines_per_page)
    ]

    objects = []
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    page_obj_ids = []
    content_objs = []
    next_id = 3

    font_id = next_id
    next_id += 1
    objects.append(
        f"{font_id} 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n".encode("latin-1")
    )

    for page_num, chunk in enumerate(pages_lines, start=1):
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_obj_ids.append(page_id)

        ops = ["BT", f"/F1 10 Tf", f"{margin_x} {top_y} Td", f"{line_height} TL"]
        ops.append(f"(Page {page_num} of {len(pages_lines)}) Tj")
        ops.append("T*")
        for line in chunk:
            ops.append(f"({pdf_escape(line)}) Tj")
            ops.append("T*")
        ops.append("ET")
        stream_bytes = "\n".join(ops).encode("latin-1")

        content_objs.append(
            f"{content_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        )
        objects.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R "
            f"/MediaBox [0 0 {page_width} {page_height}] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>\nendobj\n".encode("latin-1")
        )

    kids = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
    pages_obj = (
        f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(page_obj_ids)} >>\nendobj\n".encode("latin-1")
    )

    all_objs = [objects[0], pages_obj, objects[1]] + objects[2:] + content_objs
    obj_map = {}
    for blob in all_objs:
        obj_num = int(blob.split(b" ", 1)[0])
        obj_map[obj_num] = blob

    ordered_ids = sorted(obj_map.keys())
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for oid in ordered_ids:
        offsets.append(len(out))
        out.extend(obj_map[oid])

    xref_start = len(out)
    out.extend(f"xref\n0 {len(ordered_ids) + 1}\n".encode("latin-1"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))

    out.extend(
        f"trailer\n<< /Size {len(ordered_ids) + 1} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF\n".encode("latin-1")
    )
    return bytes(out)


@app.route("/expenses/report")
def download_report():
    today = today_local()
    week_offset = min(0, request.args.get("week_offset", 0, type=int))
    month_offset = min(0, request.args.get("month_offset", 0, type=int))

    rows = run(
        "SELECT id, item, amount, created_at FROM expenses ORDER BY created_at ASC, id ASC"
    )

    by_date = defaultdict(list)
    for r in rows:
        d_str = (r["created_at"] or "")[:10]
        by_date[d_str].append(r)

    def week_bounds(offset):
        days_since_sun = (today.weekday() + 1) % 7
        start = (today - timedelta(days=days_since_sun)) + timedelta(weeks=offset)
        end = start + timedelta(days=6)
        return start, end

    def sum_range(start_d, end_d):
        total = 0.0
        items = []
        d = start_d
        while d <= end_d:
            day_items = by_date.get(d.isoformat(), [])
            items.extend(day_items)
            total += sum(x["amount"] for x in day_items)
            d += timedelta(days=1)
        return round(total, 2), items

    month_index = (today.year * 12 + (today.month - 1)) + month_offset
    year, month = divmod(month_index, 12)
    month += 1
    _, num_days = calendar.monthrange(year, month)
    m_start, m_end = date(year, month, 1), date(year, month, num_days)
    month_total, month_items = sum_range(m_start, m_end)

    sel_w_start, sel_w_end = week_bounds(week_offset)
    sel_w_total, _ = sum_range(sel_w_start, sel_w_end)

    last_w_start, last_w_end = week_bounds(week_offset - 1)
    last_w_total, _ = sum_range(last_w_start, last_w_end)

    today_items = by_date.get(today.isoformat(), [])
    today_total = round(sum(x["amount"] for x in today_items), 2)

    week_totals = []
    if month_items:
        highest_purchase = max(month_items, key=lambda x: x["amount"])
        lowest_purchase = min(month_items, key=lambda x: x["amount"])

        spend_by_item = defaultdict(float)
        spend_by_day = defaultdict(float)
        for x in month_items:
            spend_by_item[x["item"].strip().lower()] += x["amount"]
            spend_by_day[(x["created_at"] or "")[:10]] += x["amount"]

        top_item_name, top_item_total = max(spend_by_item.items(), key=lambda kv: kv[1])
        top_day_date, top_day_total = max(spend_by_day.items(), key=lambda kv: kv[1])

        w_num = 1
        cur = m_start
        while cur <= m_end:
            days_to_sat = (5 - cur.weekday()) % 7
            seg_end = min(m_end, cur + timedelta(days=days_to_sat))
            w_tot, _ = sum_range(cur, seg_end)
            week_totals.append((f"Week {w_num} ({cur.isoformat()} to {seg_end.isoformat()})", w_tot))
            w_num += 1
            cur = seg_end + timedelta(days=1)

        top_week_label, top_week_total = max(week_totals, key=lambda kv: kv[1])
        top_item_label = f"{top_item_name.title()} (Rs {top_item_total:.2f})"
        high_label = f"{highest_purchase['item']} - Rs {highest_purchase['amount']:.2f} ({highest_purchase['created_at'][:10]})"
        low_label = f"{lowest_purchase['item']} - Rs {lowest_purchase['amount']:.2f} ({lowest_purchase['created_at'][:10]})"
        top_day_label = f"{top_day_date} (Rs {top_day_total:.2f})"
        top_week_summary = f"{top_week_label} - Rs {top_week_total:.2f}"
    else:
        top_item_label = high_label = low_label = top_day_label = top_week_summary = "N/A"

    lines = [
        "EXPENSE TRACKER INSIGHTS REPORT",
        f"Generated on: {today.isoformat()} | Month: {year:04d}-{month:02d}",
        f"Selected Week: {sel_w_start.isoformat()} to {sel_w_end.isoformat()}",
        "------------------------------------------------------------",
        "SUMMARY",
        f"  Spent Today: Rs {today_total:.2f}",
        f"  Selected Week: Rs {sel_w_total:.2f}",
        f"  Previous Week ({last_w_start} to {last_w_end}): Rs {last_w_total:.2f}",
        f"  Selected Month ({year:04d}-{month:02d}): Rs {month_total:.2f}",
        "------------------------------------------------------------",
        "SPENDING INSIGHTS (SELECTED MONTH)",
        f"  Spent Mostly On: {top_item_label}",
        f"  Most Expensive Single Item: {high_label}",
        f"  Least Expensive Single Item: {low_label}",
        f"  Highest Spending Day: {top_day_label}",
        f"  Highest Spending Week: {top_week_summary}",
        "------------------------------------------------------------",
        "WEEK-BY-WEEK BREAKDOWN",
    ]

    if week_totals:
        for label, tot in week_totals:
            lines.append(f"  {label}: Rs {tot:.2f}")
    else:
        lines.append("  No expenses recorded in this month.")

    lines.extend([
        "------------------------------------------------------------",
        "ALL EXPENSES IN SELECTED MONTH",
    ])

    if month_items:
        for x in month_items:
            d_part = (x["created_at"] or "")[:10]
            lines.append(f"  {d_part} | {x['item']} | Rs {x['amount']:.2f}")
    else:
        lines.append("  No itemized expenses.")

    pdf_bytes = build_simple_pdf(lines)
    filename = f"expense-report-{year:04d}-{month:02d}.pdf"

    # Backup generated PDF report to S3 when running on AWS
    if s3_client and S3_BUCKET:
        try:
            s3_client.put_object(
                Bucket=S3_BUCKET,
                Key=f"reports/{filename}",
                Body=pdf_bytes,
                ContentType="application/pdf",
            )
        except Exception as exc:
            logger.warning(f"S3 backup failed: {exc}")

    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
