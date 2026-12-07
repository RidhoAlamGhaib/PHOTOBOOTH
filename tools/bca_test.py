"""Quick BCA QRIS check without opening the app: access token, then one Generate QR.

Uses the BCA_* values in NeoPhoto.py (keys stay there, nothing is printed).

    py tools\\bca_test.py                       (X-PARTNER-ID from NeoPhoto.py)
    py tools\\bca_test.py --partner 0001        (try another X-PARTNER-ID)
    py tools\\bca_test.py --partner 0001 --channel 95251
    py tools\\bca_test.py --base https://sandbox.bca.co.id      (another BCA server)
    py tools\\bca_test.py --base https://sandbox.bca.co.id --partner 0062 --try-common
                                     (tries 0062, the Client ID and the merchant ID as X-PARTNER-ID)
    py tools\\bca_test.py --base https://sandbox.bca.co.id --token-method both
                                     (SNAP token and the older Basic token, each used for Generate QR)
"""

import argparse
import ast
import base64
import datetime
import hashlib
import hmac
import json
import random
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def bca_settings():
    tree = ast.parse((ROOT / "NeoPhoto.py").read_text(encoding="utf-8-sig"))
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name.startswith("BCA_"):
                try:
                    out[name] = ast.literal_eval(node.value)
                except ValueError:
                    pass
    return out


LOG_LINES = []          # full exchange with BCA, written to logs/bca_test_<time>.log
SECRETS = {}            # value -> label, masked wherever it would be written


def _mask(value):
    """Keep only the ends of a token / signature / Client ID: enough to match, not to reuse."""
    v = str(value)
    for secret, label in SECRETS.items():
        if secret and secret in v:
            v = v.replace(secret, f"{secret[:4]}…{secret[-4:]} ({label})" if len(secret) > 10 else f"*** ({label})")
    return v


def log(text=""):
    LOG_LINES.append(str(text))           # masked when the file is written


def post(url, body, headers):
    """POST JSON; returns (status, parsed JSON or {}). Request and the raw answer
    (status, every header, body as sent by the server, JSON or not) go to the log."""
    data = json.dumps(body, separators=(",", ":")).encode()
    return _send(url, data, dict(headers, **{"Content-Type": "application/json"}))


def post_form(url, fields, headers):
    """POST application/x-www-form-urlencoded (BCA's older OAuth token call)."""
    import urllib.parse
    data = urllib.parse.urlencode(fields).encode()
    return _send(url, data, dict(headers, **{"Content-Type": "application/x-www-form-urlencoded"}))


def _send(url, data, headers):
    log("=" * 78)
    log(f">>> POST {url}   ({datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')})")
    for k, v in headers.items():
        if k.upper() in ("X-SIGNATURE",):
            v = f"{v[:10]}…{v[-6:]}"
        log(f">>> {k}: {v}")
    log(f">>> body: {data.decode()}")
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            status, rheaders, raw = r.status, list(r.headers.items()), r.read()
    except urllib.error.HTTPError as e:
        status, rheaders, raw = e.code, list(e.headers.items()), e.read()
    except Exception as e:
        log(f"<<< tidak tersambung: {e}")
        return 0, {"responseMessage": f"tidak tersambung: {e}"}
    log(f"<<< HTTP {status}   ({int((time.time() - started) * 1000)} ms)")
    for k, v in rheaders:
        log(f"<<< {k}: {v}")
    text = raw.decode("utf-8", errors="replace")
    log("<<< body:")
    log(text if text.strip() else "(kosong)")
    try:
        return status, json.loads(text or "{}")
    except ValueError:
        return status, {"responseMessage": "(bukan JSON, lihat log)", "_raw": text}


def write_log():
    out = ROOT / "logs" / f"bca_test_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_mask("\n".join(LOG_LINES)) + "\n", encoding="utf-8")
    return out

def main():
    s = bca_settings()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--partner", default=s.get("BCA_PARTNER_ID", ""),
                    help="X-PARTNER-ID; several separated by commas are tried one by one")
    ap.add_argument("--channel", default=s.get("BCA_CHANNEL_ID", "95251"),
                    help="CHANNEL-ID; several separated by commas are tried")
    ap.add_argument("--token-method", choices=("snap", "legacy", "both"), default="snap",
                    help="access token: SNAP b2b (RSA signature), the older /api/oauth/token "
                         "(Basic), or both, each then used for Generate QR")
    ap.add_argument("--try-common", action="store_true",
                    help="also try X-PARTNER-ID = Client ID and = merchantId")
    ap.add_argument("--merchant", default=s.get("BCA_MERCHANT_ID", ""))
    ap.add_argument("--terminal", default=s.get("BCA_TERMINAL_ID", ""))
    ap.add_argument("--base", default="", help="server, e.g. https://sandbox.bca.co.id (default: NeoPhoto.py)")
    a = ap.parse_args()

    base = (a.base or s.get("BCA_BASE_URL") or (s.get("BCA_PRODUCTION_URL") if s.get("BCA_IS_PRODUCTION")
                                       else s.get("BCA_SANDBOX_URL"))).rstrip("/")
    cid, secret, pem = s.get("BCA_CLIENT_ID", ""), s.get("BCA_CLIENT_SECRET", ""), s.get("BCA_PRIVATE_KEY_PEM", "")
    SECRETS.update({cid: "Client ID", secret: "Client Secret"})
    if not (cid and secret and pem.strip()):
        sys.exit("BCA_CLIENT_ID / BCA_CLIENT_SECRET / BCA_PRIVATE_KEY_PEM di NeoPhoto.py masih kosong")
    print(f"server   {base}")
    print(f"channel  {a.channel}   partner {a.partner or '(KOSONG)'}   merchant {a.merchant}   terminal {a.terminal}")

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    key = serialization.load_pem_private_key(pem.strip().encode(), password=None)
    now = lambda: datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).strftime(
        "%Y-%m-%dT%H:%M:%S+07:00")

    # 1. access token(s)
    tokens = []
    if a.token_method in ("snap", "both"):
        ts = now()
        sig = base64.b64encode(key.sign(f"{cid}|{ts}".encode(), padding.PKCS1v15(), hashes.SHA256())).decode()
        code, out = post(base + s["BCA_PATH_TOKEN"], {"grantType": "client_credentials"},
                         {"X-CLIENT-KEY": cid, "X-TIMESTAMP": ts, "X-SIGNATURE": sig})
        print(f"\n1) Access token SNAP  (/openapi/v1.0/access-token/b2b, signature RSA)")
        print(f"   HTTP {code}  {out.get('responseCode')} {out.get('responseMessage')}")
        if out.get("accessToken"):
            SECRETS[out["accessToken"]] = "access token SNAP"
            tokens.append(("SNAP", out["accessToken"]))
            print("   token OK")
        else:
            print("   token gagal: cek Client ID, private key, dan alamat server")
    if a.token_method in ("legacy", "both"):
        basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
        SECRETS[basic] = "Basic ClientID:ClientSecret"
        code, out = post_form(base + "/api/oauth/token", {"grant_type": "client_credentials"},
                              {"Authorization": f"Basic {basic}"})
        print(f"\n1) Access token lama  (/api/oauth/token, Basic ClientID:ClientSecret)")
        print(f"   HTTP {code}  {out.get('error') or out.get('responseCode') or ''} "
              f"{out.get('error_description') or out.get('responseMessage') or ''}")
        if out.get("access_token"):
            SECRETS[out["access_token"]] = "access token lama"
            tokens.append(("lama", out["access_token"]))
            print("   token OK")
        else:
            print("   token gagal")
    if not tokens:
        sys.exit("\nTidak ada access token: Generate QR tidak dicoba")

    # 2. generate QR (Rp1.000, valid 10 minutes), once per X-PARTNER-ID / CHANNEL-ID to try
    partners = [p.strip() for p in str(a.partner).split(",") if p.strip()] or [""]
    if a.try_common:
        for extra in (cid, a.merchant, a.merchant.lstrip("0")):
            if extra and extra not in partners:
                partners.append(extra)
    channels = [c.strip() for c in str(a.channel).split(",") if c.strip()]
    path = s["BCA_PATH_GENERATE"]
    found = None
    for token_label, token in tokens:
        for channel in channels:
            for partner in partners:
                ts = now()
                until = (datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
                         + datetime.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S+07:00")
                body = {"partnerReferenceNo": datetime.datetime.now().strftime("%Y%m%d%H%M%S")
                        + f"{random.randint(0, 10**8 - 1):08d}",
                        "amount": {"value": "1000.00", "currency": "IDR"},
                        "merchantId": a.merchant, "terminalId": a.terminal,
                        "validityPeriod": until, "additionalInfo": {"qrOption": "C"}}
                minified = json.dumps(body, separators=(",", ":"))
                digest = hashlib.sha256(minified.encode()).hexdigest().lower()
                hsig = base64.b64encode(hmac.new(secret.encode(), f"POST:{path}:{token}:{digest}:{ts}".encode(),
                                                 hashlib.sha512).digest()).decode()
                ext = f"{int(time.time() * 1000):013d}{random.randint(0, 10 ** 19 - 1):019d}"
                code, out = post(base + path, body, {
                    "Authorization": f"Bearer {token}", "X-TIMESTAMP": ts, "X-SIGNATURE": hsig,
                    "X-PARTNER-ID": partner, "X-EXTERNAL-ID": ext, "CHANNEL-ID": channel})
                shown = "Client ID" if partner == cid else (partner or "(kosong)")
                msg = str(out.get("responseMessage", ""))
                print(f"\n2) Generate QR  token {token_label}  CHANNEL-ID {channel}  X-PARTNER-ID {shown}")
                print(f"   HTTP {code}  {out.get('responseCode')} {msg}")
                if out.get("_raw"):
                    print("   " + out["_raw"].strip().replace("\n", "\n   ")[:600])
                if out.get("qrContent"):
                    print("   BERHASIL: QR dibuat.")
                    found = (channel, shown, token_label)
                elif "Unknown client" in msg:
                    print("   pasangan CHANNEL-ID + X-PARTNER-ID ini tidak dikenal BCA untuk Client ID ini")
                elif str(out.get("responseCode", "")).startswith("404"):
                    print("   pasangan ini DITERIMA; merchantId / terminalId tidak dikenal di server ini")
                    found = found or (channel, shown, token_label)
                time.sleep(1)
    if found:
        print(f"\nLolos dengan token {found[2]}.")
        print(f"Pakai: BCA_CHANNEL_ID = \"{found[0]}\" dan BCA_PARTNER_ID = "
              f"{'BCA_CLIENT_ID (nilai Client ID)' if found[1] == 'Client ID' else repr(found[1])} di NeoPhoto.py")
    else:
        print("\nBelum ada yang lolos. Tanyakan ke BCA: X-PARTNER-ID dan CHANNEL-ID untuk QRIS MPM "
              "aplikasi ini, dan pastikan produk QRIS MPM sudah aktif untuk aplikasinya.")

if __name__ == "__main__":
    try:
        main()
    finally:
        if LOG_LINES:
            print(f"\nLog lengkap jawaban BCA: {write_log()}")
