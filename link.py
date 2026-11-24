"""One-time page to connect your credit cards through Plaid Link.

Run on the Pi:  python link.py
Then from your laptop:  ssh -L 8080:localhost:8080 pi@<pi-address>
and open http://localhost:8080 in your browser.
"""
from flask import Flask, jsonify, request

from reimburse import config, db, plaid_api

app = Flask(__name__)

PAGE = """<!doctype html><html><head><meta name=viewport content="width=device-width,initial-scale=1">
<title>Link cards</title>
<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
<style>body{font-family:system-ui;max-width:520px;margin:40px auto;padding:0 16px}
button{font-size:16px;padding:10px 16px;margin:4px 0;cursor:pointer}li{margin:8px 0}</style></head>
<body><h2>Reimburse Bot — linked cards</h2><ul id=items>%ITEMS%</ul>
<button onclick="go(null)">+ Link a credit card</button><p id=msg></p>
<script>
async function go(itemId){
  const r = await fetch('/api/link_token',{method:'POST',headers:{'Content-Type':'application/json'},
                         body:JSON.stringify({item_id:itemId})});
  const {link_token,error} = await r.json();
  if(error){document.getElementById('msg').textContent=error;return;}
  Plaid.create({token:link_token,
    onSuccess: async (public_token, metadata) => {
      if(itemId){ await fetch('/api/relinked',{method:'POST',headers:{'Content-Type':'application/json'},
                   body:JSON.stringify({item_id:itemId})}); location.reload(); return; }
      const res = await fetch('/api/exchange',{method:'POST',headers:{'Content-Type':'application/json'},
                   body:JSON.stringify({public_token, institution: metadata.institution && metadata.institution.name})});
      const j = await res.json(); document.getElementById('msg').textContent = j.message || j.error;
      setTimeout(()=>location.reload(),1500);
    }}).open();
}
</script></body></html>"""


@app.get("/")
def index():
    conn = db.connect()
    lis = []
    for it in conn.execute("SELECT * FROM items").fetchall():
        accts = conn.execute("SELECT name, mask FROM accounts WHERE item_id=?", (it["item_id"],)).fetchall()
        names = ", ".join(f"{a['name']} ••{a['mask']}" for a in accts)
        warn = (f" ⚠️ <button onclick=\"go('{it['item_id']}')\">Re-connect</button>"
                if it["needs_relink"] else "")
        lis.append(f"<li><b>{it['institution']}</b> — {names}{warn}</li>")
    return PAGE.replace("%ITEMS%", "".join(lis) or "<li>None yet</li>")


@app.post("/api/link_token")
def link_token():
    item_id = (request.json or {}).get("item_id")
    try:
        token = None
        if item_id:
            row = db.connect().execute("SELECT access_token FROM items WHERE item_id=?", (item_id,)).fetchone()
            token = row["access_token"]
        return jsonify(link_token=plaid_api.create_link_token(token))
    except plaid_api.PlaidError as e:
        return jsonify(error=str(e)), 400


@app.post("/api/exchange")
def exchange():
    body = request.json
    access_token, item_id = plaid_api.exchange_public_token(body["public_token"])
    conn = db.connect()
    conn.execute("INSERT OR REPLACE INTO items(item_id, access_token, institution) VALUES (?,?,?)",
                 (item_id, access_token, body.get("institution") or "Bank"))
    accts = plaid_api.get_accounts(access_token)
    for a in accts:
        conn.execute("INSERT OR REPLACE INTO accounts VALUES (?,?,?,?)",
                     (a["account_id"], item_id, a.get("official_name") or a["name"], a.get("mask")))
    conn.commit()
    return jsonify(message=f"Linked {len(accts)} account(s). The bot will start watching them on its next sync.")


@app.post("/api/relinked")
def relinked():
    conn = db.connect()
    conn.execute("UPDATE items SET needs_relink=0 WHERE item_id=?", (request.json["item_id"],))
    conn.commit()
    return jsonify(ok=True)


if __name__ == "__main__":
    config.require("PLAID_CLIENT_ID", "PLAID_SECRET")
    print("Open http://localhost:8080 (through your SSH tunnel). Ctrl+C when done.")
    app.run(host="127.0.0.1", port=8080)
