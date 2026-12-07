#!/usr/bin/env python3
"""Deploy the exported Droneforge build to the droneforge-game Pages project
(direct-upload protocol, same as the kanairo-drop deploys). The game is then
proxied at kupelekanatu.com/droneforge by the droneforge-route Worker."""
import base64, json, sys, time, urllib.request, urllib.error, uuid
sys.path.insert(0, "/home/hatch/workspace/custom-connectors/custom.cloudflare/bin")
sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
import cloudflare as cf
from dynamic_credentials import add_surrogate_to_request, read_json_response
from blake3 import blake3

ACCOUNT = "1fe79674ba6620b83abc46b81a92b356"
PROJECT = "droneforge-game"
BASE = "https://api.cloudflare.com/client/v4"
GAME = "/home/hatch/workspace/your_files/droneforge-arena/droneforge-arena.html"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a): raise RuntimeError("redirect refused")

def api(method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data: req.add_header("Content-Type", "application/json")
    add_surrogate_to_request(req, "custom.cloudflare", allowed_hosts=["api.cloudflare.com"])
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=60) as resp:
            return read_json_response(resp)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try: return json.loads(body)
        except Exception: return {"http_error": e.code, "body": body[:500]}

def jwt_call(path, jwt, payload):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {jwt}")
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=300) as resp:
        return read_json_response(resp)

def main():
    # 1) project (create if missing)
    cur = api("GET", f"/accounts/{ACCOUNT}/pages/projects/{PROJECT}")
    if not cur.get("success"):
        made = api("POST", f"/accounts/{ACCOUNT}/pages/projects",
                   {"name": PROJECT, "production_branch": "main"})
        print("project create:", made.get("success"), json.dumps(made.get("errors"))[:200])
        if not made.get("success"): return 1
    else:
        print("project exists")

    # 2) upload the game file as /index.html
    raw = open(GAME, "rb").read()
    b64 = base64.b64encode(raw).decode()
    digest = blake3((b64 + "html").encode()).hexdigest()[:32]
    manifest = {"/index.html": digest}
    print(f"/index.html: {len(raw)} bytes, hash {digest}")
    tok = cf.call(f"/accounts/{ACCOUNT}/pages/projects/{PROJECT}/upload-token")
    jwt = tok["result"]["jwt"]
    print("upload token acquired")
    missing = (jwt_call("/pages/assets/check-missing", jwt, {"hashes": [digest]}).get("result") or [])
    print("check-missing:", missing)
    if digest in missing:
        up = jwt_call("/pages/assets/upload", jwt,
                      [{"key": digest, "value": b64, "metadata": {"contentType": "text/html"}, "base64": True}])
        print("upload success:", up.get("success"), json.dumps(up.get("errors"))[:200])
        if not up.get("success"): return 1
    jwt_call("/pages/assets/upsert-hashes", jwt, {"hashes": [digest]})
    print("hashes upserted")

    # 3) deployment
    boundary = "----cfdeploy" + uuid.uuid4().hex
    parts = []
    for name, value in (("manifest", json.dumps(manifest)), ("branch", "main"),
                        ("commit_message", "Droneforge open-build launch: current Space build exported and shipped to kupelekanatu.com/droneforge (Dec 7, 2026)")):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n")
    body = ("".join(parts) + f"--{boundary}--\r\n").encode()
    req = urllib.request.Request(f"{BASE}/accounts/{ACCOUNT}/pages/projects/{PROJECT}/deployments",
                                 data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    add_surrogate_to_request(req, "custom.cloudflare", allowed_hosts=["api.cloudflare.com"])
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=120) as resp:
        dep = read_json_response(resp)
    if not dep.get("success"):
        print("deployment create failed:", json.dumps(dep)[:600]); return 1
    dep_id = dep["result"]["id"]
    print("deployment id:", dep_id, "url:", dep["result"].get("url"))
    for _ in range(36):
        time.sleep(5)
        cur = cf.call(f"/accounts/{ACCOUNT}/pages/projects/{PROJECT}/deployments/{dep_id}")
        stage = ((cur.get("result") or {}).get("latest_stage") or {})
        print("stage:", stage.get("name"), stage.get("status"))
        if stage.get("status") == "success":
            print("DEPLOY SUCCESS"); return 0
        if stage.get("status") == "failure":
            print("DEPLOY FAILED"); return 1
    print("poll timed out"); return 2

if __name__ == "__main__":
    raise SystemExit(main())
