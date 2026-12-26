import json
import os
import sqlite3
from collections import Counter
from flask import Blueprint, request

dashboard = Blueprint("dashboard", __name__)

DB_PATH = "data/expenses.db"
LOG_PATH = "data/app.log"


def check_health():
    try:
        con = sqlite3.connect(DB_PATH)
        con.execute("SELECT 1 FROM expenses LIMIT 1")
        con.close()
        return True, "Database reachable and queryable"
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
        return render_health_page(ok, detail), (200 if ok else 503)
    return payload, (200 if ok else 503)


@dashboard.route("/health/view")
def health_view():
    ok, detail = check_health()
    return render_health_page(ok, detail), (200 if ok else 503)


def render_health_page(ok: bool, detail: str) -> str:
    badge_bg = "#ecfdf5" if ok else "#fef2f2"
    badge_fg = "#047857" if ok else "#dc2626"
    dot_color = "#10b981" if ok else "#ef4444"
    status_text = "Healthy" if ok else "Unhealthy"

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Health Status</title>
  <style>
    :root {{
      --bg: #f4f6f9;
      --surface: #ffffff;
      --text: #1e293b;
      --muted: #64748b;
      --border: #e2e8f0;
      --primary: #4f46e5;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      display: flex;
      justify-content: center;
      align-items: flex-start;
      padding: 48px 16px;
    }}
    .card {{
      width: 100%;
      max-width: 560px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 28px;
      box-shadow: 0 10px 25px rgba(15, 23, 42, 0.06);
    }}
    .topbar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 22px;
    }}
    h1 {{ font-size: 1.45rem; letter-spacing: -0.02em; }}
    .nav {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .btn {{
      text-decoration: none;
      padding: 8px 14px;
      border-radius: 10px;
      font-size: 0.88rem;
      font-weight: 600;
      background: var(--primary);
      color: #fff;
    }}
    .btn.secondary {{
      background: #f8fafc;
      color: var(--text);
      border: 1px solid var(--border);
    }}
    .status-banner {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 18px 20px;
      border-radius: 14px;
      background: {badge_bg};
      color: {badge_fg};
      margin-bottom: 18px;
    }}
    .status-left {{
      display: flex;
      align-items: center;
      gap: 12px;
      font-size: 1.15rem;
      font-weight: 700;
    }}
    .dot {{
      width: 12px;
      height: 12px;
      border-radius: 999px;
      background: {dot_color};
      box-shadow: 0 0 0 5px color-mix(in srgb, {dot_color} 22%, transparent);
    }}
    .rows {{ display: flex; flex-direction: column; gap: 10px; }}
    .row {{
      display: flex;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 14px;
      border-radius: 10px;
      background: #f8fafc;
      border: 1px solid var(--border);
      font-size: 0.92rem;
    }}
    .label {{ color: var(--muted); font-weight: 600; }}
    .val {{ font-weight: 600; text-align: right; }}
  </style>
</head>
<body>
  <main class="card">
    <div class="topbar">
      <h1>Health Status</h1>
      <nav class="nav">
        <a class="btn secondary" href="/">+ Add Today</a>
        <a class="btn secondary" href="/tracker">Tracker</a>
        <a class="btn" href="/dashboard">Dashboard</a>
      </nav>
    </div>

    <div class="status-banner">
      <div class="status-left">
        <span class="dot"></span>
        <span>{status_text}</span>
      </div>
      <span style="font-size:0.85rem;font-weight:700;">HTTP {"200" if ok else "503"}</span>
    </div>

    <div class="rows">
      <div class="row"><span class="label">Database</span><span class="val">{"Connected" if ok else "Unavailable"}</span></div>
      <div class="row"><span class="label">Detail</span><span class="val">{detail}</span></div>
      <div class="row"><span class="label">Raw JSON</span><span class="val"><a href="/health" style="color:var(--primary);">/health</a></span></div>
    </div>
  </main>
</body>
</html>"""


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

    logs = [x for x in logs if x.get("path") not in ("/health", "/health/view", "/dashboard")]
    total = len(logs)
    errors = sum(x.get("status", 0) >= 400 for x in logs)
    five_xx = sum(x.get("status", 0) >= 500 for x in logs)
    rate = round(errors / total * 100, 1) if total else 0
    avg = round(sum(x.get("ms", 0) for x in logs) / total, 2) if total else 0
    methods = Counter(x.get("method", "UNKNOWN") for x in logs)

    ok, _ = check_health()
    health_pill = (
        '<a class="pill ok" href="/health/view">● Healthy</a>'
        if ok
        else '<a class="pill err" href="/health/view">● Unhealthy</a>'
    )

    method_rows = (
        "".join(
            f'<div class="method-row"><span>{m}</span><strong>{c}</strong></div>'
            for m, c in sorted(methods.items())
        )
        or '<p class="muted">No logged API requests yet.</p>'
    )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Expense Service Dashboard</title>
  <style>
    :root {{
      --bg: #f4f6f9;
      --surface: #ffffff;
      --text: #1e293b;
      --muted: #64748b;
      --border: #e2e8f0;
      --primary: #4f46e5;
      --radius: 12px;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 36px 16px;
    }}
    .wrap {{
      max-width: 820px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }}
    .topbar {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 20px 24px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 12px;
      box-shadow: 0 10px 25px rgba(15, 23, 42, 0.05);
    }}
    h1 {{ font-size: 1.45rem; letter-spacing: -0.02em; }}
    .nav {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
    .btn {{
      text-decoration: none;
      padding: 8px 14px;
      border-radius: 10px;
      font-size: 0.88rem;
      font-weight: 600;
      background: var(--primary);
      color: #fff;
    }}
    .btn.secondary {{
      background: #f8fafc;
      color: var(--text);
      border: 1px solid var(--border);
    }}
    .pill {{
      text-decoration: none;
      padding: 7px 12px;
      border-radius: 999px;
      font-size: 0.82rem;
      font-weight: 700;
    }}
    .pill.ok {{ background: #ecfdf5; color: #047857; }}
    .pill.err {{ background: #fef2f2; color: #dc2626; }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 12px;
    }}
    .stat {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 18px;
      box-shadow: 0 6px 18px rgba(15, 23, 42, 0.04);
    }}
    .stat .label {{
      font-size: 0.78rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--muted);
      margin-bottom: 8px;
    }}
    .stat .value {{
      font-size: 1.55rem;
      font-weight: 700;
      font-variant-numeric: tabular-nums;
    }}
    .section {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 22px 24px;
      box-shadow: 0 6px 18px rgba(15, 23, 42, 0.04);
    }}
    .section h2 {{ font-size: 1.08rem; margin-bottom: 14px; }}
    .methods {{ display: flex; flex-direction: column; gap: 8px; }}
    .method-row {{
      display: flex;
      justify-content: space-between;
      padding: 10px 14px;
      border-radius: 10px;
      background: #f8fafc;
      border: 1px solid var(--border);
      font-size: 0.92rem;
    }}
    .muted {{ color: var(--muted); font-size: 0.9rem; }}
    @media (max-width: 700px) {{
      .grid {{ grid-template-columns: repeat(2, 1fr); }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <h1>Expense Service Dashboard</h1>
      <nav class="nav">
        {health_pill}
        <a class="btn secondary" href="/">+ Add Today</a>
        <a class="btn secondary" href="/tracker">Tracker</a>
      </nav>
    </header>

    <section class="grid">
      <div class="stat">
        <div class="label">Requests</div>
        <div class="value">{total}</div>
      </div>
      <div class="stat">
        <div class="label">Error Rate</div>
        <div class="value">{rate}%</div>
      </div>
      <div class="stat">
        <div class="label">5xx Errors</div>
        <div class="value">{five_xx}</div>
      </div>
      <div class="stat">
        <div class="label">Avg Latency</div>
        <div class="value">{avg} ms</div>
      </div>
    </section>

    <section class="section">
      <h2>Requests by Method</h2>
      <div class="methods">{method_rows}</div>
    </section>
  </div>
</body>
</html>"""