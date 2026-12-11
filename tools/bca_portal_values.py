"""Values to paste into BCA's developer portal "Try it" form for QRIS MPM Generate
(POST /openapi/v1.0/qr/qr-mpm-generate), signed exactly like the booth app does.

Uses the BCA_* values in NeoPhoto.py. The client secret and private key are never
printed; the access token and signature printed here expire after a few minutes.

    py tools\\bca_portal_values.py                     (gets an access token itself)
    py tools\\bca_portal_values.py --token <token>     (token from the portal's access-token call)
    py tools\\bca_portal_values.py --amount 1000 --partner <X-PARTNER-ID> --channel 95251
    py tools\\bca_portal_values.py --base https://sandbox.bca.co.id   (server the portal calls)

The access token only works on the server that issued it: use --base with the host shown
in the portal's "Request URL" (sandbox.bca.co.id for the developer portal sandbox).

Paste every value within ~5 minutes (X-TIMESTAMP must still be current), and paste
the body exactly as printed: the signature is computed over it.
"""

import argparse
import base64
import datetime
import hashlib
import hmac
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bca_test import bca_settings, post   # noqa: E402  (same folder)


def main():
    s = bca_settings()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--token", default="", help="access token already obtained (skips the token call)")
    ap.add_argument("--amount", type=int, default=1000, help="rupiah, default 1000")
    ap.add_argument("--partner", default=s.get("BCA_PARTNER_ID", ""))
    ap.add_argument("--channel", default=s.get("BCA_CHANNEL_ID", "95251"))
    ap.add_argument("--merchant", default=s.get("BCA_MERCHANT_ID", ""))
    ap.add_argument("--terminal", default=s.get("BCA_TERMINAL_ID", ""))
    ap.add_argument("--minutes", type=int, default=10, help="QR valid for (BCA allows 5-120)")
    ap.add_argument("--base", default="", help="server for the token, e.g. https://sandbox.bca.co.id "
                                               "(default: the one in NeoPhoto.py)")
    a = ap.parse_args()

    cid, secret = s.get("BCA_CLIENT_ID", ""), s.get("BCA_CLIENT_SECRET", "")
    if not secret:
        sys.exit("BCA_CLIENT_SECRET di NeoPhoto.py masih kosong")
    missing = [n for n, v in (("X-PARTNER-ID (--partner)", a.partner), ("merchantId (--merchant)", a.merchant),
                              ("terminalId (--terminal)", a.terminal)) if not str(v).strip()]
    if missing:
        print("PERINGATAN, masih kosong: " + ", ".join(missing) + "\n")
    wib = datetime.timezone(datetime.timedelta(hours=7))
    stamp = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%S+07:00")

    token = a.token.strip()
    if not token:
        pem = s.get("BCA_PRIVATE_KEY_PEM", "")
        if not (cid and pem.strip()):
            sys.exit("Tanpa --token perlu BCA_CLIENT_ID dan BCA_PRIVATE_KEY_PEM di NeoPhoto.py")
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        key = serialization.load_pem_private_key(pem.strip().encode(), password=None)
        base = (a.base or s.get("BCA_BASE_URL") or (s.get("BCA_PRODUCTION_URL") if s.get("BCA_IS_PRODUCTION")
                                                     else s.get("BCA_SANDBOX_URL"))).rstrip("/")
        print(f"Access token diambil dari {base}  (harus sama dengan host di 'Request URL' portal)\n")
        ts = stamp(datetime.datetime.now(wib))
        sig = base64.b64encode(key.sign(f"{cid}|{ts}".encode(), padding.PKCS1v15(), hashes.SHA256())).decode()
        code, out = post(base + s["BCA_PATH_TOKEN"], {"grantType": "client_credentials"},
                         {"X-CLIENT-KEY": cid, "X-TIMESTAMP": ts, "X-SIGNATURE": sig})
        token = out.get("accessToken") or ""
        if not token:
            sys.exit(f"Access token gagal: HTTP {code} {out.get('responseCode')} {out.get('responseMessage')}")

    now = datetime.datetime.now(wib)
    body = {
        "partnerReferenceNo": now.strftime("%Y%m%d%H%M%S") + f"{random.randint(0, 10 ** 8 - 1):08d}",
        "amount": {"value": f"{a.amount}.00", "currency": "IDR"},
        "merchantId": a.merchant,
        "terminalId": a.terminal,
        "validityPeriod": stamp(now + datetime.timedelta(minutes=max(5, min(120, a.minutes)))),
        "additionalInfo": {"qrOption": "C"},
    }
    minified = json.dumps(body, separators=(",", ":"))
    ts = stamp(now)
    path = s.get("BCA_PATH_GENERATE", "/openapi/v1.0/qr/qr-mpm-generate")
    digest = hashlib.sha256(minified.encode()).hexdigest().lower()
    signature = base64.b64encode(hmac.new(secret.encode(), f"POST:{path}:{token}:{digest}:{ts}".encode(),
                                          hashlib.sha512).digest()).decode()
    external = f"{int(time.time() * 1000):013d}{random.randint(0, 10 ** 19 - 1):019d}"

    rows = [("X-SIGNATURE", signature), ("CHANNEL-ID", a.channel), ("Authorization", f"Bearer {token}"),
            ("X-PARTNER-ID", a.partner), ("X-TIMESTAMP", ts), ("X-EXTERNAL-ID", external)]
    print(f"Isi form QRIS MPM Generate (berlaku ~5 menit, dibuat {ts}).")
    print("Authorization: paste SEMUANYA termasuk kata 'Bearer' dan spasinya.\n")
    for name, value in rows:
        print(f"{name}\n{value}\n")
    print("body (paste persis, satu baris)")
    print(minified)


if __name__ == "__main__":
    main()
