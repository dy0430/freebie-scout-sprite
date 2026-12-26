#!/usr/bin/env python3
"""Freebie Scout — Ugly Sweater Edition.

A personal agent that lives on a Fly.io Sprite and hunts free stuff that is
actually claimable. It calls the GitHub API through a Sprites connector, so
the GitHub token never enters this Sprite: the gateway attaches it.

Every candidate is run through four gates before it is reported:
  1. Card gate   — does it demand a credit card?
  2. KYC gate    — does it demand identity verification?
  3. Payout gate — can a person actually collect / use the value?
  4. Expiry gate — is it still alive, or already rotting?

Stdlib only. Serves on :8080 as the Sprite's `http` service.
"""
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8080"))
CACHE = {"at": 0, "data": None}
CACHE_TTL = 600

QUERIES = [
    ("free tier", "free tier in:name,description stars:>50"),
    ("awesome free", "awesome free in:name stars:>200"),
    ("free api", "free api in:name,description stars:>100"),
    ("free credits", "free credits in:description stars:>20"),
]

CARD_WORDS = ["credit card required", "card required", "billing required",
              "payment method required", "add a card", "credit-card"]
KYC_WORDS = ["kyc", "identity verification", "verify your identity",
             "passport required", "government id"]
PAYOUT_WORDS = ["free", "no credit card", "no card", "open source",
                "self-host", "self host", "mit license"]
ROT_WORDS = ["deprecated", "archived", "unmaintained", "no longer maintained",
             "discontinued", "shut down", "sunset"]


def gateway_base(provider="github"):
    """Find the connector gateway URL for this Sprite, or None.

    Tries `sprite-env connectors find` (Sprites 2), then the gateway list
    endpoints for both generations. Returns (base_url, via) .
    """
    try:
        out = subprocess.run(
            ["sprite-env", "connectors", "find", provider, "--json"],
            capture_output=True, text=True, timeout=20)
        if out.returncode == 0 and out.stdout.strip():
            data = json.loads(out.stdout)
            base = _dig_gateway(data)
            if base:
                return base, "sprite-env connectors find"
    except Exception:
        pass
    for url in ("http://sprite.internal/v1/gateway/list",
                "https://api.sprites.dev/v1/gateway/list"):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            base = _dig_gateway(data, provider)
            if base:
                return base, url
        except Exception:
            continue
    return None, None


def _dig_gateway(data, provider="github"):
    """Pull gateway_base_url for `provider` out of assorted list shapes."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            prov = str(node.get("provider", "")).lower()
            base = node.get("gateway_base_url") or node.get("gateway_url")
            if base and (not prov or provider in prov):
                found.append(base)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return found[0].rstrip("/") if found else None


def gh_get(base, path):
    url = base + path
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "freebie-scout-sprite",
    })
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def gate_check(repo):
    text = " ".join([
        repo.get("name", ""), repo.get("description") or "",
        " ".join(repo.get("topics") or []),
    ]).lower()
    pushed = repo.get("pushed_at") or ""
    stale_days = None
    try:
        dt = datetime.strptime(pushed, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
        stale_days = (datetime.now(timezone.utc) - dt).days
    except Exception:
        pass
    gates = {
        "card": not any(w in text for w in CARD_WORDS),
        "kyc": not any(w in text for w in KYC_WORDS),
        "payout": any(w in text for w in PAYOUT_WORDS),
        "expiry": (stale_days is not None and stale_days < 365
                   and not any(w in text for w in ROT_WORDS)
                   and not repo.get("archived")),
    }
    score = sum(gates.values()) * 25
    stars = repo.get("stargazers_count", 0)
    if stars > 1000:
        score += 10
    elif stars > 200:
        score += 5
    if stale_days is not None and stale_days < 30:
        score += 10
    elif stale_days is not None and stale_days < 90:
        score += 5
    return gates, score, stale_days


def scout():
    now = time.time()
    if CACHE["data"] and now - CACHE["at"] < CACHE_TTL:
        return CACHE["data"]
    base, via = gateway_base("github")
    mode = "connector"
    if not base:
        base, via, mode = "https://api.github.com", "public API (no connector yet)", "public"
    who = None
    try:
        me = gh_get(base, "/user")
        who = me.get("login")
    except Exception:
        who = None
    items, seen, errors = [], set(), []
    for label, q in QUERIES:
        try:
            path = "/search/repositories?" + urllib.parse.urlencode(
                {"q": q, "sort": "updated", "order": "desc", "per_page": 8})
            data = gh_get(base, path)
            for repo in data.get("items", []):
                if repo["full_name"] in seen:
                    continue
                seen.add(repo["full_name"])
                gates, score, stale = gate_check(repo)
                items.append({
                    "name": repo["full_name"],
                    "url": repo["html_url"],
                    "desc": (repo.get("description") or "")[:220],
                    "stars": repo.get("stargazers_count", 0),
                    "pushed_at": repo.get("pushed_at"),
                    "stale_days": stale,
                    "license": (repo.get("license") or {}).get("spdx_id"),
                    "query": label,
                    "gates": gates,
                    "score": score,
                    "verdict": ("CLAIMABLE" if all(gates.values())
                                else "check gates"),
                })
        except Exception as e:
            errors.append(f"{label}: {type(e).__name__}")
    items.sort(key=lambda x: -x["score"])
    result = {
        "agent": "Freebie Scout — Ugly Sweater Edition",
        "lives_on": "Fly.io Sprite freebie-scout",
        "connector": {"provider": "github", "mode": mode, "via": via,
                      "authenticated_as": who,
                      "token_on_sprite": False},
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "gates": ["card", "kyc", "payout", "expiry"],
        "count": len(items),
        "claimable": sum(1 for i in items if i["verdict"] == "CLAIMABLE"),
        "errors": errors,
        "items": items[:24],
    }
    CACHE.update(at=now, data=result)
    return result


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Freebie Scout — Ugly Sweater Edition</title>
<style>
body{margin:0;font-family:ui-monospace,Menlo,monospace;color:#fff8e7;
background:repeating-linear-gradient(45deg,#7a0c0c 0 28px,#0d5c2e 28px 56px,#7a0c0c 56px 84px,#f4d35e 84px 92px)}
.wrap{max-width:880px;margin:0 auto;padding:28px 16px 60px}
h1{font-size:clamp(28px,6vw,52px);margin:0;text-shadow:3px 3px 0 #0d5c2e}
.sub{background:#123524;border:3px dashed #f4d35e;border-radius:14px;padding:14px 16px;margin:16px 0;line-height:1.55}
.card{background:#fff8e7;color:#231f20;border-radius:14px;padding:14px 16px;margin:12px 0;
box-shadow:6px 6px 0 rgba(0,0,0,.35)}
.card a{color:#7a0c0c;font-weight:700;word-break:break-all}
.meta{font-size:13px;opacity:.85;margin-top:6px;line-height:1.6}
.gate{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;margin-right:6px}
.ok{background:#0d5c2e;color:#fff}.bad{background:#b00020;color:#fff}
.score{float:right;font-size:26px;font-weight:800;color:#0d5c2e}
button{font:inherit;font-weight:800;background:#f4d35e;border:3px solid #231f20;
border-radius:999px;padding:10px 20px;cursor:pointer}
</style></head><body><div class="wrap">
<h1>🎄 Freebie Scout</h1>
<div class="sub"><b>Ugly Sweater Edition.</b> A personal agent living on a
Fly.io Sprite. It hunts free stuff through the <b>GitHub connector</b> —
the token never enters this Sprite — and only reports what passes four
gates: <b>no card · no KYC · actually collectable · not expired</b>.
<br><span id="conn">waking the scout…</span></div>
<button onclick="load(true)">🧦 Scout again</button>
<div id="list"></div>
<p class="sub">JSON for agents: <a href="/api/scout" style="color:#f4d35e">/api/scout</a>
· Built during Fly.io Hack-mas 2026.</p>
</div><script>
async function load(force){
 document.getElementById('list').innerHTML='<div class="card">scouting…</div>';
 const r=await fetch('/api/scout'+(force?'?fresh=1':''));const d=await r.json();
 const c=d.connector;
 document.getElementById('conn').textContent=
  'connector: github via '+c.mode+(c.authenticated_as?' · authenticated as '+c.authenticated_as:'')
  +' · token on sprite: NO · '+d.claimable+'/'+d.count+' claimable · '+d.generated_at;
 document.getElementById('list').innerHTML=d.items.map(i=>
  `<div class="card"><span class="score">${i.score}</span>
   <a href="${i.url}">${i.name}</a> ${i.verdict==='CLAIMABLE'?'✅':'⚠️'}
   <div>${i.desc||''}</div><div class="meta">⭐ ${i.stars} · pushed ${i.pushed_at||'?'}
   · ${i.license||'no license'} · found via “${i.query}”<br>`+
   Object.entries(i.gates).map(([k,v])=>`<span class="gate ${v?'ok':'bad'}">${v?'✓':'✗'} ${k}</span>`).join('')
   +'</div></div>').join('')||'<div class="card">nothing found — the scout is napping</div>';
}
load(false);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_body(self, body, ctype):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/healthz":
            self.send_body('{"ok":true}', "application/json")
        elif path == "/api/scout":
            if "fresh=1" in self.path:
                CACHE["at"] = 0
            self.send_body(json.dumps(scout(), ensure_ascii=False, indent=1),
                           "application/json; charset=utf-8")
        elif path == "/":
            self.send_body(PAGE, "text/html; charset=utf-8")
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"not found")


if __name__ == "__main__":
    print(f"freebie-scout listening on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
