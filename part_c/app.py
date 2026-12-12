"""Daily Brew support tool — "Where is my order?"

Loads data/orders.csv + data/tickets.csv into SQLite (orders.db) with indexes,
then provides:

  CLI:
    python app.py search <phone|order_id|awb>   # all orders for a customer, newest first
    python app.py replies                        # open tickets + latest order + suggested reply
    python app.py flags                          # stale shipments + multi-ticket customers
    python app.py serve                          # alias for --web

  Web UI:
    python app.py --web   ->  http://localhost:8000

Suggested replies are editable in the web UI before "sending" (marks ticket resolved).
"""

import csv
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
DB_PATH = os.path.join(HERE, "orders.db")

STALE_DAYS = 7

REPLY_TEMPLATES = {
    "packed": ("Hi {name}! Your order {order_id} is packed and will ship within "
               "1-2 business days. You'll get tracking details by SMS/email once "
               "it ships. Thanks for your patience!"),
    "shipped": ("Hi {name}! Good news — your order {order_id} has shipped via "
                "{courier} (AWB {awb}). Delivery usually takes 3-7 business days. "
                "Track it here: dailybrew.in/track. Sorry for the wait!"),
    "out_for_delivery": ("Hi {name}! Your order {order_id} is out for delivery "
                         "today via {courier}. Please keep your phone handy — "
                         "the delivery partner may call. Enjoy your coffee!"),
    "delivered": ("Hi {name}! Your order {order_id} was delivered on {date}. "
                  "Hope you love it! If anything is wrong, just reply here."),
    "returned": ("Hi {name}! We saw order {order_id} was returned to us. "
                 "Could you tell us what happened? We'll make it right — "
                 "replacement or refund, your choice."),
    "cancelled": ("Hi {name}! Your order {order_id} was cancelled. If this was "
                  "a mistake, reply here and we'll help you reorder."),
    "default": ("Hi {name}! Thanks for reaching out about order {order_id}. "
                "Our support team is checking this for you and will update "
                "shortly. Orders ship in 1-2 business days; delivery takes "
                "3-7 business days."),
}


# ---------------------------------------------------------------------------
# DB layer
# ---------------------------------------------------------------------------

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(force=False):
    if force and os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    conn = get_db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS orders (
        order_id TEXT PRIMARY KEY,
        customer_phone TEXT NOT NULL,
        customer_name TEXT,
        created_at TEXT NOT NULL,
        status TEXT NOT NULL,
        courier TEXT,
        awb TEXT,
        pincode TEXT,
        items TEXT,
        total INTEGER
    );
    CREATE TABLE IF NOT EXISTS tickets (
        ticket_id TEXT PRIMARY KEY,
        customer_phone TEXT NOT NULL,
        created_at TEXT NOT NULL,
        channel TEXT,
        message TEXT,
        status TEXT NOT NULL DEFAULT 'open',
        reply TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_orders_phone ON orders(customer_phone);
    CREATE INDEX IF NOT EXISTS idx_orders_awb ON orders(awb);
    CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
    CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at);
    CREATE INDEX IF NOT EXISTS idx_tickets_phone ON tickets(customer_phone);
    CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);
    """)
    # reload CSVs if tables are empty (or --rebuild)
    n = conn.execute("SELECT COUNT(*) c FROM orders").fetchone()["c"]
    if n == 0:
        _load_csvs(conn)
    conn.commit()
    return conn


def _load_csvs(conn):
    with open(os.path.join(DATA_DIR, "orders.csv"), newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            conn.execute(
                "INSERT OR REPLACE INTO orders VALUES (?,?,?,?,?,?,?,?,?,?)",
                (row["order_id"], row["customer_phone"], row["customer_name"],
                 row["created_at"], row["status"], row["courier"], row["awb"],
                 row["pincode"], row["items"], int(row["total"])))
    with open(os.path.join(DATA_DIR, "tickets.csv"), newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            conn.execute(
                "INSERT OR REPLACE INTO tickets VALUES (?,?,?,?,?,?,NULL)",
                (row["ticket_id"], row["customer_phone"], row["created_at"],
                 row["channel"], row["message"], row["status"]))


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

def search_orders(conn, query):
    """Look up by phone, order_id, or AWB. Returns matching orders, newest first."""
    q = query.strip()
    rows = conn.execute(
        """SELECT * FROM orders
           WHERE customer_phone = ? OR order_id = ? OR awb = ? OR order_id LIKE ?
           ORDER BY created_at DESC""",
        (q, q.upper(), q.upper(), f"%{q.upper()}%")).fetchall()
    # if nothing matched and query looks like digits, try partial phone match
    if not rows and q.isdigit():
        rows = conn.execute(
            "SELECT * FROM orders WHERE customer_phone LIKE ? ORDER BY created_at DESC",
            (f"%{q}",)).fetchall()
    return rows


def latest_order_for(conn, phone):
    return conn.execute(
        "SELECT * FROM orders WHERE customer_phone = ? ORDER BY created_at DESC LIMIT 1",
        (phone,)).fetchone()


def open_tickets(conn):
    return conn.execute(
        "SELECT * FROM tickets WHERE status = 'open' ORDER BY created_at").fetchall()


def suggest_reply(order):
    if order is None:
        return ("Hi! Thanks for reaching out. We couldn't find an order linked to "
                "your number — could you share your order ID? Our team will help "
                "you right away.")
    status = order["status"]
    template = REPLY_TEMPLATES.get(status, REPLY_TEMPLATES["default"])
    return template.format(
        name=order["customer_name"].split()[0] if order["customer_name"] else "there",
        order_id=order["order_id"],
        courier=order["courier"] or "the courier",
        awb=order["awb"] or "shared once dispatched",
        date=order["created_at"][:10],
    )


def ticket_worklist(conn):
    """Each open ticket + customer's latest order + suggested reply."""
    out = []
    for t in open_tickets(conn):
        order = latest_order_for(conn, t["customer_phone"])
        out.append({
            "ticket": dict(t),
            "latest_order": dict(order) if order else None,
            "suggested_reply": suggest_reply(order),
        })
    return out


def stale_shipments(conn, days=STALE_DAYS):
    """Orders shipped/out_for_delivery more than `days` ago, still not delivered."""
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    return conn.execute(
        """SELECT * FROM orders
           WHERE status IN ('shipped','out_for_delivery') AND created_at < ?
           ORDER BY created_at""",
        (cutoff,)).fetchall()


def multi_ticket_customers(conn):
    return conn.execute(
        """SELECT customer_phone, COUNT(*) c FROM tickets
           WHERE status = 'open' GROUP BY customer_phone HAVING c > 1""").fetchall()


def flags(conn):
    stale = stale_shipments(conn)
    multi = multi_ticket_customers(conn)
    phones = {r["customer_phone"] for r in multi}
    names = {}
    for p in phones:
        o = latest_order_for(conn, p)
        names[p] = o["customer_name"] if o else p
    return {
        "stale": [dict(r) for r in stale],
        "multi_ticket": [
            {"customer_phone": r["customer_phone"], "customer_name": names[r["customer_phone"]],
             "open_tickets": r["c"]} for r in multi],
    }


def resolve_ticket(conn, ticket_id, reply_text):
    conn.execute(
        "UPDATE tickets SET status='resolved', reply=? WHERE ticket_id=?",
        (reply_text, ticket_id))
    conn.commit()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_orders(rows):
    if not rows:
        print("  (no orders found)")
        return
    for o in rows:
        print(f"  {o['order_id']}  {o['created_at'][:10]}  {o['status']:<18} "
              f"{o['customer_name']:<16} ₹{o['total']}  {o['items']}")
        if o["awb"]:
            print(f"      AWB {o['awb']} via {o['courier']} → {o['pincode']}")


def cli(argv):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    conn = init_db()
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd = argv[0]

    if cmd == "search" and len(argv) > 1:
        rows = search_orders(conn, argv[1])
        phones = {r["customer_phone"] for r in rows}
        print(f"{len(rows)} order(s) for {len(phones)} customer(s):\n")
        _print_orders(rows)

    elif cmd == "replies":
        for item in ticket_worklist(conn):
            t, o = item["ticket"], item["latest_order"]
            print(f"\n=== {t['ticket_id']} ({t['channel']}, {t['created_at'][:10]}) ===")
            print(f"Customer: {t['customer_phone']}  |  msg: {t['message']}")
            if o:
                print(f"Latest order: {o['order_id']} [{o['status']}] {o['items']} ₹{o['total']}")
            print("Suggested reply:\n" + item["suggested_reply"])

    elif cmd == "flags":
        f = flags(conn)
        print(f"\n⚠ {len(f['stale'])} stale shipment(s) (shipped >{STALE_DAYS}d, not delivered):")
        _print_orders(f["stale"])
        print(f"\n⚠ {len(f['multi_ticket'])} customer(s) with >1 open ticket:")
        for m in f["multi_ticket"]:
            print(f"  {m['customer_phone']} ({m['customer_name']}): {m['open_tickets']} open tickets")

    elif cmd == "resolve" and len(argv) > 2:
        # resolve <ticket_id> "reply text"  — marks resolved with the (edited) reply
        resolve_ticket(conn, argv[1], argv[2])
        print(f"Resolved {argv[1]}.")

    elif cmd in ("web", "serve", "--web"):
        serve()

    else:
        print(__doc__)


# ---------------------------------------------------------------------------
# Web UI (stdlib http.server, no deps)
# ---------------------------------------------------------------------------

PAGE = """<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Daily Brew — Support</title>
<style>
body{font-family:system-ui,sans-serif;max-width:900px;margin:0 auto;padding:16px;background:#faf7f2;color:#222}
h1{color:#4a2c1a}input,textarea,button{font:inherit;padding:8px;border-radius:8px;border:1px solid #ccc}
button{background:#4a2c1a;color:#fff;border:0;cursor:pointer}
.card{background:#fff;border:1px solid #e5ddd2;border-radius:12px;padding:14px;margin:12px 0}
.order{border-left:4px solid #b98d5f;padding:6px 10px;margin:6px 0;background:#fdfbf8}
.badge{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;background:#eee}
.stale{border-left-color:#d33}.delivered{border-left-color:#3a3}.shipped{border-left-color:#36c}
.returned,.cancelled{border-left-color:#999}
textarea{width:100%;min-height:70px}
.flag{background:#fff3f3;border:1px solid #f5c6c6}
small{color:#777}
</style></head><body>
<h1>Daily Brew — Where's my order?</h1>
<input id=q placeholder="Phone / Order ID / AWB" size=40>
<button onclick="search()">Search</button>
<div id=results></div>
<h2>Open tickets</h2><div id=tickets></div>
<h2>⚠ Flags</h2><div id=flags></div>
<script>
async function j(u,o){let r=await fetch(u,o);return r.json()}
async function search(){
 let q=document.getElementById('q').value;
 let d=await j('/api/search?q='+encodeURIComponent(q));
 document.getElementById('results').innerHTML=d.orders.map(o=>`
  <div class="order ${o.status}"><b>${o.order_id}</b> · ${o.created_at.slice(0,10)} ·
  <span class=badge>${o.status}</span> ${o.customer_name} · ₹${o.total}<br>
  ${o.items}${o.awb?`<br><small>AWB ${o.awb} via ${o.courier} → ${o.pincode}</small>`:''}</div>`).join('')||'<p>No orders found.</p>';
}
async function load(){
 let t=await j('/api/tickets');
 document.getElementById('tickets').innerHTML=t.map(x=>`
  <div class=card><b>${x.ticket.ticket_id}</b> · ${x.ticket.channel} · ${x.ticket.created_at.slice(0,10)}<br>
  <i>"${x.ticket.message}"</i> — ${x.ticket.customer_phone}
  ${x.latest_order?`<br>Latest order: <b>${x.latest_order.order_id}</b> [${x.latest_order.status}] ${x.latest_order.items} ₹${x.latest_order.total}`:'<br><i>No order found for this phone</i>'}
  <br><textarea id=r-${x.ticket.ticket_id}>${x.suggested_reply.replace(/</g,'&lt;')}</textarea>
  <button onclick="resolve('${x.ticket.ticket_id}')">Send & resolve</button></div>`).join('');
 let f=await j('/api/flags');
 document.getElementById('flags').innerHTML=
  `<div class=card flag><b>${f.stale.length} stale shipment(s)</b> — shipped &gt;7 days, not delivered:<br>`+
  f.stale.map(o=>`${o.order_id} (${o.customer_name}, ${o.status}, ${o.created_at.slice(0,10)})`).join('<br>')+
  `</div><div class=card flag><b>${f.multi_ticket.length} customer(s) with &gt;1 open ticket</b><br>`+
  f.multi_ticket.map(m=>`${m.customer_name} (${m.customer_phone}): ${m.open_tickets}`).join('<br>')+`</div>`;
}
async function resolve(id){
 let txt=document.getElementById('r-'+id).value;
 await j('/api/resolve?id='+id,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({reply:txt})});
 load();
}
load();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, ctype="application/json", code=200):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        conn = init_db()
        if u.path == "/":
            self._send(PAGE, "text/html; charset=utf-8")
        elif u.path == "/api/search":
            q = parse_qs(u.query).get("q", [""])[0]
            rows = search_orders(conn, q)
            self._send(json.dumps({"orders": [dict(r) for r in rows]}, ensure_ascii=False))
        elif u.path == "/api/tickets":
            self._send(json.dumps(ticket_worklist(conn), ensure_ascii=False, default=str))
        elif u.path == "/api/flags":
            self._send(json.dumps(flags(conn), ensure_ascii=False, default=str))
        else:
            self._send("not found", "text/plain", 404)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/resolve":
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
            ticket_id = parse_qs(u.query).get("id", [""])[0]
            conn = init_db()
            resolve_ticket(conn, ticket_id, body.get("reply", ""))
            self._send('{"ok":true}')
        else:
            self._send("not found", "text/plain", 404)

    def log_message(self, *a):
        pass


def serve(port=8000):
    print(f"Support tool running → http://localhost:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    cli(sys.argv[1:])
