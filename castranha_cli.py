#!/usr/bin/env python3
"""Castranha: personal-account CLI for the Caju employee app.

Uses the public OAuth/OIDC browser flow for login and the mobile-bff API for
statements. It is intended only for the account owner's own data.
"""
import argparse
import base64
import csv
import datetime as dt
import hashlib
import io
import json
import os
import platform
import plistlib
import re
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
from pathlib import Path

try:
    from curl_cffi import requests
except ImportError:  # pragma: no cover
    sys.exit("Missing dependency: pip install curl_cffi")

VERSION = "0.1.0"
APP_VERSION = "3.11.23"
IMPERSONATE = "chrome"

AUTH_BASE = "https://auth.caju.com.br/realms/caju"
AUTH_ENDPOINT = AUTH_BASE + "/protocol/openid-connect/auth"
TOKEN_ENDPOINT = AUTH_BASE + "/protocol/openid-connect/token"
USERINFO_ENDPOINT = AUTH_BASE + "/protocol/openid-connect/userinfo"
CAJU_API = "https://apigw.caju.com.br"
CAJU_CORE = "https://services.caju.com.br"
CAJU_BFF = "https://services.caju.com.br/core/mobile-bff"
CHALLENGE_ENDPOINT = CAJU_CORE + "/core/idp/oauth2/authorize-challenge"
CLIENT_ID = "employee-app"
DEFAULT_SCOPE = "openid userId"
DEFAULT_REDIRECT = "com.caju.app://home"
REDIRECTS = ["com.caju.app://home", "com.caju.app://payments/pix-home"]
STATEMENT_PATH = "/v1/benefits/employee/{employee_id}/statement"
STATEMENT_ITEM_PATH = "/v1/benefits/employee/{employee_id}/statement_item/{item_id}"
MCP_BASE = "https://mcp.caju.com.br"
MCP_ENDPOINT = MCP_BASE + "/mcp"
MCP_PROTOCOL = "2025-06-18"

LEGACY_STATE_DIR = Path.home() / ".local/state/caju"
_ENV_STATE_DIR = os.environ.get("CASTRANHA_STATE_DIR")
STATE_DIR = Path(_ENV_STATE_DIR) if _ENV_STATE_DIR else Path.home() / ".local/state/castranha"
if not _ENV_STATE_DIR and not STATE_DIR.exists() and LEGACY_STATE_DIR.exists():
    # Migrate state from the previous caju-cli name so the saved login stays valid.
    try:
        LEGACY_STATE_DIR.rename(STATE_DIR)
    except OSError:
        import shutil
        shutil.copytree(LEGACY_STATE_DIR, STATE_DIR)
        shutil.rmtree(LEGACY_STATE_DIR, ignore_errors=True)
TOKENS_FILE = STATE_DIR / "tokens.json"
AUTH_FILE = STATE_DIR / "auth.json"
REDIRECT_FILE = STATE_DIR / "redirect.txt"
MCP_COOKIES_FILE = STATE_DIR / "mcp-cookies.json"
CALLBACK_APP = STATE_DIR / "CastranhaCallback.app"
LSREGISTER = (
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
    "LaunchServices.framework/Support/lsregister"
)


# --------------------------------------------------------------------------- io


def eprint(*args):
    print(*args, file=sys.stderr)


def write_private(path, data, binary=False):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    mode = "wb" if binary else "w"
    kwargs = {} if binary else {"encoding": "utf-8"}
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, mode, **kwargs) as f:
        f.write(data)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def print_json(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


# ------------------------------------------------------------------------- auth


def b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def pkce_pair():
    verifier = b64url(secrets.token_bytes(48))
    challenge = b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def jwt_claims(token):
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}


def employee_ids_from_token(token=None):
    tok = read_json(TOKENS_FILE)
    token = token or tok.get("access_token", "")
    claims = jwt_claims(token)
    ids = []
    for entry in claims.get("employees") or []:
        if entry.get("employeeId"):
            ids.append(entry["employeeId"])
    for entry in claims.get("ciclosEmployees") or []:
        ext = entry.get("externalEmployeeId")
        if ext and ext not in ids:
            ids.append(ext)
    return ids


def request_headers(token=None, extra=None, auth=True):
    h = {
        "Accept": "application/json",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        "User-Agent": f"Caju/{APP_VERSION} (Android 14; Pixel 7)",
        "X-Caju-App-Version": APP_VERSION,
        "X-Caju-Device-Platform": "android",
        "X-Caju-Correlation-Id": str(uuid.uuid4()),
    }
    tok = read_json(TOKENS_FILE)
    access = token or tok.get("access_token")
    if auth and access:
        h["Authorization"] = "Bearer " + access
    if extra:
        h.update(extra)
    return h


def refresh_tokens(quiet=False):
    tok = read_json(TOKENS_FILE)
    if not tok.get("refresh_token"):
        sys.exit("No refresh token saved. Run 'caju login' first.")
    data = {
        "grant_type": "refresh_token",
        "client_id": CLIENT_ID,
        "refresh_token": tok["refresh_token"],
    }
    r = requests.post(TOKEN_ENDPOINT, data=data, headers={"Accept": "application/json"},
                      impersonate=IMPERSONATE, timeout=30)
    if r.status_code != 200:
        eprint("Token refresh failed:")
        show_response(r)
        sys.exit(1)
    new = r.json()
    if not new.get("refresh_token"):
        new["refresh_token"] = tok["refresh_token"]
    new["obtained_at"] = int(time.time())
    write_private(TOKENS_FILE, json.dumps(new, indent=2))
    if not quiet:
        print_json({"refreshed": True, "expires_in": new.get("expires_in")})
    return new


def ensure_fresh_token(margin=30):
    tok = read_json(TOKENS_FILE)
    claims = jwt_claims(tok.get("access_token", ""))
    if not claims.get("exp") or claims["exp"] - margin < time.time():
        refresh_tokens(quiet=True)


def exchange_code(code, pending):
    data = {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "code": code,
        "redirect_uri": pending["redirect_uri"],
        "code_verifier": pending["code_verifier"],
    }
    r = requests.post(TOKEN_ENDPOINT, data=data, headers={"Accept": "application/json"},
                      impersonate=IMPERSONATE, timeout=30)
    if r.status_code != 200:
        eprint("Token exchange failed:")
        show_response(r)
        sys.exit(1)
    tok = r.json()
    tok["obtained_at"] = int(time.time())
    write_private(TOKENS_FILE, json.dumps(tok, indent=2))
    claims = jwt_claims(tok.get("access_token", ""))
    print_json({
        "saved": str(TOKENS_FILE),
        "expires_in": tok.get("expires_in"),
        "has_refresh_token": bool(tok.get("refresh_token")),
        "token_type": tok.get("token_type"),
        "subject": claims.get("sub"),
        "scope": claims.get("scope", tok.get("scope")),
        "employee_ids": employee_ids_from_token(tok.get("access_token", "")),
    })
    AUTH_FILE.unlink(missing_ok=True)


def make_auth_request(redirect, scope):
    verifier, challenge = pkce_pair()
    state = b64url(secrets.token_bytes(24))
    nonce = b64url(secrets.token_bytes(16))
    params = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "scope": scope,
        "redirect_uri": redirect,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    pending = {
        "code_verifier": verifier,
        "state": state,
        "nonce": nonce,
        "redirect_uri": redirect,
        "scope": scope,
        "created_at": int(time.time()),
    }
    write_private(AUTH_FILE, json.dumps(pending, indent=2))
    return pending, AUTH_ENDPOINT + "?" + urllib.parse.urlencode(params)


# --------------------------------------------------------------------- callback


def ensure_callback_app():
    """Create and register a minimal macOS handler for com.caju.app:// redirects."""
    if platform.system() != "Darwin":
        return False
    try:
        script = (
            "on open location theURL\n"
            "    try\n"
            '        do shell script "umask 077; printf %s " & quoted form of theURL '
            '& " > " & quoted form of "' + str(REDIRECT_FILE).replace("\\", "\\\\").replace('"', '\\"') + '"\n'
            "    end try\n"
            "end open location\n"
        )
        STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile("w", suffix=".applescript", delete=False) as f:
            f.write(script)
            script_path = f.name
        try:
            if CALLBACK_APP.exists():
                subprocess.run(["rm", "-rf", str(CALLBACK_APP)], check=False)
            subprocess.run(["osacompile", "-o", str(CALLBACK_APP), script_path],
                           check=True, capture_output=True)
        finally:
            Path(script_path).unlink(missing_ok=True)
        plist_path = CALLBACK_APP / "Contents" / "Info.plist"
        plist = plistlib.loads(plist_path.read_bytes())
        plist["CFBundleIdentifier"] = "local.castranha.cli.callback"
        plist["CFBundleName"] = "CastranhaCallback"
        plist["LSUIElement"] = True
        plist["CFBundleURLTypes"] = [{
            "CFBundleURLName": "local.castranha.cli.callback",
            "CFBundleURLSchemes": ["com.caju.app"],
        }]
        plist_path.write_bytes(plistlib.dumps(plist))
        if Path(LSREGISTER).exists():
            # Remove older helper apps registered for the same scheme, otherwise
            # LaunchServices can route the redirect to a stale handler.
            try:
                dump = subprocess.run([LSREGISTER, "-dump"], capture_output=True,
                                      text=True, timeout=20).stdout
                current = str(CALLBACK_APP)
                for block in dump.split("--------------------------------------------------------------------------------"):
                    if "com.caju.app:" not in block or "path:" not in block:
                        continue
                    m = re.search(r"path:\s+(.+?)\s+\(0x", block)
                    if not m:
                        continue
                    old_path = m.group(1)
                    if old_path.endswith(("/CajuCallback.app", "/PitangaCallback.app", "/CastranhaCallback.app")) and old_path != current:
                        subprocess.run([LSREGISTER, "-u", old_path], check=False,
                                       capture_output=True)
            except Exception:
                pass
            subprocess.run([LSREGISTER, "-f", str(CALLBACK_APP)],
                           check=False, capture_output=True)
        return True
    except Exception as exc:
        eprint(f"Warning: could not install redirect callback ({exc}). You can paste the URL.")
        return False


def _active_browser_url(browser):
    if platform.system() != "Darwin":
        return None
    if browser == "safari":
        script = 'tell application "Safari" to get URL of current tab of front window'
    else:
        script = 'tell application "Google Chrome" to get URL of active tab of front window'
    try:
        out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5)
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return None


def open_browser(url, browser):
    if browser == "default":
        cmd = ["open", url]
    else:
        app = {"chrome": "Google Chrome", "safari": "Safari"}[browser]
        cmd = ["open", "-a", app, url]
    try:
        subprocess.run(cmd, check=False)
    except Exception:
        pass


def parse_redirect(redirect_url):
    return urllib.parse.parse_qs(urllib.parse.urlparse(redirect_url).query)


# --------------------------------------------------------------------- requests


def show_response(resp, out=None):
    eprint(f"HTTP {resp.status_code} {resp.headers.get('content-type', '')}")
    text = resp.text
    if out:
        write_private(Path(out), text)
        eprint(f"saved {len(text)} bytes -> {out}")
        return
    try:
        print_json(resp.json())
    except Exception:
        print(text[:4000])


def abs_url(base, path):
    if path.startswith(("http://", "https://")):
        return path
    base = base.rstrip("/")
    path = "/" + path.lstrip("/")
    if base.endswith("/core/mobile-bff") and path.startswith("/core/mobile-bff/"):
        path = path[len("/core/mobile-bff"):]
    elif base.endswith("/core/mobile-bff") and path.startswith("/core/"):
        path = path[len("/core"):]
    return base + path


def authed_request(method, url, params=None, data=None, extra_headers=None, ok_only=False):
    ensure_fresh_token()
    r = requests.request(method, url, params=params, data=data,
                         headers=request_headers(extra=extra_headers),
                         impersonate=IMPERSONATE, timeout=30)
    if r.status_code == 401:
        refresh_tokens(quiet=True)
        r = requests.request(method, url, params=params, data=data,
                             headers=request_headers(extra=extra_headers),
                             impersonate=IMPERSONATE, timeout=30)
    if ok_only and r.status_code != 200:
        show_response(r)
        sys.exit(1)
    return r


# --------------------------------------------------------------------- commands


def cmd_config(_args):
    print_json({
        "auth_realm": AUTH_BASE,
        "authorize_endpoint": AUTH_ENDPOINT,
        "token_endpoint": TOKEN_ENDPOINT,
        "userinfo_endpoint": USERINFO_ENDPOINT,
        "client_id": CLIENT_ID,
        "default_scope": DEFAULT_SCOPE,
        "redirect_uris": REDIRECTS,
        "api_base": CAJU_API,
        "bff_base": CAJU_BFF,
        "challenge_endpoint": CHALLENGE_ENDPOINT,
        "statements_endpoint": CAJU_BFF + STATEMENT_PATH,
        "statement_item_endpoint": CAJU_BFF + STATEMENT_ITEM_PATH,
        "mcp_endpoint": MCP_ENDPOINT,
        "mcp_protocol": MCP_PROTOCOL,
        "tested_app_version": APP_VERSION,
        "state_dir": str(STATE_DIR),
        "version": VERSION,
    })


def cmd_login(args):
    pending, url = make_auth_request(args.redirect, args.scope)
    REDIRECT_FILE.unlink(missing_ok=True)
    has_callback = ensure_callback_app()
    print(url)
    if args.no_open:
        eprint("Open the URL above in your browser and sign in.")
    else:
        browser = args.browser
        if browser == "default" and platform.system() == "Darwin":
            browser = "safari"
        open_browser(url, browser)
        eprint(f"Opened the login page in the browser. Complete CPF, password and OTP there.")

    redirect_url = ""
    if args.paste or not has_callback:
        eprint("Paste the final redirect URL (com.caju.app://...?code=...&state=...).")
        redirect_url = input("URL: ").strip()
    else:
        eprint("Waiting for the login redirect...")
        deadline = time.time() + args.timeout
        last_osa = 0.0
        while time.time() < deadline:
            if REDIRECT_FILE.exists():
                u = REDIRECT_FILE.read_text(encoding="utf-8").strip()
                if u.startswith(pending["redirect_uri"]):
                    redirect_url = u
                    break
            if time.time() - last_osa >= 2:
                last_osa = time.time()
                u = _active_browser_url(args.browser if args.browser != "default" else "safari")
                if u and u.startswith(pending["redirect_uri"]):
                    redirect_url = u
                    break
            time.sleep(0.3)
        if not redirect_url:
            eprint("Timed out waiting for the redirect.")
            redirect_url = input("Paste the final redirect URL: ").strip()
    if not redirect_url:
        sys.exit("No redirect URL provided.")

    q = parse_redirect(redirect_url)
    if q.get("state", [None])[0] != pending["state"]:
        sys.exit("State mismatch in redirect URL; refusing to exchange.")
    if "error" in q:
        sys.exit(f"Authorization error: {q.get('error')} {q.get('error_description', '')}")
    code = q.get("code", [None])[0]
    if not code:
        sys.exit("No 'code' parameter found in the redirect URL.")
    exchange_code(code, pending)


def cmd_logout(_args):
    TOKENS_FILE.unlink(missing_ok=True)
    AUTH_FILE.unlink(missing_ok=True)
    REDIRECT_FILE.unlink(missing_ok=True)
    print_json({"logged_out": True})


def cmd_refresh(_args):
    refresh_tokens()


def cmd_status(_args):
    tok = read_json(TOKENS_FILE)
    if not tok:
        print_json({"logged_in": False, "state_dir": str(STATE_DIR)})
        return
    claims = jwt_claims(tok.get("access_token", ""))
    exp = claims.get("exp")
    print_json({
        "logged_in": True,
        "expires_at": exp,
        "expires_in": (exp - int(time.time())) if exp else None,
        "expired": bool(exp and exp < time.time()),
        "scope": claims.get("scope"),
        "has_refresh_token": bool(tok.get("refresh_token")),
        "employee_ids": employee_ids_from_token(),
        "state_dir": str(STATE_DIR),
    })


def cmd_whoami(_args):
    tok = read_json(TOKENS_FILE)
    if not tok.get("access_token"):
        sys.exit("Not logged in. Run 'caju login'.")
    r = authed_request("GET", USERINFO_ENDPOINT)
    show_response(r)


def cmd_me(_args):
    r = authed_request("GET", CAJU_API + "/v1/me")
    show_response(r)


def cmd_api(args):
    base = {"bff": CAJU_BFF, "core": CAJU_CORE, "api": CAJU_API}[args.base]
    url = abs_url(base, args.path)
    extra = {}
    for item in args.header or []:
        k, v = item.split("=", 1) if "=" in item else (item, "")
        extra[k] = v
    data = None
    if args.data:
        data = args.data
        extra.setdefault("Content-Type", "application/json")
    if args.form:
        data = dict(item.split("=", 1) for item in args.form if "=" in item)
        extra["Content-Type"] = "application/x-www-form-urlencoded"
    query = dict(item.split("=", 1) for item in (args.query or []) if "=" in item) or None
    r = authed_request(args.method, url, params=query, data=data, extra_headers=extra)
    show_response(r, args.out)


def statement_row(x):
    it = x.get("item", x) if isinstance(x, dict) else {}
    data = it.get("data") or {}
    return {
        "createdAt": it.get("createdAt"),
        "action": it.get("action"),
        "amount": it.get("amount"),
        "amount_brl": (it.get("amount") or 0) / 100.0,
        "status": it.get("status"),
        "paymentMethod": it.get("paymentMethod"),
        "merchantName": (data.get("merchantName") or "").strip() or None,
        "description": data.get("description") or data.get("orderName") or data.get("counterpart") or it.get("normalizedName"),
        "operationType": data.get("operationType"),
        "cardMaskedNumber": data.get("cardMaskedNumber"),
        "cardType": data.get("cardType"),
        "statementId": it.get("statementId"),
        "id": it.get("id"),
    }


CSV_FIELDS = [
    "createdAt", "action", "amount_brl", "amount", "status", "paymentMethod",
    "merchantName", "description", "operationType", "cardMaskedNumber",
    "cardType", "statementId", "id",
]


def cmd_statements(args):
    employee_id = args.employee_id or os.environ.get("CASTRANHA_EMPLOYEE_ID")
    if not employee_id:
        ids = employee_ids_from_token()
        employee_id = ids[0] if ids else None
    if not employee_id:
        sys.exit("No employee id found. Pass --employee-id or set CASTRANHA_EMPLOYEE_ID.")

    if args.item_id:
        path = STATEMENT_ITEM_PATH.format(employee_id=employee_id, item_id=args.item_id)
        r = authed_request("GET", abs_url(CAJU_BFF, path), ok_only=True)
        obj = r.json()
        show_response(r, args.out)
        if args.csv:
            rows = [statement_row(obj)]
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, extrasaction="ignore")
            w.writeheader()
            for row in rows:
                w.writerow(row)
            write_private(Path(args.csv), buf.getvalue())
        return
    path = STATEMENT_PATH.format(employee_id=employee_id)

    to_date = args.to_date
    from_date = args.from_date
    if not to_date and not from_date:
        today = dt.date.today()
        to_date = today.isoformat()
        from_date = (today - dt.timedelta(days=365)).isoformat()

    base_params = {}
    if from_date:
        base_params["start_date"] = from_date
    if to_date:
        base_params["end_date"] = to_date
    if args.limit:
        base_params["limit"] = str(args.limit)
    if args.order:
        base_params["order"] = args.order
    if args.product:
        base_params["product"] = args.product
    if args.payment_method:
        base_params["payment_method"] = args.payment_method

    all_items = []
    cursor = args.cursor
    pages = 0
    last_obj = None
    while True:
        params = dict(base_params)
        if cursor:
            params["cursor"] = cursor
        r = authed_request("GET", abs_url(CAJU_BFF, path), params=params or None, ok_only=True)
        obj = r.json()
        last_obj = obj
        items = obj.get("items", []) if isinstance(obj, dict) else []
        pages += 1
        all_items.extend(items)
        if not obj.get("hasNext") or not items or pages >= args.max_pages:
            break
        oldest = (items[-1].get("item", {}).get("createdAt") or "")[:10]
        if from_date and oldest and oldest < from_date:
            break
        cursor = items[-1].get("cursor")
        if not cursor:
            break
        if pages % 10 == 0:
            eprint(f"... {pages} pages, {len(all_items)} items, oldest {oldest}")

    if isinstance(last_obj, dict):
        out_obj = dict(last_obj)
        out_obj["items"] = all_items
        out_obj["fetchedPages"] = pages
        out_obj["hasNext"] = bool(last_obj.get("hasNext")) and pages < args.max_pages
    else:
        out_obj = all_items

    if args.out:
        write_private(Path(args.out), json.dumps(out_obj, indent=2, ensure_ascii=False))
        eprint(f"saved {args.out} ({len(all_items)} items)")
    elif not args.csv:
        print_json(out_obj)

    if args.csv:
        rows = [statement_row(x) for x in all_items]
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow(row)
        write_private(Path(args.csv), buf.getvalue())
        eprint(f"csv -> {args.csv} ({len(rows)} rows)")

    credits = sum((x.get("item", {}).get("amount") or 0) for x in all_items
                  if x.get("item", {}).get("action") == "CREDIT" and x.get("item", {}).get("status") == "CONFIRMED")
    debits = sum((x.get("item", {}).get("amount") or 0) for x in all_items
                 if x.get("item", {}).get("action") == "DEBIT" and x.get("item", {}).get("status") == "CONFIRMED")
    dates = [(x.get("item", {}).get("createdAt") or "")[:10] for x in all_items
             if x.get("item", {}).get("createdAt")]
    eprint(json.dumps({
        "pages": pages,
        "items": len(all_items),
        "oldest": min(dates) if dates else None,
        "newest": max(dates) if dates else None,
        "credits_confirmed_brl": credits / 100.0,
        "debits_confirmed_brl": debits / 100.0,
    }, ensure_ascii=False))


# -------------------------------------------------------------------------- mcp


def mcp_cookies():
    raw = read_json(MCP_COOKIES_FILE)
    if isinstance(raw, dict):
        return raw
    return {c["name"]: c["value"] for c in raw if isinstance(c, dict) and c.get("name")}


def mcp_post(payload, timeout=30):
    cookies = mcp_cookies()
    if not cookies:
        sys.exit("No MCP cookies saved. Run 'caju mcp setup' first.")
    ensure_fresh_token()
    for attempt in range(2):
        h = request_headers(extra={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": MCP_PROTOCOL,
        }, auth=False)
        h["Authorization"] = "Bearer " + read_json(TOKENS_FILE).get("access_token", "")
        r = requests.post(MCP_ENDPOINT, headers=h, data=json.dumps(payload),
                          cookies=cookies, impersonate=IMPERSONATE, timeout=timeout)
        if r.status_code == 401 and attempt == 0:
            refresh_tokens(quiet=True)
            continue
        break
    if r.status_code in (301, 302, 307, 308) or (r.status_code == 403 and "html" in r.headers.get("content-type", "")):
        sys.exit("MCP request blocked by the edge WAF. Run 'caju mcp setup' again to refresh cookies.")
    return r


def parse_mcp_response(resp, want_id=None):
    ct = resp.headers.get("content-type", "")
    if "text/event-stream" in ct:
        events = []
        for line in resp.text.splitlines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            try:
                events.append(json.loads(data))
            except Exception:
                pass
        if want_id is not None:
            for ev in events:
                if ev.get("id") == want_id:
                    return ev
        return events[-1] if events else {}
    try:
        return resp.json()
    except Exception:
        return {"raw": resp.text[:1000]}


def mcp_initialize():
    r = mcp_post({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "castranha-cli", "version": VERSION},
        },
    })
    if r.status_code != 200:
        eprint(f"MCP initialize failed (HTTP {r.status_code}):")
        show_response(r)
        sys.exit(1)
    msg = parse_mcp_response(r, 1)
    if "error" in msg:
        sys.exit(f"MCP initialize error: {msg['error']}")
    mcp_post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return msg.get("result", {})


def mcp_list_tools(init=True):
    if init:
        mcp_initialize()
    r = mcp_post({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    if r.status_code != 200:
        eprint(f"MCP tools/list failed (HTTP {r.status_code}):")
        show_response(r)
        sys.exit(1)
    msg = parse_mcp_response(r, 2)
    if "error" in msg:
        sys.exit(f"MCP tools/list error: {msg['error']}")
    return msg.get("result", {}).get("tools", [])


def cmd_mcp_setup(args):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Missing optional dependency: pip install playwright  (or pip install 'castranha-cli[mcp]')")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel, headless=False,
                                    args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(locale="pt-BR", viewport={"width": 900, "height": 700})
        context.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        page = context.new_page()
        try:
            page.goto(MCP_BASE + "/", wait_until="domcontentloaded", timeout=60000)
        except Exception:
            pass
        page.wait_for_timeout(args.wait * 1000)
        cookies = context.cookies([MCP_BASE + "/"]) or context.cookies()
        browser.close()
    cookies = [c for c in cookies if "caju.com.br" in c.get("domain", "")]
    if not cookies:
        sys.exit("No cookies captured from mcp.caju.com.br.")
    write_private(MCP_COOKIES_FILE, json.dumps(cookies, indent=2))
    print_json({"saved": str(MCP_COOKIES_FILE), "cookies": len(cookies)})


def cmd_mcp_tools(args):
    tools = mcp_list_tools()
    if args.json:
        print_json(tools)
        return
    for tool in tools:
        ann = tool.get("annotations") or {}
        flags = "ro" if ann.get("readOnlyHint") else ("rw!" if ann.get("destructiveHint") else "rw")
        schema = tool.get("inputSchema") or {}
        required = schema.get("required") or []
        props = list((schema.get("properties") or {}).keys())
        print(f"{tool.get('name', ''):32} [{flags}] {tool.get('title', '')}")
        if props:
            print(f"    params (required: {', '.join(required) or '-'}): {', '.join(props)}")


def _parse_tool_arg(value):
    try:
        return json.loads(value)
    except Exception:
        return value


def cmd_mcp_call(args):
    arguments = {}
    if args.args_json:
        try:
            arguments.update(json.loads(args.args_json))
        except json.JSONDecodeError as exc:
            sys.exit(f"Invalid --args-json: {exc}")
    for item in args.arg or []:
        if "=" not in item:
            sys.exit(f"Invalid --arg {item!r}; use key=value")
        k, v = item.split("=", 1)
        arguments[k] = _parse_tool_arg(v)

    mcp_initialize()
    tools = mcp_list_tools(init=False)
    tool = next((t for t in tools if t.get("name") == args.tool), None)
    if not tool:
        sys.exit(f"Unknown tool {args.tool!r}. Run 'caju mcp tools'.")
    ann = tool.get("annotations") or {}
    if not ann.get("readOnlyHint") and not args.yes:
        sys.exit(
            f"Tool {args.tool!r} ({tool.get('title', '')}) can change account data. "
            "Re-run with --yes after reviewing the arguments."
        )
    r = mcp_post({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": args.tool, "arguments": arguments},
    })
    if r.status_code != 200:
        eprint(f"MCP tools/call failed (HTTP {r.status_code}):")
        show_response(r)
        sys.exit(1)
    msg = parse_mcp_response(r, 3)
    if "error" in msg:
        if args.json:
            print_json(msg)
        else:
            eprint(f"MCP error: {msg['error']}")
        sys.exit(1)
    result = msg.get("result", {})
    if args.json:
        print_json(result)
    else:
        texts = [c.get("text", "") for c in result.get("content", [])
                 if isinstance(c, dict) and c.get("type") == "text"]
        if texts:
            print("\n".join(texts))
        else:
            print_json(result)
    if result.get("isError"):
        sys.exit(1)


# ------------------------------------------------------------------------ parser


def build_parser():
    p = argparse.ArgumentParser(prog="castranha", description="Castranha: own-account CLI for the Caju employee app")
    p.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("config", help="show endpoints and settings").set_defaults(func=cmd_config)

    lg = sub.add_parser("login", help="login via browser OAuth (PKCE) and save tokens")
    lg.add_argument("--browser", default="safari" if platform.system() == "Darwin" else "default",
                    choices=["safari", "chrome", "default"], help="browser to open and watch")
    lg.add_argument("--redirect", default=DEFAULT_REDIRECT, choices=REDIRECTS)
    lg.add_argument("--scope", default=DEFAULT_SCOPE)
    lg.add_argument("--timeout", type=int, default=300, help="seconds to wait for the redirect")
    lg.add_argument("--paste", action="store_true", help="paste the redirect URL instead of auto-capture")
    lg.add_argument("--no-open", action="store_true", help="only print the login URL")
    lg.set_defaults(func=cmd_login)

    sub.add_parser("logout", help="delete saved tokens").set_defaults(func=cmd_logout)
    sub.add_parser("refresh", help="refresh the access token").set_defaults(func=cmd_refresh)
    sub.add_parser("status", help="show session metadata").set_defaults(func=cmd_status)
    sub.add_parser("whoami", help="call OIDC userinfo").set_defaults(func=cmd_whoami)
    sub.add_parser("me", help="call the employee app profile endpoint /v1/me").set_defaults(func=cmd_me)

    api = sub.add_parser("api", help="authenticated raw request")
    api.add_argument("method", choices=["GET", "POST", "PUT", "PATCH", "DELETE"])
    api.add_argument("path")
    api.add_argument("--base", choices=["bff", "core", "api"], default="bff")
    api.add_argument("--header", action="append", metavar="K=V")
    api.add_argument("--query", action="append", metavar="K=V")
    api.add_argument("--data", help="JSON body string")
    api.add_argument("--form", action="append", metavar="K=V")
    api.add_argument("--out")
    api.set_defaults(func=cmd_api)

    st = sub.add_parser("statements", help="fetch benefit statement (paginated)")
    st.add_argument("--employee-id", help="defaults to CASTRANHA_EMPLOYEE_ID or the token claim")
    st.add_argument("--item-id", help="fetch one statement item")
    st.add_argument("--from", dest="from_date", help="start_date YYYY-MM-DD (default: 365 days ago)")
    st.add_argument("--to", dest="to_date", help="end_date YYYY-MM-DD (default: today)")
    st.add_argument("--limit", default="100")
    st.add_argument("--cursor")
    st.add_argument("--order", default="DESC", choices=["ASC", "DESC"])
    st.add_argument("--product")
    st.add_argument("--payment-method")
    st.add_argument("--max-pages", type=int, default=500)
    st.add_argument("--out", help="write raw JSON here")
    st.add_argument("--csv", help="write flattened CSV here")
    st.set_defaults(func=cmd_statements)

    mcp = sub.add_parser("mcp", help="use the Caju MCP server (mcp.caju.com.br)")
    msub = mcp.add_subparsers(dest="mcp_command", required=True)

    ms = msub.add_parser("setup", help="capture edge WAF cookies from a real Chrome window")
    ms.add_argument("--channel", default="chrome", help="installed Chrome channel for Playwright")
    ms.add_argument("--wait", type=int, default=4, help="seconds to keep the page open")
    ms.set_defaults(func=cmd_mcp_setup)

    mt = msub.add_parser("tools", help="list MCP tools")
    mt.add_argument("--json", action="store_true")
    mt.set_defaults(func=cmd_mcp_tools)

    mc = msub.add_parser("call", help="call an MCP tool")
    mc.add_argument("tool")
    mc.add_argument("--arg", action="append", metavar="KEY=VALUE", help="tool argument (repeatable)")
    mc.add_argument("--args-json", help="tool arguments as a JSON object")
    mc.add_argument("--yes", action="store_true", help="allow tools that can change account data")
    mc.add_argument("--json", action="store_true", help="print raw result JSON")
    mc.set_defaults(func=cmd_mcp_call)
    return p


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
