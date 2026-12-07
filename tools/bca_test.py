"""Quick BCA QRIS check without opening the app: access token, then one Generate QR.

Uses the BCA_* values in NeoPhoto.py (keys stay there, nothing is printed).

    py tools\\bca_test.py                       (X-PARTNER-ID from NeoPhoto.py)
    py tools\\bca_test.py --partner 0001        (try another X-PARTNER-ID)
    py tools\\bca_test.py --partner 0001 --channel 95251
    py tools\\bca_test.py --base https://sandbox.bca.co.id      (another BCA server)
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


def post(url, body, headers):
    data = json.dumps(body, separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers=dict(headers, **{"Content-Type": "application/json"}))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except ValueError:
            return e.code, {}


def main():
    s = bca_settings()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--partner", default=s.get("BCA_PARTNER_ID", ""))
    ap.add_argument("--channel", default=s.get("BCA_CHANNEL_ID", "95251"))
    ap.add_argument("--merchant", default=s.get("BCA_MERCHANT_ID", ""))
    ap.add_argument("--terminal", default=s.get("BCA_TERMINAL_ID", ""))
    ap.add_argument("--base", default="", help="server, e.g. https://sandbox.bca.co.id (default: NeoPhoto.py)")
    a = ap.parse_args()

    base = (a.base or s.get("BCA_BASE_URL") or (s.get("BCA_PRODUCTION_URL") if s.get("BCA_IS_PRODUCTION")
                                       else s.get("BCA_SANDBOX_URL"))).rstrip("/")
    cid, secret, pem = s.get("BCA_CLIENT_ID", ""), s.get("BCA_CLIENT_SECRET", ""), s.get("BCA_PRIVATE_KEY_PEM", "")
    if not (cid and secret and pem.strip()):
        sys.exit("BCA_CLIENT_ID / BCA_CLIENT_SECRET / BCA_PRIVATE_KEY_PEM di NeoPhoto.py masih kosong")
    print(f"server   {base}")
    print(f"channel  {a.channel}   partner {a.partner or '(KOSONG)'}   merchant {a.merchant}   terminal {a.terminal}")

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    key = serialization.load_pem_private_key(pem.strip().encode(), password=None)
    now = lambda: datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).strftime(
        "%Y-%m-%dT%H:%M:%S+07:00")

    # 1. access token
    ts = now()
    sig = base64.b64encode(key.sign(f"{cid}|{ts}".encode(), padding.PKCS1v15(), hashes.SHA256())).decode()
    code, out = post(base + s["BCA_PATH_TOKEN"], {"grantType": "client_credentials"},
                     {"X-CLIENT-KEY": cid, "X-TIMESTAMP": ts, "X-SIGNATURE": sig})
    print(f"\n1) Access token   HTTP {code}  {out.get('responseCode')} {out.get('responseMessage')}")
    token = out.get("accessToken")
    if not token:
        sys.exit("   token gagal: cek Client ID, private key, dan alamat server")
    print("   token OK")

    # 2. generate QR (Rp1.000, valid 10 minutes)
    ts = now()
    until = (datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
             + datetime.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S+07:00")
    body = {"partnerReferenceNo": datetime.datetime.now().strftime("%Y%m%d%H%M%S") + f"{random.randint(0, 10**8 - 1):08d}",
            "amount": {"value": "1000.00", "currency": "IDR"},
            "merchantId": a.merchant, "terminalId": a.terminal,
            "validityPeriod": until, "additionalInfo": {"qrOption": "C"}}
    minified = json.dumps(body, separators=(",", ":"))
    digest = hashlib.sha256(minified.encode()).hexdigest().lower()
    path = s["BCA_PATH_GENERATE"]
    hsig = base64.b64encode(hmac.new(secret.encode(), f"POST:{path}:{token}:{digest}:{ts}".encode(),
                                     hashlib.sha512).digest()).decode()
    ext = f"{int(time.time() * 1000):013d}{random.randint(0, 10 ** 19 - 1):019d}"
    code, out = post(base + path, body, {
        "Authorization": f"Bearer {token}", "X-TIMESTAMP": ts, "X-SIGNATURE": hsig,
        "X-PARTNER-ID": a.partner, "X-EXTERNAL-ID": ext, "CHANNEL-ID": a.channel})
    print(f"\n2) Generate QR    HTTP {code}  {out.get('responseCode')} {out.get('responseMessage')}")
    if out.get("qrContent"):
        print("   BERHASIL: QR dibuat. Isi BCA_PARTNER_ID dan BCA_CHANNEL_ID ini di NeoPhoto.py.")
    elif "Unknown client" in str(out.get("responseMessage")):
        print("   CHANNEL-ID + X-PARTNER-ID tidak cocok dengan data BCA untuk Client ID ini.")
    elif str(out.get("responseCode", "")).startswith("404"):
        print("   Header sudah diterima; Merchant / Terminal ID tidak dikenal di server ini.")


if __name__ == "__main__":
    main()
