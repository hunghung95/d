import json
import os
import re
import secrets
import sqlite3
import time
from typing import Optional

from flask import (
    Flask,
    Response,
    jsonify,
    make_response,
    redirect,
    render_template_string,
    request,
    send_file,
)

APP_TITLE = "Mini Sheets (Flask, runnable offline)"
DB_PATH = "sheets_app.db"
DATA_DIR = "sheets_data"
DEFAULT_ROWS = 25
DEFAULT_COLS = 12
CELL_RE = re.compile(r"^[A-Z]{1,3}[1-9]\d{0,4}$")
os.makedirs(DATA_DIR, exist_ok=True)

app = Flask(__name__)


def now_ts() -> int:
    return int(time.time())


def db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = db()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            created_at INTEGER NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions(
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS sheets(
            sheet_key TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            mode TEXT NOT NULL,
            created_by INTEGER,
            created_at INTEGER NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS permissions(
            sheet_key TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            PRIMARY KEY(sheet_key, user_id)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cell_values(
            sheet_key TEXT NOT NULL,
            cell_addr TEXT NOT NULL,
            value TEXT NOT NULL,
            updated_by INTEGER,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY(sheet_key, cell_addr)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cell_contrib(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sheet_key TEXT NOT NULL,
            cell_addr TEXT NOT NULL,
            value_num REAL NOT NULL,
            user_id INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.commit()

    c = conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
    if c == 0:
        for u, p, r in (("admin", "admin", "admin"), ("user1", "123", "user"), ("user2", "123", "user")):
            conn.execute(
                "INSERT INTO users(username,password,role,created_at) VALUES(?,?,?,?)",
                (u, p, r, now_ts()),
            )

    for key, title, mode in (
        ("demo", "Demo Realtime", "realtime"),
        ("demo_agg", "Demo Aggregation", "agg"),
    ):
        ex = conn.execute("SELECT 1 FROM sheets WHERE sheet_key=?", (key,)).fetchone()
        if not ex:
            conn.execute(
                "INSERT INTO sheets(sheet_key,title,mode,created_by,created_at) VALUES(?,?,?,?,?)",
                (key, title, mode, None, now_ts()),
            )
    conn.commit()
    conn.close()


def col_letter(n: int) -> str:
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def safe_key(name: str) -> str:
    s = "".join(ch.lower() if ch.isalnum() else "_" for ch in name.strip())
    s = "_".join(p for p in s.split("_") if p)
    return (s or "sheet")[:64]


def current_user() -> Optional[sqlite3.Row]:
    token = request.cookies.get("session", "")
    if not token:
        return None
    conn = db()
    row = conn.execute(
        "SELECT u.id,u.username,u.role FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?",
        (token,),
    ).fetchone()
    conn.close()
    return row


def require_user():
    u = current_user()
    if not u:
        return None, redirect("/login")
    return u, None


def role_for(user, sheet_key: str) -> str:
    if user["role"] == "admin":
        return "owner"
    conn = db()
    r = conn.execute(
        "SELECT role FROM permissions WHERE sheet_key=? AND user_id=?", (sheet_key, user["id"])
    ).fetchone()
    conn.close()
    return r["role"] if r else "viewer"


BASE = """
<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>{{title}}</title>
<style>
body{font-family:Arial;background:#0b1220;color:#e8eefc;margin:0} .wrap{max-width:1200px;margin:0 auto;padding:20px}
.card{background:#111a2e;border:1px solid #24314f;border-radius:12px;padding:14px;margin-bottom:14px}
input,select,button{padding:9px;border-radius:8px;border:1px solid #314165;background:#0d1629;color:#e8eefc}
button{cursor:pointer;background:#305ea8} a{color:#90b6ff}
table{border-collapse:collapse;width:100%} td,th{border:1px solid #2a3a5e;padding:6px;min-width:80px} th{background:#13203a}
.grid{overflow:auto;max-height:70vh} .row{display:flex;gap:12px;flex-wrap:wrap}
</style></head><body><div class='wrap'>{{body|safe}}</div></body></html>
"""


def page(title: str, body: str):
    return render_template_string(BASE, title=title, body=body)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return page(
            "Login",
            """
            <div class='card'><h2>Login</h2><div>Demo: admin/admin - user1/123 - user2/123</div>
            <form method='post'><p><input name='username' required placeholder='username'></p>
            <p><input name='password' type='password' required placeholder='password'></p>
            <button>Sign in</button></form>
            <p><a href='/register'>Register</a></p></div>
            """,
        )
    conn = db()
    row = conn.execute(
        "SELECT id FROM users WHERE username=? AND password=?",
        (request.form.get("username", ""), request.form.get("password", "")),
    ).fetchone()
    conn.close()
    if not row:
        return Response("Invalid credentials", status=401)
    token = secrets.token_urlsafe(24)
    conn = db()
    conn.execute("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)", (token, row["id"], now_ts()))
    conn.commit()
    conn.close()
    resp = make_response(redirect("/"))
    resp.set_cookie("session", token, httponly=True, samesite="Lax")
    return resp


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return page(
            "Register",
            """
            <div class='card'><h2>Register</h2><form method='post'>
            <p><input name='username' required></p><p><input type='password' name='password' required></p>
            <button>Create account</button></form><p><a href='/login'>Back</a></p></div>
            """,
        )
    try:
        conn = db()
        conn.execute(
            "INSERT INTO users(username,password,role,created_at) VALUES(?,?,?,?)",
            (request.form["username"], request.form["password"], "user", now_ts()),
        )
        conn.commit()
        conn.close()
    except sqlite3.IntegrityError:
        return Response("Username exists", status=409)
    return redirect("/login")


@app.route("/logout")
def logout():
    token = request.cookies.get("session", "")
    if token:
        conn = db()
        conn.execute("DELETE FROM sessions WHERE token=?", (token,))
        conn.commit()
        conn.close()
    resp = make_response(redirect("/login"))
    resp.delete_cookie("session")
    return resp


@app.route("/")
def home():
    user, redir = require_user()
    if redir:
        return redir
    conn = db()
    sheets = conn.execute("SELECT sheet_key,title,mode FROM sheets ORDER BY created_at DESC").fetchall()
    conn.close()
    cards = []
    for s in sheets:
        href = f"/sheet/realtime/{s['sheet_key']}" if s["mode"] == "realtime" else f"/sheet/agg/{s['sheet_key']}"
        cards.append(f"<div class='card'><b>{s['title']}</b> ({s['mode']})<br><small>{s['sheet_key']}</small><p><a href='{href}'>Open</a></p></div>")
    body = f"""
    <div class='card'><b>{APP_TITLE}</b><span style='float:right'>User: {user['username']} | <a href='/logout'>Logout</a></span></div>
    <div class='row'>
      <div class='card' style='min-width:320px'>
        <h3>Create sheet</h3>
        <form method='post' action='/sheet/create'>
          <p><input name='title' required placeholder='Title'></p>
          <p><select name='mode'><option value='realtime'>realtime</option><option value='agg'>agg</option></select></p>
          <p><button>Create</button></p>
        </form>
      </div>
      <div style='flex:1'>{''.join(cards) if cards else '<div class="card">No sheets</div>'}</div>
    </div>
    """
    return page("Home", body)


@app.route("/sheet/create", methods=["POST"])
def create_sheet():
    user, redir = require_user()
    if redir:
        return redir
    title = request.form.get("title", "").strip()
    mode = request.form.get("mode", "realtime").strip()
    if not title or mode not in ("realtime", "agg"):
        return Response("Bad request", status=400)
    key = f"{safe_key(title)}_{secrets.token_hex(3)}"
    conn = db()
    conn.execute(
        "INSERT INTO sheets(sheet_key,title,mode,created_by,created_at) VALUES(?,?,?,?,?)",
        (key, title, mode, user["id"], now_ts()),
    )
    conn.execute(
        "INSERT INTO permissions(sheet_key,user_id,role) VALUES(?,?,?)",
        (key, user["id"], "owner"),
    )
    conn.commit()
    conn.close()
    return redirect("/")


@app.route("/api/realtime/<sheet_key>")
def api_realtime(sheet_key: str):
    user, redir = require_user()
    if redir:
        return jsonify({"error": "unauthorized"}), 401
    conn = db()
    rows = conn.execute(
        "SELECT cell_addr,value,updated_at FROM cell_values WHERE sheet_key=?", (sheet_key,)
    ).fetchall()
    conn.close()
    return jsonify({"values": [{"cell": r["cell_addr"], "value": r["value"], "ts": r["updated_at"]} for r in rows]})


@app.route("/api/realtime/<sheet_key>/edit", methods=["POST"])
def api_edit(sheet_key: str):
    user, redir = require_user()
    if redir:
        return jsonify({"error": "unauthorized"}), 401
    if role_for(user, sheet_key) == "viewer":
        return jsonify({"error": "forbidden"}), 403
    payload = request.get_json(silent=True) or {}
    cell = (payload.get("cell") or "").upper().strip()
    value = str(payload.get("value") or "")
    if not CELL_RE.match(cell):
        return jsonify({"error": "invalid_cell"}), 400
    conn = db()
    conn.execute(
        """
        INSERT INTO cell_values(sheet_key,cell_addr,value,updated_by,updated_at)
        VALUES(?,?,?,?,?)
        ON CONFLICT(sheet_key,cell_addr)
        DO UPDATE SET value=excluded.value,updated_by=excluded.updated_by,updated_at=excluded.updated_at
        """,
        (sheet_key, cell, value, user["id"], now_ts()),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/sheet/realtime/<sheet_key>")
def realtime_page(sheet_key: str):
    user, redir = require_user()
    if redir:
        return redir
    role = role_for(user, sheet_key)
    editable = role != "viewer"

    header = "".join(f"<th>{col_letter(c)}</th>" for c in range(1, DEFAULT_COLS + 1))
    rows = []
    for r in range(1, DEFAULT_ROWS + 1):
        tds = [f"<th>{r}</th>"]
        for c in range(1, DEFAULT_COLS + 1):
            addr = f"{col_letter(c)}{r}"
            attr = "contenteditable='true'" if editable else ""
            tds.append(f"<td {attr} data-cell='{addr}'></td>")
        rows.append("<tr>" + "".join(tds) + "</tr>")

    body = f"""
    <div class='card'><a href='/'>Home</a> | Realtime: <b>{sheet_key}</b> | Role: {role}</div>
    <div class='card grid'><table id='tbl'><thead><tr><th>#</th>{header}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
    <script>
    const sheet={json.dumps(sheet_key)}; const canEdit={str(editable).lower()};
    function cellEl(a){{ return document.querySelector(`td[data-cell="${{a}}"]`); }}
    async function loadVals(){{
      const r = await fetch(`/api/realtime/${{sheet}}`); if(!r.ok) return;
      const d = await r.json();
      (d.values||[]).forEach(v=>{{ const el=cellEl(v.cell); if(el && el!==document.activeElement) el.innerText=v.value||''; }});
    }}
    document.getElementById('tbl').addEventListener('blur', async (e)=>{{
      if(!canEdit) return; const td=e.target.closest('td[data-cell]'); if(!td) return;
      await fetch(`/api/realtime/${{sheet}}/edit`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{cell:td.dataset.cell,value:td.innerText}})}});
      loadVals();
    }}, true);
    loadVals(); setInterval(loadVals, 1200);
    </script>
    """
    return page("Realtime", body)


@app.route("/sheet/agg/<sheet_key>")
def agg_page(sheet_key: str):
    user, redir = require_user()
    if redir:
        return redir
    role = role_for(user, sheet_key)
    can_edit = role != "viewer"

    conn = db()
    sums = conn.execute(
        "SELECT cell_addr, SUM(value_num) s FROM cell_contrib WHERE sheet_key=? GROUP BY cell_addr", (sheet_key,)
    ).fetchall()
    conn.close()
    sum_map = {r["cell_addr"]: r["s"] for r in sums}

    header = "".join(f"<th>{col_letter(c)}</th>" for c in range(1, DEFAULT_COLS + 1))
    rows = []
    for r in range(1, DEFAULT_ROWS + 1):
        tds = [f"<th>{r}</th>"]
        for c in range(1, DEFAULT_COLS + 1):
            addr = f"{col_letter(c)}{r}"
            tds.append(f"<td data-cell='{addr}'>{sum_map.get(addr,'')}</td>")
        rows.append("<tr>" + "".join(tds) + "</tr>")

    body = f"""
    <div class='card'><a href='/'>Home</a> | Aggregation: <b>{sheet_key}</b> | Role: {role}</div>
    <div class='row'>
      <div class='card' style='min-width:320px'>
        <form method='post' action='/sheet/agg/{sheet_key}/contribute'>
          <p><input name='cell' id='cell' placeholder='B5' required></p>
          <p><input name='value' placeholder='10.5' required></p>
          <p><button {'disabled' if not can_edit else ''}>+ Add contribution</button></p>
        </form>
      </div>
      <div class='card grid' style='flex:1'><table id='aggt'><thead><tr><th>#</th>{header}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
    </div>
    <script>
      document.getElementById('aggt').addEventListener('click', e=>{{ const td=e.target.closest('td[data-cell]'); if(td) document.getElementById('cell').value=td.dataset.cell; }});
    </script>
    """
    return page("Aggregation", body)


@app.route("/sheet/agg/<sheet_key>/contribute", methods=["POST"])
def agg_contribute(sheet_key: str):
    user, redir = require_user()
    if redir:
        return redir
    if role_for(user, sheet_key) == "viewer":
        return Response("No permission", status=403)
    cell = request.form.get("cell", "").upper().strip()
    if not CELL_RE.match(cell):
        return Response("Invalid cell", status=400)
    try:
        value = float(request.form.get("value", ""))
    except ValueError:
        return Response("Invalid number", status=400)
    conn = db()
    conn.execute(
        "INSERT INTO cell_contrib(sheet_key,cell_addr,value_num,user_id,created_at) VALUES(?,?,?,?,?)",
        (sheet_key, cell, value, user["id"], now_ts()),
    )
    conn.commit()
    conn.close()
    return redirect(f"/sheet/agg/{sheet_key}")


@app.route("/sheet/delete/<sheet_key>")
def delete_sheet(sheet_key: str):
    user, redir = require_user()
    if redir:
        return redir
    if user["role"] != "admin" and role_for(user, sheet_key) != "owner":
        return Response("No permission", status=403)
    conn = db()
    conn.execute("DELETE FROM sheets WHERE sheet_key=?", (sheet_key,))
    conn.execute("DELETE FROM permissions WHERE sheet_key=?", (sheet_key,))
    conn.execute("DELETE FROM cell_values WHERE sheet_key=?", (sheet_key,))
    conn.execute("DELETE FROM cell_contrib WHERE sheet_key=?", (sheet_key,))
    conn.commit()
    conn.close()
    return redirect("/")


@app.route("/healthz")
def healthz():
    return jsonify({"ok": True, "app": APP_TITLE})


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
