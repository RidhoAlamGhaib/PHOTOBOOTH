"""BCA QRIS MPM SIT: runs the scenarios of BCA's "Skenario Verifikasi API QRIS MPM
Reguler" that WE send to BCA (Generate, Inquiry, Refund), checks each answer against
the expected response code, and writes the request / response / result into a copy
of BCA's Excel file. Keys come from NeoPhoto.py (BCA_*), nothing secret is printed:
the access token and X-SIGNATURE are written in full (BCA checks them), only the Client
ID and Client Secret are shortened in the log and the Excel.

Three QRs are made, each with its own amount (logs\\bca_sit_qr_A/B/C.png):
    QR A  paid by BCA: No 8, 9, 19 (and 24 before it is paid), refunds No 32-43
    QR B  paid by BCA: full refund No 31, then inquiry No 22
    QR C  NOT paid: made with a short validityPeriod (C_VALID_MIN minutes); BCA tries to pay
          it after that, then inquiry No 26 (or all of it in one go: "expired")

    py tools\\bca_sit.py semua --xlsx Skenario.xlsx
        Everything in one go: Generate, Inquiry (unpaid), then waits (up to --wait
        minutes) for BCA to pay QR A and B, then Inquiry, Refund (field errors),
        partial refund + refund limit, full refund. The Excel is saved after each part.
    py tools\\bca_sit.py generate --xlsx Skenario.xlsx
        No 1-8 and 10-18 for Generate QR, and makes QR A, B, C.
    py tools\\bca_sit.py inquiry --xlsx logs\\SIT_hasil_....xlsx
        QR A: paid = No 9 + 19, unpaid = No 24; No 25. (No 1-7 "Any Service": Generate only.)
        --qr b: No 22 (after the full refund); --qr c: No 26 (expired QR).
    py tools\\bca_sit.py refund --xlsx ...                (after BCA paid QR A)
        No 33-36, 39-43: refund requests with one field wrong (nothing is refunded).
    py tools\\bca_sit.py refund --do partial --xlsx ...
        No 32: refund half, No 37: more than what is left, No 38: Rp100 refunds until
        BCA refuses the 4th.
    py tools\\bca_sit.py refund --do full --xlsx ...     (after BCA paid QR B)
    py tools\\bca_sit.py expired --xlsx ...
        No 26 alone: a new QR C valid C_VALID_MIN minutes, waits until it expired and BCA
        tried to pay it (press Enter), then the inquiry.
        No 31: refund QR B in full, then No 22: inquiry shows it refunded.

Without the PHOTOBOOTH source (folder UAT_BCA): put this file in a folder with
kunci_bca.txt (made on the first run, fill it in) and the private key file; results
go to the subfolder "hasil". Or copy the keys of a NeoPhoto.py once with:
    py bca_sit.py --dari-neophoto C:\\path\\NeoPhoto.py

Each run adds to the Excel given with --xlsx (the first time: BCA's file, then the
result file it wrote), so all steps end in one file to send to BCA. The full exchange
is also written to logs\\bca_sit_<time>.log. Not covered here: No 20, 21, 23, 27, 30
(tips, not used), 28 and 29 (notification: BCA calls the website), 44.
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
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
KUNCI = HERE / "kunci_bca.txt"
# Standalone (folder UAT_BCA: this file + kunci_bca.txt + the private key file, no
# PHOTOBOOTH source) or inside PHOTOBOOTH\tools (keys from NeoPhoto.py).
STANDALONE = KUNCI.exists() or not (HERE.parent / "NeoPhoto.py").exists()
LOGS = HERE / "hasil" if STANDALONE else HERE.parent / "logs"
LOGDIR = "hasil" if STANDALONE else "logs"
CMD = "py bca_sit.py" if STANDALONE else "py tools\\bca_sit.py"
STATE = LOGS / "bca_sit_state.json"
WIB = datetime.timezone(datetime.timedelta(hours=7))
STAMP = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

KUNCI_CONTOH = """# Kunci BCA untuk UAT. Isi setelah tanda =, tanpa tanda kutip.
CLIENT_ID=
CLIENT_SECRET=
PARTNER_ID=0062
CHANNEL_ID=95251
MERCHANT_ID=004096097
TERMINAL_ID=A1AAY811
SERVER=https://devapi.klikbca.com
# File private key (yang public key-nya diberikan ke BCA), satu folder dengan file ini.
PRIVATE_KEY_FILE=private_key.pem
"""


def settings_from_neophoto(path):
    """BCA_* constants of a NeoPhoto.py (read, never run)."""
    import ast
    out = {}
    for node in ast.parse(Path(path).read_text(encoding="utf-8-sig")).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name.startswith("BCA_"):
                try:
                    out[name] = ast.literal_eval(node.value)
                except ValueError:
                    pass
    return out


def settings_from_kunci():
    if not KUNCI.exists():
        KUNCI.write_text(KUNCI_CONTOH, encoding="utf-8")
        sys.exit(f"File {KUNCI.name} baru dibuat di {HERE}. Isi Client ID, Client Secret, dll, "
                 f"taruh file private key di folder yang sama, lalu jalankan lagi.")
    kv = {}
    for line in KUNCI.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            kv[k.strip().upper()] = v.strip().strip('"').strip("'")
    pem = ""
    if kv.get("PRIVATE_KEY_FILE"):
        f = Path(kv["PRIVATE_KEY_FILE"])
        f = f if f.is_absolute() else HERE / f
        if not f.exists():
            sys.exit(f"File private key tidak ada: {f}")
        pem = f.read_text(encoding="utf-8-sig")
    return {"BCA_CLIENT_ID": kv.get("CLIENT_ID", ""), "BCA_CLIENT_SECRET": kv.get("CLIENT_SECRET", ""),
            "BCA_PARTNER_ID": kv.get("PARTNER_ID", ""), "BCA_CHANNEL_ID": kv.get("CHANNEL_ID") or "95251",
            "BCA_MERCHANT_ID": kv.get("MERCHANT_ID", ""), "BCA_TERMINAL_ID": kv.get("TERMINAL_ID", ""),
            "BCA_BASE_URL": kv.get("SERVER") or "https://devapi.klikbca.com", "BCA_PRIVATE_KEY_PEM": pem}


def kunci_from_neophoto(path):
    """--dari-neophoto: write kunci_bca.txt + private_key.pem from the keys in a NeoPhoto.py."""
    s = settings_from_neophoto(path)
    if not (s.get("BCA_CLIENT_ID") and s.get("BCA_PRIVATE_KEY_PEM", "").strip()):
        sys.exit("Kunci BCA di NeoPhoto.py itu kosong.")
    (HERE / "private_key.pem").write_text(s["BCA_PRIVATE_KEY_PEM"].strip() + "\n", encoding="utf-8")
    text = KUNCI_CONTOH
    for key, name in [("CLIENT_ID", "BCA_CLIENT_ID"), ("CLIENT_SECRET", "BCA_CLIENT_SECRET"),
                      ("PARTNER_ID", "BCA_PARTNER_ID"), ("CHANNEL_ID", "BCA_CHANNEL_ID"),
                      ("MERCHANT_ID", "BCA_MERCHANT_ID"), ("TERMINAL_ID", "BCA_TERMINAL_ID")]:
        if s.get(name):
            text = "\n".join(f"{key}={s[name]}" if ln.startswith(key + "=") else ln for ln in text.split("\n"))
    KUNCI.write_text(text, encoding="utf-8")
    print(f"Kunci disalin ke {KUNCI} dan {HERE / 'private_key.pem'} (isinya tidak ditampilkan).")
    sys.exit(0)


if "--dari-neophoto" in sys.argv:
    i = sys.argv.index("--dari-neophoto")
    if i + 1 >= len(sys.argv):
        sys.exit("Pakai: py bca_sit.py --dari-neophoto <path NeoPhoto.py>")
    kunci_from_neophoto(sys.argv[i + 1])

S = settings_from_kunci() if STANDALONE else settings_from_neophoto(HERE.parent / "NeoPhoto.py")
BASE = (S.get("BCA_BASE_URL") or (S.get("BCA_PRODUCTION_URL") if S.get("BCA_IS_PRODUCTION")
                                  else S.get("BCA_SANDBOX_URL"))).rstrip("/")
CID, SECRET, PEM = S.get("BCA_CLIENT_ID", ""), S.get("BCA_CLIENT_SECRET", ""), S.get("BCA_PRIVATE_KEY_PEM", "")
PARTNER, CHANNEL = str(S.get("BCA_PARTNER_ID", "")), str(S.get("BCA_CHANNEL_ID", "95251"))
MID, TID = str(S.get("BCA_MERCHANT_ID", "")), str(S.get("BCA_TERMINAL_ID", ""))
P_TOKEN = S.get("BCA_PATH_TOKEN", "/openapi/v1.0/access-token/b2b")
P_GEN = S.get("BCA_PATH_GENERATE", "/openapi/v1.0/qr/qr-mpm-generate")
P_QUERY = S.get("BCA_PATH_QUERY", "/openapi/v1.0/qr/qr-mpm-query")
P_REFUND = "/openapi/v1.0/qr/qr-mpm-refund"

LOG_LINES = []
SIT_VERSION = "2026.12.28-full-headers"   # access token + X-SIGNATURE written in full
MASK = {}           # secret value -> label
RESULTS = {}        # scenario no -> list of (label, request text, response text, ok)


# ---------------------------------------------------------------- helpers
def now_ts():
    return datetime.datetime.now(WIB).strftime("%Y-%m-%dT%H:%M:%S+07:00")


def ext_id():
    return f"{int(time.time() * 1000):013d}{random.randint(0, 10 ** 19 - 1):019d}"


def pref_no():
    return datetime.datetime.now().strftime("%Y%m%d%H%M%S") + f"{random.randint(0, 10 ** 8 - 1):08d}"


def mask(text):
    text = str(text)
    for secret, label in MASK.items():
        if secret and secret in text:
            text = text.replace(secret, f"{secret[:4]}…{secret[-4:]} ({label})")
    return text


def hmac_sig(path, token, body_text, ts, secret=None):
    digest = hashlib.sha256(body_text.encode()).hexdigest().lower()
    raw = hmac.new((secret or SECRET).encode(), f"POST:{path}:{token}:{digest}:{ts}".encode(),
                   hashlib.sha512).digest()
    return base64.b64encode(raw).decode()


def send(path, body, headers):
    global LOG_LINES
    """POST; returns (status, json, request text, response text). Headers in full (BCA
    asked for the whole access token and X-SIGNATURE); Client ID / Secret shortened."""
    body_text = json.dumps(body, separators=(",", ":"))
    req_text = f"POST {BASE}{path}\n" + "\n".join(f"{k}: {v}" for k, v in headers.items()) + f"\n\n{body_text}"
    req = urllib.request.Request(BASE + path, data=body_text.encode(), method="POST",
                                 headers=dict(headers, **{"Content-Type": "application/json"}))
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except Exception as e:
        status, raw = 0, json.dumps({"responseMessage": f"tidak tersambung: {e}"}).encode()
    text = raw.decode("utf-8", "replace")
    try:
        out = json.loads(text or "{}")
    except ValueError:
        out = {"responseMessage": "(bukan JSON)", "_raw": text[:500]}
    resp_text = f"HTTP {status} ({int((time.time() - started) * 1000)} ms)\n{text}"
    # Masked when the log is written: the token is known only after its own answer.
    LOG_LINES += ["=" * 78, req_text, "-" * 78, resp_text]
    return status, out, mask(req_text), mask(resp_text)


def token():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    key = serialization.load_pem_private_key(PEM.strip().encode(), password=None)
    ts = now_ts()
    sig = base64.b64encode(key.sign(f"{CID}|{ts}".encode(), padding.PKCS1v15(), hashes.SHA256())).decode()
    st, out, _, _ = send(P_TOKEN, {"grantType": "client_credentials"},
                         {"X-CLIENT-KEY": CID, "X-TIMESTAMP": ts, "X-SIGNATURE": sig})
    tok = out.get("accessToken")
    if not tok:
        sys.exit(f"Access token gagal: HTTP {st} {out.get('responseCode')} {out.get('responseMessage')}")
    return tok           # not masked: BCA wants the whole token in the request headers


def call(path, tok, body, *, ts=None, ext=None, partner=None, channel=None, bearer=None,
         secret=None, drop_header=None):
    ts = ts or now_ts()
    body_text = json.dumps(body, separators=(",", ":"))
    headers = {
        "Authorization": f"Bearer {bearer or tok}",
        "X-TIMESTAMP": ts,
        "X-SIGNATURE": hmac_sig(path, bearer or tok, body_text, ts, secret),
        "X-PARTNER-ID": PARTNER if partner is None else partner,
        "X-EXTERNAL-ID": ext or ext_id(),
        "CHANNEL-ID": CHANNEL if channel is None else channel,
    }
    if drop_header:
        headers.pop(drop_header, None)
    return send(path, body, headers)


def record(no, label, expect, st, out, req, resp, message_has=None, also=None):
    code = str(out.get("responseCode", ""))
    ok = code == expect and (message_has is None or message_has.lower() in str(out.get("responseMessage", "")).lower())
    if ok and also:
        ok = also(out)
    RESULTS.setdefault(no, []).append((label, req, resp, ok))
    print(f"  {'OK   ' if ok else 'BEDA '} No {no:<3} {label:<46} harap {expect}  dapat {code or st} "
          f"{out.get('responseMessage', '')}")
    return ok


def load_state():
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if st.get("referenceNo") and "a" not in st:      # file of an older version: one QR only
        st = {"a": st}
    return st


def save_state(st):
    LOGS.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")


# The three QRs of one run. Each has its own amount: BCA UAT answered 5004700 General
# Error to a new QR with the same amount as a QR that was still open on the terminal.
QRS = {
    "a": ("QR A", "No 8/9: dibayar tim BCA, lalu inquiry (No 19) dan refund (No 32-43)", (1001, 1999)),
    "b": ("QR B", "dibayar tim BCA, lalu refund penuh (No 31) dan inquiry sesudahnya (No 22)", (2001, 2999)),
    "c": ("QR C", "JANGAN dibayar dulu: No 26 (QR kedaluwarsa), dicoba bayar setelah kedaluwarsa", (3001, 3999)),
}


def rand_amount(key="a"):
    low, high = QRS[key][2]
    return f"{random.randint(low, high)}.00"


def gen_body(amount=None, currency="IDR", mid=None, tid=None, pref=None):
    return {"partnerReferenceNo": pref or pref_no(),
            "amount": {"value": amount or rand_amount(), "currency": currency},
            "merchantId": MID if mid is None else mid,
            "terminalId": TID if tid is None else tid,
            "additionalInfo": {"qrOption": "C"}}


def inq_body(ref, pref):
    return {"originalPartnerReferenceNo": pref, "originalReferenceNo": ref, "serviceCode": "47",
            "merchantId": MID, "additionalInfo": {"terminalId": TID}}


def rupiah(value):
    return "Rp" + f"{float(value):,.0f}".replace(",", ".")


# QR C (No 26) expires after this many minutes (BCA: validityPeriod min 5, max 120 minutes
# after creation, blank = 60). BCA UAT reads the time 7 hours off: for an expiry at 10:10:10
# +07:00 it must be sent as 03:10:10+07:00 (BCA's instruction), so 7 hours are taken off.
C_VALID_MIN = 6
BCA_UAT_SHIFT_H = 7


def validity_period(minutes):
    t = datetime.datetime.now(WIB) + datetime.timedelta(minutes=minutes, hours=-BCA_UAT_SHIFT_H)
    return t.strftime("%Y-%m-%dT%H:%M:%S+07:00")


def make_qr(tok, key, record_no=None):
    """Generate QR `key` (a/b/c); a 5xx is tried again with a new amount. Saved in the state.
    QR C gets a validityPeriod of C_VALID_MIN minutes (No 26)."""
    for attempt in range(3):
        body = gen_body(amount=rand_amount(key))
        if key == "c":
            body["validityPeriod"] = validity_period(C_VALID_MIN)
        st, out, rq, rs = call(P_GEN, tok, body)
        if not (500 <= int(st or 0) < 600) or attempt == 2:
            break
        print(f"  {QRS[key][0]}: BCA menjawab {out.get('responseCode')} {out.get('responseMessage')}, "
              f"coba lagi 20 detik (nominal lain)")
        time.sleep(20)
    if record_no:
        ok = record(record_no, "format sesuai, X-PARTNER-ID & CHANNEL-ID sesuai", "2004700", st, out, rq, rs,
                    also=lambda o: bool(o.get("qrContent")))
    else:
        ok = str(out.get("responseCode")) == "2004700" and bool(out.get("qrContent"))
        if not ok:
            print(f"  {QRS[key][0]} gagal dibuat: HTTP {st} {out.get('responseCode')} {out.get('responseMessage')}")
    if not ok:
        return None
    qr = {"referenceNo": out.get("referenceNo"), "partnerReferenceNo": body["partnerReferenceNo"],
          "amount": body["amount"]["value"], "qrContent": out.get("qrContent"), "at": now_ts(),
          "made": time.time()}
    if key == "c":
        qr["validityPeriod"] = body["validityPeriod"]
        qr["expires"] = time.time() + C_VALID_MIN * 60
    state = load_state()
    if state.get(key):                    # keep the old one: BCA may have paid that one
        state["history"] = (state.get("history") or [])[-29:] + [dict(state[key], key=key)]
    state[key] = qr
    save_state(state)
    png = LOGS / f"bca_sit_qr_{key.upper()}.png"
    try:
        import qrcode
        qrcode.make(qr["qrContent"]).save(png)
    except Exception as e:
        png = f"(gambar tidak dibuat: {e})"
    print(f"\n  {QRS[key][0]} {rupiah(qr['amount'])} - {QRS[key][1]}\n"
          f"    referenceNo {qr['referenceNo']}  partnerReferenceNo {qr['partnerReferenceNo']}\n"
          f"    gambar: {png}")
    return qr


# ---------------------------------------------------------------- scenarios
def common(path, sc, tok, make_body, service):
    """No 1-7 (Any Service): one field wrong each time."""
    pre = f"{service}: "
    st, out, rq, rs = call(path, tok, make_body(), bearer="TokenAsal" + ext_id()[:20])
    record(1, pre + "access token asal", f"401{sc}01", st, out, rq, rs)
    st, out, rq, rs = call(path, tok, make_body(), secret="secret-asal")
    record(2, pre + "signature asal", f"401{sc}00", st, out, rq, rs)
    st, out, rq, rs = call(path, tok, make_body(), channel=CHANNEL + "X", partner=PARTNER + "!")
    record(3, pre + "CHANNEL-ID tidak sesuai X-PARTNER-ID", f"401{sc}00", st, out, rq, rs, "Unknown client")
    body = make_body()
    body.pop("merchantId", None)
    st, out, rq, rs = call(path, tok, body)
    record(4, pre + "tanpa merchantId (mandatory)", f"400{sc}02", st, out, rq, rs)
    body = make_body()
    body["merchantId"] = "ABC"
    st, out, rq, rs = call(path, tok, body)
    record(5, pre + "merchantId format salah", f"400{sc}01", st, out, rq, rs)
    st, out, rq, rs = call(path, tok, make_body(), ts=datetime.datetime.now().strftime("%d-%m-%Y %H:%M:%S"))
    record(6, pre + "X-TIMESTAMP format salah", f"400{sc}01", st, out, rq, rs)
    ext = ext_id()
    body7 = make_body()
    if "amount" in body7:
        body7["amount"]["value"] = f"{random.randint(5001, 5999)}.00"   # not the amount of QR A/B/C
    call(path, tok, body7, ext=ext)
    body7b = json.loads(json.dumps(body7))
    if "partnerReferenceNo" in body7b:
        # Generate: a NEW QR (own partnerReferenceNo and amount), only the X-EXTERNAL-ID is
        # the same. With the same body BCA answers 4094701 "Duplicate partnerReferenceNo".
        body7b["partnerReferenceNo"] = pref_no()
        body7b["amount"]["value"] = f"{random.randint(6001, 6999)}.00"
    st, out, rq, rs = call(path, tok, body7b, ext=ext)
    record(7, pre + "X-EXTERNAL-ID dipakai ulang", f"409{sc}00", st, out, rq, rs)


def run_generate(tok):
    print("\nGenerate QR (service code 47)")
    # The QRs first, before any other QR is made (see QRS). QRs of an earlier run are forgotten.
    save_state({})
    make_qr(tok, "a", record_no=8)
    make_qr(tok, "b")
    make_qr(tok, "c")
    common(P_GEN, "47", tok, gen_body, "Generate")
    for no, label, kw in [(10, "X-PARTNER-ID salah", {"partner": PARTNER + "!"}),
                          (11, "CHANNEL-ID salah", {"channel": CHANNEL + "X"}),
                          (12, "X-PARTNER-ID & CHANNEL-ID salah", {"partner": PARTNER + "!", "channel": CHANNEL + "X"})]:
        st, out, rq, rs = call(P_GEN, tok, gen_body(), **kw)
        record(no, label, "4014700", st, out, rq, rs, "Unknown client")
    st, out, rq, rs = call(P_GEN, tok, gen_body(amount="11000000.00"))
    record(13, "amount Rp11.000.000 (QR jadi, bayar nanti gagal)", "2004700", st, out, rq, rs)
    wrong_mid = MID[:-1] + ("1" if MID[-1:] != "1" else "2")
    st, out, rq, rs = call(P_GEN, tok, gen_body(mid=wrong_mid))
    record(14, f"merchantId salah ({wrong_mid})", "4044708", st, out, rq, rs)
    wrong_tid = TID[:-1] + ("1" if TID[-1:] != "1" else "2")
    st, out, rq, rs = call(P_GEN, tok, gen_body(tid=wrong_tid))
    record(15, f"terminalId salah ({wrong_tid})", "4044708", st, out, rq, rs)
    st, out, rq, rs = call(P_GEN, tok, gen_body(tid=(TID + "123456789")[:17]))
    record(16, "terminalId 17 karakter", "4004701", st, out, rq, rs)
    st, out, rq, rs = call(P_GEN, tok, gen_body(currency="IDRR"))
    record(17, "currency IDRR", "4004701", st, out, rq, rs)
    st, out, rq, rs = call(P_GEN, tok, gen_body(amount="1234567891234567.00"))
    record(18, "amount 16 digit", "4004701", st, out, rq, rs)
    state = load_state()
    if state.get("c"):
        print(f"\n  QR C (No 26): minta tim BCA coba bayar SETELAH jam {c_pay_after(state['c']):%H:%M} "
              f"(harus gagal), lalu jalankan: {CMD} inquiry --qr c --xlsx <file hasil>")


def c_pay_after(qc):
    """When BCA should try to pay QR C: a minute after it expired (old states: 90 min)."""
    return datetime.datetime.fromtimestamp(qc.get("expires", qc.get("made", time.time()) + 89 * 60) + 60)


def run_expired(tok):
    """No 26 in one go: a new QR C with a short validityPeriod, wait until it expired and
    BCA tried to pay it, then the inquiry."""
    print(f"\nNo 26 (QR kedaluwarsa): QR C baru, berlaku {C_VALID_MIN} menit "
          f"(validityPeriod dikirim {BCA_UAT_SHIFT_H} jam lebih awal, sesuai arahan BCA)")
    qc = make_qr(tok, "c")
    if not qc:
        return
    after = c_pay_after(qc)
    print(f"\n  Kirim {LOGS / 'bca_sit_qr_C.png'} ke grup WA BCA: minta dicoba bayar SETELAH jam "
          f"{after:%H:%M} (harus gagal karena QR sudah kedaluwarsa).")
    while time.time() < after.timestamp():
        left = int(after.timestamp() - time.time())
        print(f"\r  QR C kedaluwarsa, BCA boleh coba bayar dalam {left // 60:02d}:{left % 60:02d} ", end="", flush=True)
        time.sleep(1)
    print("\n")
    try:
        input("  Tekan Enter setelah tim BCA bilang sudah mencoba bayar QR C... ")
    except EOFError:
        pass
    run_inquiry(token(), key="c")


def remember_paid(key, out):
    state = load_state()
    qr = state.get(key) or {}
    info = out.get("additionalInfo") or {}
    qr.update({"paidTime": out.get("paidTime") or qr.get("paidTime"),
               "issuerReferenceNumber": info.get("issuerReferenceNumber") or qr.get("issuerReferenceNumber"),
               "issuerName": info.get("issuerName") or qr.get("issuerName"),
               "paidAmount": (out.get("amount") or {}).get("value") or qr.get("paidAmount") or qr.get("amount")})
    state[key] = qr
    save_state(state)


def refund_info(out):
    info = out.get("additionalInfo") or {}
    return info.get("refundInfo") or out.get("refundInfo") or {}


def known_qrs(key):
    """Earlier QRs of this kind, newest first: the state's history plus every QR the
    logs in the results folder show (a QR made by an older version or another run)."""
    low, high = QRS[key][2]
    found = [q for q in (load_state().get("history") or []) if q.get("key") == key]
    for log in sorted(LOGS.glob("bca_sit_*.log"), key=lambda f: f.stat().st_mtime):
        try:
            chunks = log.read_text(encoding="utf-8", errors="replace").split("=" * 78)
        except OSError:
            continue
        for ch in chunks:
            if "qr-mpm-generate" not in ch or "-" * 78 not in ch:
                continue
            req, resp = ch.split("-" * 78, 1)
            try:
                body = json.loads(req.strip().split("\n\n", 1)[1])
                out = json.loads(resp.strip().split("\n", 1)[1])
                amount = float(body["amount"]["value"])
            except (ValueError, KeyError, IndexError, TypeError):
                continue
            ts = next((l.split(": ", 1)[1] for l in req.splitlines() if l.startswith("X-TIMESTAMP: ")), "")
            if str(out.get("responseCode")) == "2004700" and low <= amount <= high and out.get("referenceNo"):
                found.append({"referenceNo": out["referenceNo"], "partnerReferenceNo": body["partnerReferenceNo"],
                              "amount": body["amount"]["value"], "at": ts, "key": key})
    seen, out = set(), []
    for q in sorted(found, key=lambda q: str(q.get("at") or ""), reverse=True):
        if q.get("referenceNo") and q["referenceNo"] not in seen:
            seen.add(q["referenceNo"])
            out.append(q)
    return out


def find_paid(tok, key):
    """The current QR `key` is not paid: is an earlier one? (BCA paid a QR, then
    'generate' ran again and made a new one.) Makes the paid one the current QR."""
    state = load_state()
    cur = state.get(key) or {}
    for q in known_qrs(key)[:15]:
        if q["referenceNo"] == cur.get("referenceNo"):
            continue
        _, out, _, _ = call(P_QUERY, tok, inq_body(q["referenceNo"], q["partnerReferenceNo"]))
        if str(out.get("latestTransactionStatus", "")) in ("00", "04"):
            print(f"  {QRS[key][0]} terakhir belum dibayar, tapi {QRS[key][0]} lama {rupiah(q['amount'])} "
                  f"(dibuat {q.get('at') or '?'}, referenceNo {q['referenceNo']}) SUDAH dibayar: inquiry pakai itu.")
            state["history"] = (state.get("history") or [])[-29:] + ([dict(cur, key=key)] if cur else [])
            state[key] = {k: v for k, v in q.items() if k != "key"}
            save_state(state)
            return q
    return None


# SNAP latestTransactionStatus
STATUS_TEXT = {"00": "SUDAH DIBAYAR", "01": "baru dibuat", "02": "sedang dibayar", "03": "belum dibayar",
               "04": "dibayar lalu di-refund", "05": "dibatalkan", "06": "gagal / kedaluwarsa",
               "07": "tidak ditemukan"}


def check_all(tok):
    """Status at BCA of every QR this folder knows (state + logs). Nothing goes to the Excel."""
    state = load_state()
    rows = []
    for key in "abc":
        cur = state.get(key) or {}
        qrs = known_qrs(key)
        if cur.get("referenceNo") and cur["referenceNo"] not in {q["referenceNo"] for q in qrs}:
            qrs.insert(0, dict(cur, key=key))
        for q in qrs[:15]:
            _, out, _, _ = call(P_QUERY, tok, inq_body(q["referenceNo"], q["partnerReferenceNo"]))
            code = str(out.get("latestTransactionStatus", "") or "")
            text = STATUS_TEXT.get(code) or f"{out.get('responseCode')} {out.get('responseMessage')}"
            mark = "  <- dipakai inquiry" if q["referenceNo"] == cur.get("referenceNo") else ""
            rows.append(f"  {QRS[key][0]}  {rupiah(q['amount']):>9}  dibuat {str(q.get('at') or '?')[:19]:19}  "
                        f"{text}{' ' + str(out.get('paidTime')) if out.get('paidTime') else ''}{mark}")
    print("\nStatus semua QR di BCA (nominal, jam dibuat, status):")
    print("\n".join(rows) or "  (belum ada QR di folder ini)")
    print("\nQR yang dibayar tim BCA harus muncul 'SUDAH DIBAYAR'. Tidak ada? Tanyakan ke BCA nominal\n"
          "dan jam QR yang mereka bayar: bisa QR dari run lain / PC lain, atau pembayarannya belum masuk.")


def run_inquiry(tok, ref=None, pref=None, key="a"):
    """Inquiry on QR `key`: a = No 9, 19 or 24 and 25; b = No 22 (after refund); c = No 26."""
    print(f"\nInquiry (service code 51), {QRS[key][0]}")
    if key in ("a", "b") and not ref and not paid_now(tok, key):
        find_paid(tok, key)
    qr = load_state().get(key) or {}
    ref = ref or qr.get("referenceNo")
    pref = pref or qr.get("partnerReferenceNo")
    status = ""
    if not (ref and pref):
        print(f"  Belum ada {QRS[key][0]} dari langkah 'generate' (atau isi --ref dan --pref)")
    elif key == "c":
        st, out, rq, rs = call(P_QUERY, tok, inq_body(ref, pref))
        status = str(out.get("latestTransactionStatus", ""))
        if record(26, f"QR kedaluwarsa (validityPeriod {C_VALID_MIN} menit, dicoba bayar setelah kedaluwarsa)",
                  "4035100", st, out, rq, rs,
                  also=lambda o: str(o.get("latestTransactionStatus")) == "06"):
            state = load_state()
            state["c"]["done"] = True
            save_state(state)
        return False
    elif key == "b":
        st, out, rq, rs = call(P_QUERY, tok, inq_body(ref, pref))
        status = str(out.get("latestTransactionStatus", ""))
        if status in ("00", "04"):
            remember_paid("b", out)
        if refund_info(out):
            record(22, "QR sudah di-refund penuh", "2005100", st, out, rq, rs,
                   also=lambda o: float((refund_info(o).get("availableAmount") or {}).get("value") or 0) == 0)
        return status in ("00", "04")
    else:
        # No 1-7 ("Any Service") are tested on Generate only, as BCA asked.
        st, out, rq, rs = call(P_QUERY, tok, inq_body(ref, pref))
        status = str(out.get("latestTransactionStatus", ""))
        if status in ("00", "04"):     # 04: paid, and (partly) refunded since
            remember_paid("a", out)
            if status == "00":
                record(9, "QR A dibayar tim BCA (inquiry status 00)", "2005100", st, out, rq, rs,
                       also=lambda o: str(o.get("latestTransactionStatus")) == "00")
                record(19, "QR sudah dibayar (tanpa tips)", "2005100", st, out, rq, rs,
                       also=lambda o: str(o.get("latestTransactionStatus")) == "00")
        else:
            record(24, "QR belum dibayar", "2005100", st, out, rq, rs,
                   also=lambda o: str(o.get("latestTransactionStatus")) == "03")
            print("  (QR A belum dibayar: setelah tim BCA bayar, jalankan inquiry lagi untuk No 9 dan 19)")
    st, out, rq, rs = call(P_QUERY, tok, inq_body(f"{random.getrandbits(128):032x}", pref_no()))
    record(25, "data tidak ditemukan (referensi asal)", "4045101", st, out, rq, rs)
    return status in ("00", "04")


def paid_now(tok, key):
    qr = load_state().get(key) or {}
    if not qr.get("referenceNo"):
        return False
    _, out, _, _ = call(P_QUERY, tok, inq_body(qr["referenceNo"], qr["partnerReferenceNo"]))
    if str(out.get("latestTransactionStatus", "")) in ("00", "04"):
        remember_paid(key, out)
        return True
    return False


def wait_paid(minutes, keys=("a", "b")):
    """Ask BCA every 20 s whether the QRs are paid (not written to the Excel). Returns the paid ones."""
    state = load_state()
    keys = [k for k in keys if (state.get(k) or {}).get("referenceNo")]
    if not keys:
        return set()
    print(f"\nMenunggu tim BCA membayar (maks {minutes} menit). Kirim gambar ini ke grup WA BCA:")
    for k in keys:
        print(f"  {LOGDIR}\\bca_sit_qr_{k.upper()}.png  {QRS[k][0]} {rupiah(state[k]['amount'])}")
    print("  (QR C jangan dibayar sekarang.)  Ctrl+C untuk berhenti.")
    end = time.time() + minutes * 60
    tok, tok_at = token(), time.time()
    paid = set()
    while time.time() < end and len(paid) < len(keys):
        if time.time() - tok_at > 600:
            tok, tok_at = token(), time.time()
        for k in keys:
            if k not in paid and paid_now(tok, k):
                paid.add(k)
                print(f"  {QRS[k][0]} sudah dibayar.")
        if len(paid) < len(keys):
            wait = ", ".join(QRS[k][0] for k in keys if k not in paid)
            print(f"  belum dibayar: {wait}, sisa {int((end - time.time()) / 60)} menit", flush=True)
            time.sleep(20)
    if len(paid) < len(keys):
        print("  Belum semua dibayar sampai batas waktu. Setelah dibayar jalankan lagi (lihat bawah).")
    return paid


def refund_body(qr, amount=None, **change):
    body = {"merchantId": MID,
            "originalPartnerReferenceNo": qr["partnerReferenceNo"],
            "originalReferenceNo": qr["referenceNo"],
            "partnerRefundNo": qr.get("issuerReferenceNumber") or "",
            "refundAmount": {"value": amount or qr.get("paidAmount") or qr["amount"], "currency": "IDR"},
            "additionalInfo": {"terminalId": TID, "transactionDate": qr.get("paidTime") or "",
                               "issuerName": qr.get("issuerName") or ""}}
    for key, value in change.items():
        target = body["additionalInfo"] if key in ("terminalId", "transactionDate") else body
        if value is None:
            target.pop(key, None)
        else:
            target[key] = value
    return body


def run_refund(tok, do):
    """negative = No 33-36, 39-43 (QR A, nothing refunded); partial = No 32, 37, 38 (QR A);
    full = No 31 (QR B), then inquiry No 22."""
    print(f"\nRefund (service code 78): {do}")
    state = load_state()
    key = "b" if do == "full" else "a"
    qr = state.get(key) or {}
    if not qr.get("paidTime"):
        print(f"  {QRS[key][0]} belum dibayar (atau belum di-inquiry): No "
              f"{'31, 22' if key == 'b' else '32-43'} dilewati.")
        return False
    if do == "full":
        st, out, rq, rs = call(P_REFUND, tok, refund_body(qr))
        record(31, "refund penuh", "2007800", st, out, rq, rs)
        run_inquiry(tok, key="b")
        return True
    if do == "partial":
        total = float(qr.get("paidAmount") or qr["amount"])
        half = f"{int(total // 2)}.00"
        st, out, rq, rs = call(P_REFUND, tok, refund_body(qr, half))
        done = 1 if record(32, f"refund sebagian ({rupiah(half)})", "2007800", st, out, rq, rs) else 0
        st, out, rq, rs = call(P_REFUND, tok, refund_body(qr, f"{total:.2f}"))
        record(37, "refund > sisa (available amount)", "4047813", st, out, rq, rs)
        # No 38: at most 3 refunds per transaction. Rp100 each until BCA refuses.
        for _ in range(5):
            st, out, rq, rs = call(P_REFUND, tok, refund_body(qr, "100.00"))
            code = str(out.get("responseCode", ""))
            if code == "2007800":
                done += 1
                print(f"  (refund Rp100 berhasil, sudah {done}x refund)")
                continue
            record(38, f"refund ke-{done + 1} (sudah {done}x refund sebelumnya)", "4037815", st, out, rq, rs)
            break
        else:
            record(38, f"refund ke-{done} masih diterima", "4037815", st, out, rq, rs)
        return True
    cases = [
        (33, "merchantId kosong", "4007802", {"merchantId": None}),
        (34, "originalPartnerReferenceNo > 64 karakter", "4007801", {"originalPartnerReferenceNo": "9" * 65}),
        (35, "partnerRefundNo tidak sesuai", "4047801", {"partnerRefundNo": "000000000001"}),
        (39, "originalReferenceNo kosong", "4007802", {"originalReferenceNo": None}),
        (40, "transactionDate format salah", "4007801", {"transactionDate": "2026-12-09"}),
        (41, "originalPartnerReferenceNo kosong", "4007802", {"originalPartnerReferenceNo": None}),
        (42, "terminalId kosong", "4007802", {"terminalId": None}),
    ]
    for no, label, expect, change in cases:
        st, out, rq, rs = call(P_REFUND, tok, refund_body(qr, **change))
        record(no, label, expect, st, out, rq, rs)
    body = refund_body(qr)
    body["refundAmount"]["currency"] = "IDRR"
    st, out, rq, rs = call(P_REFUND, tok, body)
    record(36, "currency bukan IDR", "4007801", st, out, rq, rs)
    body = refund_body(qr)
    body["refundAmount"]["value"] = str(int(float(body["refundAmount"]["value"])))
    st, out, rq, rs = call(P_REFUND, tok, body)
    record(43, f"amount tanpa desimal ({body['refundAmount']['value']})", "4007801", st, out, rq, rs)
    return True


# ---------------------------------------------------------------- output
NOTES = {
    9: "Pembayaran QR A (No 8) oleh tim BCA; status dibayar dicek dengan Inquiry.",
    26: "QR C dibuat dengan validityPeriod pendek (sesuai arahan BCA: waktu dikurangi 7 jam di UAT), "
        "tim BCA mencoba bayar setelah kedaluwarsa, status dicek dengan Inquiry.",
    20: "Tidak dipakai: merchant tidak memakai fitur tips.",
    21: "Tidak dipakai: merchant tidak memakai fitur tips.",
    23: "Tidak dipakai: merchant tidak memakai fitur tips.",
    27: "Tidak dipakai: merchant tidak memakai fitur tips.",
    30: "Tidak dipakai: merchant tidak memakai fitur tips.",
}


STALE_NOTES = ("Perlu pembayaran 1,5 jam", "Perlu 4 kali refund")


def _blocks(value):
    """"[label]\ntext\n\n[label]\ntext" -> {label: text} (in order)."""
    import re
    out = {}
    for m in re.finditer(r"^\[([^\]\n]+)\]\n(.*?)(?=\n\n\[[^\]\n]+\]\n|\Z)", str(value or ""), re.S | re.M):
        out[m.group(1)] = m.group(2)
    return out


def write_xlsx(src):
    try:
        import openpyxl
        from openpyxl.styles import Alignment
    except ImportError:
        print("\nopenpyxl belum ada (py -m pip install openpyxl): hasil hanya di log")
        return None
    wb = openpyxl.load_workbook(src)
    ws = wb["QRIS"] if "QRIS" in wb.sheetnames else wb.worksheets[0]
    header = next(r for r in range(1, 40) if str(ws.cell(r, 1).value or "").strip() == "No")
    cols = {str(c.value).strip(): c.column for c in ws[header] if c.value}
    rows = {str(ws.cell(r, 1).value).strip(): r for r in range(header + 1, ws.max_row + 1)
            if ws.cell(r, 1).value is not None}
    wrap = Alignment(wrap_text=True, vertical="top")
    for no, items in RESULTS.items():
        r = rows.get(str(no))
        if not r:
            continue
        new = {"Request": {label: q for label, q, _, _ in items},
               "Response": {label: s for label, _, s, _ in items},
               "Result": {label: "Sesuai" if ok else "Tidak sesuai" for label, _, _, ok in items}}
        for key, blocks in new.items():
            # Keep what an earlier step wrote in this cell (No 1-7: Generate, then
            # Inquiry); a block with the same label is replaced when a step is run again.
            merged = _blocks(ws.cell(r, cols[key]).value)
            merged.update(blocks)
            cell = ws.cell(r, cols[key])
            cell.value = "\n\n".join(f"[{label}]\n{text}" for label, text in merged.items())[:32000]
            cell.alignment = wrap
        # Notes an older version wrote for a scenario it skipped, now that it was run.
        if cols.get("Notes") and str(ws.cell(r, cols["Notes"]).value or "").startswith(STALE_NOTES):
            ws.cell(r, cols["Notes"]).value = None
    for r in range(1, header):
        v = str(ws.cell(r, 1).value or "")
        if v.startswith("Tanggal Pengujian"):
            ws.cell(r, 1).value = f"Tanggal Pengujian: {datetime.datetime.now():%d-%m-%Y}"
        elif v.startswith("Nama Layanan API") and not v.split(":", 1)[1].strip():
            ws.cell(r, 1).value = "Nama Layanan API: QRIS MPM Reguler (Generate, Inquiry, Notification, Refund)"
        elif v.startswith("Nama Pengguna Layanan") and not v.split(":", 1)[1].strip():
            ws.cell(r, 1).value = "Nama Pengguna Layanan: NEO PHOTO"
    notes_col = cols.get("Notes")
    if notes_col:
        for no, note in NOTES.items():
            r = rows.get(str(no))
            if r and not str(ws.cell(r, notes_col).value or "").strip():
                ws.cell(r, notes_col).value = note
                ws.cell(r, notes_col).alignment = wrap
    out = LOGS / f"SIT_hasil_{STAMP}.xlsx"
    wb.save(out)
    return out


def find_xlsx(name):
    """--xlsx as typed, else next to this script, else in its results folder; "baru" =
    the newest SIT_hasil_*.xlsx there (so it works from any folder)."""
    if str(name).strip().lower() in ("baru", "terbaru", "latest"):
        found = sorted(LOGS.glob("SIT_hasil_*.xlsx"), key=lambda f: f.stat().st_mtime)
        if not found:
            sys.exit(f"Belum ada SIT_hasil_*.xlsx di {LOGS}")
        return str(found[-1])
    p = Path(name)
    for cand in (p, HERE / p, LOGS / p.name):
        if cand.exists():
            return str(cand)
    sys.exit(f"File Excel tidak ditemukan: {name}\n  dicari di: {Path.cwd() / p}, {HERE / p}, "
             f"{LOGS / p.name}\n  Pakai --xlsx baru untuk hasil paling baru di {LOGS}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("semua", "generate", "inquiry", "refund", "cek", "expired"))
    ap.add_argument("--wait", type=int, default=60, help="semua: menit menunggu QR dibayar (default 60)")
    ap.add_argument("--xlsx", help="file Excel skenario BCA (atau hasil langkah sebelumnya); "
                                   "'baru' = SIT_hasil_*.xlsx paling baru di folder hasil")
    ap.add_argument("--do", choices=("negative", "partial", "full"), default="negative",
                    help="refund: negative = field salah (tanpa refund), partial = No 32, 37, 38, full = No 31 + 22")
    ap.add_argument("--qr", choices=("a", "b", "c"), default="a",
                    help="inquiry: QR mana (a = No 19/24, b = No 22 setelah refund penuh, c = No 26 kedaluwarsa)")
    ap.add_argument("--ref", help="inquiry: referenceNo QR lain (default: dari langkah generate)")
    ap.add_argument("--pref", help="inquiry: partnerReferenceNo QR lain")
    a = ap.parse_args()
    if not (CID and SECRET and PEM.strip() and MID and TID and PARTNER):
        sys.exit("Isi BCA_CLIENT_ID, BCA_CLIENT_SECRET, BCA_PRIVATE_KEY_PEM, BCA_MERCHANT_ID, "
                 "BCA_TERMINAL_ID dan BCA_PARTNER_ID di NeoPhoto.py dulu")
    MASK.update({CID: "Client ID", SECRET: "Client Secret"})
    LOGS.mkdir(exist_ok=True)
    if a.xlsx:
        a.xlsx = find_xlsx(a.xlsx)
        print(f"Excel: {a.xlsx}")
    print(f"bca_sit {SIT_VERSION}: Authorization dan X-SIGNATURE ditulis LENGKAP (tanpa dipotong)")
    print(f"server {BASE}   merchant {MID}   terminal {TID}   partner {PARTNER}   channel {CHANNEL}")
    tok = token()

    def save():
        if a.xlsx and RESULTS:
            out = write_xlsx(a.xlsx)
            if out:
                print(f"  (Excel tersimpan: {out})")

    try:
        if a.step == "semua":
            run_generate(tok)
            save()
            run_inquiry(token())                     # QR A not paid yet: No 24, 25, 1-7
            save()
            paid = wait_paid(a.wait)
            if "a" in paid:
                tok = token()
                run_inquiry(tok)                     # No 9, 19
                save()
                run_refund(tok, "negative")          # No 33-36, 39-43
                save()
                run_refund(token(), "partial")       # No 32, 37, 38
                save()
            if "b" in paid:
                run_refund(token(), "full")          # No 31, 22
        elif a.step == "generate":
            run_generate(tok)
        elif a.step == "inquiry":
            run_inquiry(tok, a.ref, a.pref, a.qr)
        elif a.step == "cek":
            check_all(tok)
        elif a.step == "expired":
            run_expired(tok)
        else:
            run_refund(tok, a.do)
    finally:
        log = LOGS / f"bca_sit_{a.step}_{STAMP}.log"
        log.write_text(mask("\n".join(LOG_LINES)) + "\n", encoding="utf-8")
        total = sum(len(v) for v in RESULTS.values())
        ok = sum(1 for v in RESULTS.values() for item in v if item[3])
        print(f"\n{ok}/{total} sesuai harapan. Log lengkap: {log}")
        out = None
        if a.xlsx and RESULTS:
            out = write_xlsx(a.xlsx)
            if out:
                print(f"Hasil di Excel: {out}  (pakai file ini untuk --xlsx langkah berikutnya)")
        todo(out or a.xlsx)


def todo(xlsx):
    """What is still open, with the command for it."""
    state = load_state()
    f = f'--xlsx "{xlsx}"' if xlsx else "--xlsx <file hasil>"
    left = []
    qa, qb, qc = (state.get(k) or {} for k in "abc")
    if qa and not qa.get("paidTime"):
        left.append(f"QR A belum dibayar BCA -> setelah dibayar: {CMD} inquiry {f}\n"
                    f"      lalu: refund {f}   lalu: refund --do partial {f}")
    if qb and not qb.get("paidTime"):
        left.append(f"QR B belum dibayar BCA -> setelah dibayar: {CMD} refund --do full {f}")
    if qc and not qc.get("done"):
        at = c_pay_after(qc)
        left.append(f"QR C (No 26): BCA coba bayar setelah jam {at:%H:%M} (harus gagal), lalu:\n"
                    f"      {CMD} inquiry --qr c {f}")
    left.append("No 28 (notif): isi dari server website (lihat panduan), bukan dari script ini")
    print("\nMasih terbuka:")
    for item in left:
        print("  - " + item)


if __name__ == "__main__":
    main()
