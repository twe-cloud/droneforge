#!/usr/bin/env python3
"""Put the droneforge-route Worker on the kupelekanatu.com zone so
/droneforge (and /droneforge/*) proxy to the droneforge-game Pages project.
The portal's own Pages site is untouched."""
import json, sys, urllib.request, urllib.error, uuid
sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response

ACCOUNT = "1fe79674ba6620b83abc46b81a92b356"
ZONE = "dd4553ed46885e48e7fb9b7bb21aa2cb"
BASE = "https://api.cloudflare.com/client/v4"
SCRIPT = "droneforge-route"

WORKER_JS = """// droneforge-route — serves the Droneforge game build at
// kupelekanatu.com/droneforge by proxying the droneforge-game Pages project.
// The portal's own site (kupelekanatu-com Pages) is untouched.
export default {
  async fetch(request) {
    const url = new URL(request.url);
    const rest = url.pathname.slice("/droneforge".length) || "/";
    const target = "https://droneforge-game.pages.dev" + rest + url.search;
    const resp = await fetch(target, { method: request.method, headers: request.headers });
    const out = new Response(resp.body, resp);
    out.headers.set("X-Droneforge-Source", "droneforge-game Pages via route worker");
    return out;
  },
};
"""

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a): raise RuntimeError("redirect refused")

def api(method, path, data=None, ctype=None):
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if ctype: req.add_header("Content-Type", ctype)
    add_surrogate_to_request(req, "custom.cloudflare", allowed_hosts=["api.cloudflare.com"])
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=60) as resp:
            return read_json_response(resp)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try: return json.loads(body)
        except Exception: return {"http_error": e.code, "body": body[:400]}

def main():
    # existing routes (do not clobber)
    routes = api("GET", f"/zones/{ZONE}/workers/routes")
    existing = {r.get("pattern") for r in (routes.get("result") or [])}
    print("existing routes:", sorted(existing))

    # upload the worker script (multipart, ES module)
    boundary = "----cfworker" + uuid.uuid4().hex
    meta = json.dumps({"main_module": "worker.js", "compatibility_date": "2024-11-01"})
    parts = []
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n{meta}\r\n")
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"worker.js\"; filename=\"worker.js\"\r\nContent-Type: application/javascript+module\r\n\r\n{WORKER_JS}\r\n")
    body = ("".join(parts) + f"--{boundary}--\r\n").encode()
    up = api("PUT", f"/accounts/{ACCOUNT}/workers/scripts/{SCRIPT}", data=body,
             ctype=f"multipart/form-data; boundary={boundary}")
    print("script upload:", up.get("success"), json.dumps(up.get("errors"))[:300])
    if not up.get("success"): return 1

    for pattern in ("kupelekanatu.com/droneforge", "kupelekanatu.com/droneforge/*"):
        if pattern in existing:
            print("route exists, skipped:", pattern); continue
        r = api("POST", f"/zones/{ZONE}/workers/routes",
                data=json.dumps({"pattern": pattern, "script": SCRIPT}).encode(),
                ctype="application/json")
        print("route create", pattern, ":", r.get("success"), json.dumps(r.get("errors"))[:200])
        if not r.get("success"): return 1
    print("ROUTE WORKER LIVE")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
