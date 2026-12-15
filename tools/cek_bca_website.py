"""Checks, from any PC, that BCA can reach the website's QRIS endpoints (the ones BCA
calls: access token + payment notification), e.g. after moving the website to another
server or behind a Cloudflare tunnel. Sends requests that are SUPPOSED to be refused
(wrong client key, no token) and checks that the website itself answers them, not
Cloudflare, the tunnel or a dead server. Nothing secret is needed or printed.

    py tools\\cek_bca_website.py
    py tools\\cek_bca_website.py https://mainserver.neophotoindonesia.my.id
    py tools\\cek_bca_website.py --client-id <BCA_SNAP_CLIENT_ID dari .env server>
        also checks that the client ID and BCA's public key in the server's .env work
"""

import argparse
import datetime
import json
import sys
import time
import urllib.error
import urllib.request

UA = "Apache-HttpClient/4.5.13 (Java/1.8.0_291)"     # like a bank server, not a browser
WIB = datetime.timezone(datetime.timedelta(hours=7))


def post(url, headers, body):
    data = json.dumps(body, separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers=dict(
        headers, **{"Content-Type": "application/json", "User-Agent": UA}))
    return fetch(req)


def fetch(req):
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            status, raw, hdr = r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        status, raw, hdr = e.code, e.read(), e.headers
    except Exception as e:
        return 0, {}, f"tidak tersambung: {e}", {}, 0
    text = raw.decode("utf-8", "replace")
    try:
        out = json.loads(text)
    except ValueError:
        out = None
    return status, out, text, hdr, int((time.time() - started) * 1000)


def why(status, out, text, hdr):
    """Plain words for an answer that did not come from the website's BCA code."""
    low = text.lower()
    if status == 0:
        return f"Domain tidak bisa dihubungi sama sekali ({text}). Cek DNS domain di Cloudflare."
    if status in (530, 1033) or "argo tunnel" in low or "cloudflare tunnel" in low or "error 1033" in low:
        return "Tunnel Cloudflare mati / tidak tersambung ke server. Jalankan lagi cloudflared di server."
    if status in (502, 503, 504, 520, 521, 522, 523, 524):
        return (f"Cloudflare/tunnel jalan tapi web server di belakangnya tidak menjawab (HTTP {status}). "
                "Cek nginx/apache/php di server dan alamat service di setting tunnel.")
    if status in (403, 429) and ("cloudflare" in low or "cf-ray" in {k.lower() for k in hdr.keys()}) and out is None:
        return ("Diblok Cloudflare (WAF / Bot Fight Mode / Under Attack). BCA juga akan diblok. "
                "Buat rule Skip untuk path /openapi/ di Security > WAF, matikan Bot Fight Mode.")
    if status in (301, 302, 307, 308):
        return f"Dialihkan (redirect) ke {hdr.get('Location')}. BCA tidak mengikuti redirect: cek https/www."
    if status == 500 and out is None:
        return ("Website error 500: Laravel jalan tapi rusak (biasanya database mati/salah di .env, "
                "atau tabel belum dibuat). Lihat storage/logs/laravel.log di server.")
    if out is None:
        return f"Jawabannya bukan JSON (HTTP {status}), berarti bukan dari kode BCA website: {text[:200]}"
    return None


def check(name, status, out, text, hdr, ms, want_code, want_msg):
    print(f"\n{name}\n  HTTP {status}  ({ms} ms)  {text[:160]}")
    problem = why(status, out, text, hdr)
    if problem:
        print(f"  GAGAL: {problem}")
        return False
    code, msg = str(out.get("responseCode", "")), str(out.get("responseMessage", ""))
    if code == want_code and want_msg.lower() in msg.lower():
        print("  OK")
        return True
    print(f"  BEDA: harusnya {want_code} \"{want_msg}\", dapat {code} \"{msg}\"")
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("site", nargs="?", default="https://neophotoindonesia.my.id")
    ap.add_argument("--client-id", help="BCA_SNAP_CLIENT_ID di .env server (cek .env + public key BCA)")
    a = ap.parse_args()
    site = a.site.rstrip("/")
    ts = datetime.datetime.now(WIB).strftime("%Y-%m-%dT%H:%M:%S+07:00")
    print(f"Cek {site}  (jam PC ini {ts})")
    results = []

    st, out, text, hdr, ms = post(site + "/openapi/v1.0/access-token/b2b",
                                  {"X-CLIENT-KEY": "cek-neophoto", "X-TIMESTAMP": ts, "X-SIGNATURE": "dGVz"},
                                  {"grantType": "client_credentials"})
    results.append(check("1. Token (client key salah, harus ditolak website)", st, out, text, hdr, ms,
                         "4017300", "Unknown client"))

    st, out, text, hdr, ms = post(site + "/openapi/v1.0/qr/qr-mpm-notify",
                                  {"Authorization": "Bearer cek-neophoto", "X-TIMESTAMP": ts,
                                   "X-SIGNATURE": "dGVz", "X-PARTNER-ID": "0", "CHANNEL-ID": "95251",
                                   "X-EXTERNAL-ID": str(int(time.time()))},
                                  {"originalReferenceNo": "cek"})
    results.append(check("2. Notif (token asal, harus ditolak website)", st, out, text, hdr, ms,
                         "4015201", "Invalid token"))

    if a.client_id:
        st, out, text, hdr, ms = post(site + "/openapi/v1.0/access-token/b2b",
                                      {"X-CLIENT-KEY": a.client_id.strip(), "X-TIMESTAMP": ts, "X-SIGNATURE": "dGVz"},
                                      {"grantType": "client_credentials"})
        ok = check("3. Token (client ID benar, tanda tangan asal)", st, out, text, hdr, ms,
                   "4017300", "Signature")
        if not ok and out:
            msg = str(out.get("responseMessage", ""))
            if "Unknown client" in msg:
                print("  -> Client ID ini beda dengan BCA_SNAP_CLIENT_ID di .env server "
                      "(atau .env belum di-cache: php artisan config:cache).")
            elif "General Error" in msg:
                print("  -> BCA_SNAP_PUBLIC_KEY di .env server kosong/rusak. Lihat storage/logs/laravel.log ([bca] public key).")
            elif "X-TIMESTAMP" in msg:
                print("  -> Jam server dan jam PC ini selisih > 10 menit. Cek jam server (timedatectl).")
        results.append(ok)

    print("\n" + ("SEMUA OK: BCA bisa menghubungi website ini." if all(results)
                  else "ADA YANG GAGAL: perbaiki dulu sebelum BCA mengetes notif."))
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
