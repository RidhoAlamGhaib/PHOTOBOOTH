"""BCA QRIS MPM SIT: runs the scenarios of BCA's "Skenario Verifikasi API QRIS MPM
Reguler" that WE send to BCA (Generate, Inquiry, Refund), checks each answer against
the expected response code, and writes the request / response / result into a copy
of BCA's Excel file. Keys come from NeoPhoto.py (BCA_*), nothing secret is printed:
tokens and signatures are shortened in the log and the Excel.

    py tools\\bca_sit.py semua --xlsx Skenario.xlsx
        Everything below in one go: Generate, then waits (up to --wait minutes) for BCA
        to pay the QR of No 8, then Inquiry, Refund (field errors) and partial refund.
        The Excel is saved after each part, so nothing is lost if it is stopped.
    py tools\\bca_sit.py generate --xlsx Skenario.xlsx
        No 1-8 and 10-18 for Generate QR. No 8 makes a QR (Rp1.000) for BCA to pay
        (No 9): its content is printed and saved as logs\\bca_sit_qr.png.
    py tools\\bca_sit.py inquiry --xlsx logs\\SIT_hasil_....xlsx
        No 1-7 for Inquiry, then the last QR from "generate": paid = No 19, unpaid =
        No 24; No 25 with a made-up reference.
    py tools\\bca_sit.py refund --xlsx ...      (after BCA paid the QR)
        No 33-36, 39-43: refund requests with one field wrong (nothing is refunded).
    py tools\\bca_sit.py refund --do partial --xlsx ...
        No 32: refund half of the paid amount, then No 37: more than what is left.
    py tools\\bca_sit.py refund --do full --xlsx ...
        No 31: refund the full amount (use a QR that was paid and not refunded yet).

Each run adds to the Excel given with --xlsx (the first time: BCA's file, then the
result file it wrote), so the three steps end in one file to send to BCA. The full
exchange is also written to logs\\bca_sit_<time>.log. Not covered here: No 20, 21,
23, 27 (tips), 26 (expired QR, needs a payment 1.5 hours later), 29, 38, 44.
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bca_test import bca_settings  # noqa: E402  (same folder)

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"
STATE = LOGS / "bca_sit_state.json"
WIB = datetime.timezone(datetime.timedelta(hours=7))
STAMP = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

S = bca_settings()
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
    """POST; returns (status, json, request text, response text) - texts masked."""
    body_text = json.dumps(body, separators=(",", ":"))
    shown = {k: (f"{v[:10]}…{v[-6:]}" if k == "X-SIGNATURE" and len(v) > 20 else v) for k, v in headers.items()}
    req_text = f"POST {BASE}{path}\n" + "\n".join(f"{k}: {v}" for k, v in shown.items()) + f"\n\n{body_text}"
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
    MASK[tok] = "access token"
    return tok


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
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(st):
    LOGS.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")


def gen_body(amount="1000.00", currency="IDR", mid=None, tid=None, pref=None):
    return {"partnerReferenceNo": pref or pref_no(),
            "amount": {"value": amount, "currency": currency},
            "merchantId": MID if mid is None else mid,
            "terminalId": TID if tid is None else tid,
            "additionalInfo": {"qrOption": "C"}}


def inq_body(ref, pref):
    return {"originalPartnerReferenceNo": pref, "originalReferenceNo": ref, "serviceCode": "47",
            "merchantId": MID, "additionalInfo": {"terminalId": TID}}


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
    # Generate: another amount than the QR of No 8, so BCA does not see the same QR twice.
    body7 = make_body()
    if "amount" in body7:
        body7["amount"]["value"] = "1500.00"
    call(path, tok, body7, ext=ext)
    st, out, rq, rs = call(path, tok, body7, ext=ext)
    record(7, pre + "X-EXTERNAL-ID dipakai ulang", f"409{sc}00", st, out, rq, rs)


def run_generate(tok):
    print("\nGenerate QR (service code 47)")
    # No 8 first, before any other QR is made: right after another Rp1.000 QR on the same
    # terminal, BCA UAT answered 5004700 General Error. A 5xx is tried again (new reference).
    for attempt in range(3):
        body = gen_body()
        st, out, rq, rs = call(P_GEN, tok, body)
        if not (500 <= int(st or 0) < 600) or attempt == 2:
            break
        print(f"  No 8: BCA menjawab {out.get('responseCode')} {out.get('responseMessage')}, coba lagi 20 detik")
        time.sleep(20)
    if record(8, "format sesuai, X-PARTNER-ID & CHANNEL-ID sesuai", "2004700", st, out, rq, rs,
              also=lambda o: bool(o.get("qrContent"))):
        state = {"referenceNo": out.get("referenceNo"), "partnerReferenceNo": body["partnerReferenceNo"],
                 "amount": body["amount"]["value"], "qrContent": out.get("qrContent"),
                 "at": now_ts()}
        save_state(state)
        print(f"\n  QR No 8 untuk dibayar tim BCA (No 9): referenceNo {state['referenceNo']}, "
              f"partnerReferenceNo {state['partnerReferenceNo']}, Rp1.000")
        print(f"  qrContent: {state['qrContent']}")
        try:
            import qrcode
            qrcode.make(state["qrContent"]).save(LOGS / "bca_sit_qr.png")
            print(f"  Gambar QR: {LOGS / 'bca_sit_qr.png'}")
        except Exception as e:
            print(f"  (gambar QR tidak dibuat: {e})")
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


def run_inquiry(tok, ref=None, pref=None):
    print("\nInquiry (service code 51)")
    state = load_state()
    ref = ref or state.get("referenceNo")
    pref = pref or state.get("partnerReferenceNo")
    if ref and pref:
        common(P_QUERY, "51", tok, lambda: inq_body(ref, pref), "Inquiry")
        st, out, rq, rs = call(P_QUERY, tok, inq_body(ref, pref))
        status = str(out.get("latestTransactionStatus", ""))
        if status == "00":
            record(9, "QR No 8 dibayar tim BCA (inquiry status 00)", "2005100", st, out, rq, rs,
                   also=lambda o: str(o.get("latestTransactionStatus")) == "00")
            record(19, "QR sudah dibayar (tanpa tips)", "2005100", st, out, rq, rs,
                   also=lambda o: str(o.get("latestTransactionStatus")) == "00")
            info = out.get("additionalInfo") or {}
            state.update({"paidTime": out.get("paidTime"),
                          "issuerReferenceNumber": info.get("issuerReferenceNumber"),
                          "issuerName": info.get("issuerName"),
                          "paidAmount": (out.get("amount") or {}).get("value") or state.get("amount")})
            save_state(state)
        else:
            record(24, "QR belum dibayar", "2005100", st, out, rq, rs,
                   also=lambda o: str(o.get("latestTransactionStatus")) == "03")
            print("  (QR belum dibayar: setelah tim BCA bayar, jalankan inquiry lagi untuk No 19)")
    else:
        print("  Belum ada QR dari langkah 'generate' (atau isi --ref dan --pref): No 1-7, 19, 24 dilewati")
        status = ""
    st, out, rq, rs = call(P_QUERY, tok, inq_body(f"{random.getrandbits(128):032x}", pref_no()))
    record(25, "data tidak ditemukan (referensi asal)", "4045101", st, out, rq, rs)
    return status == "00"


def wait_paid(minutes):
    """Ask BCA every 20 s whether the QR of No 8 is paid (not written to the Excel)."""
    state = load_state()
    if not state.get("referenceNo"):
        return False
    print(f"\nMenunggu QR No 8 dibayar tim BCA (maks {minutes} menit). Kirim logs\\bca_sit_qr.png "
          f"ke grup WA dan minta dibayar Rp1.000. Ctrl+C untuk berhenti.")
    end = time.time() + minutes * 60
    tok, tok_at = token(), time.time()
    while time.time() < end:
        if time.time() - tok_at > 600:
            tok, tok_at = token(), time.time()
        _, out, _, _ = call(P_QUERY, tok, inq_body(state["referenceNo"], state["partnerReferenceNo"]))
        if str(out.get("latestTransactionStatus", "")) == "00":
            print("  Sudah dibayar.")
            return True
        left = int((end - time.time()) / 60)
        print(f"  belum dibayar (status {out.get('latestTransactionStatus') or out.get('responseCode')}), "
              f"sisa {left} menit", flush=True)
        time.sleep(20)
    print("  Belum dibayar sampai batas waktu. Setelah dibayar jalankan: inquiry, lalu refund.")
    return False


def refund_body(state, amount=None, **change):
    body = {"merchantId": MID,
            "originalPartnerReferenceNo": state["partnerReferenceNo"],
            "originalReferenceNo": state["referenceNo"],
            "partnerRefundNo": state.get("issuerReferenceNumber") or "",
            "refundAmount": {"value": amount or state.get("paidAmount") or state["amount"], "currency": "IDR"},
            "additionalInfo": {"terminalId": TID, "transactionDate": state.get("paidTime") or "",
                               "issuerName": state.get("issuerName") or ""}}
    for key, value in change.items():
        target = body["additionalInfo"] if key in ("terminalId", "transactionDate") else body
        if value is None:
            target.pop(key, None)
        else:
            target[key] = value
    return body


def run_refund(tok, do):
    print("\nRefund (service code 78)")
    state = load_state()
    if not state.get("paidTime"):
        sys.exit("  Belum ada transaksi terbayar: jalankan 'generate', minta tim BCA bayar QR-nya, "
                 "lalu 'inquiry' (No 19) dulu.")
    if do == "partial":
        total = float(state.get("paidAmount") or state["amount"])
        half = f"{total / 2:.2f}"
        st, out, rq, rs = call(P_REFUND, tok, refund_body(state, half))
        record(32, f"refund sebagian ({half})", "2007800", st, out, rq, rs)
        st, out, rq, rs = call(P_REFUND, tok, refund_body(state, f"{total:.2f}"))
        record(37, "refund > sisa (available amount)", "4047813", st, out, rq, rs)
        return
    if do == "full":
        st, out, rq, rs = call(P_REFUND, tok, refund_body(state))
        record(31, "refund penuh", "2007800", st, out, rq, rs)
        return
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
        st, out, rq, rs = call(P_REFUND, tok, refund_body(state, **change))
        record(no, label, expect, st, out, rq, rs)
    body = refund_body(state)
    body["refundAmount"]["currency"] = "IDRR"
    st, out, rq, rs = call(P_REFUND, tok, body)
    record(36, "currency bukan IDR", "4007801", st, out, rq, rs)
    body = refund_body(state)
    body["refundAmount"]["value"] = "1000"
    st, out, rq, rs = call(P_REFUND, tok, body)
    record(43, "amount tanpa desimal (1000)", "4007801", st, out, rq, rs)


# ---------------------------------------------------------------- output
NOTES = {
    9: "Pembayaran QR No 8 oleh tim BCA; status dibayar dicek dengan Inquiry.",
    20: "Tidak dipakai: merchant tidak memakai fitur tips.",
    21: "Tidak dipakai: merchant tidak memakai fitur tips.",
    23: "Tidak dipakai: merchant tidak memakai fitur tips.",
    26: "Perlu pembayaran 1,5 jam setelah generate; dites terpisah bila diminta.",
    27: "Tidak dipakai: merchant tidak memakai fitur tips.",
    38: "Perlu 4 kali refund pada satu transaksi; dites terpisah bila diminta.",
}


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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("semua", "generate", "inquiry", "refund"))
    ap.add_argument("--wait", type=int, default=60, help="semua: menit menunggu QR dibayar (default 60)")
    ap.add_argument("--xlsx", help="file Excel skenario BCA (atau hasil langkah sebelumnya)")
    ap.add_argument("--do", choices=("negative", "partial", "full"), default="negative",
                    help="refund: negative = field salah (tanpa refund), partial = No 32 + 37, full = No 31")
    ap.add_argument("--ref", help="inquiry: referenceNo QR lain (default: QR terakhir dari generate)")
    ap.add_argument("--pref", help="inquiry: partnerReferenceNo QR lain")
    a = ap.parse_args()
    if not (CID and SECRET and PEM.strip() and MID and TID and PARTNER):
        sys.exit("Isi BCA_CLIENT_ID, BCA_CLIENT_SECRET, BCA_PRIVATE_KEY_PEM, BCA_MERCHANT_ID, "
                 "BCA_TERMINAL_ID dan BCA_PARTNER_ID di NeoPhoto.py dulu")
    MASK.update({CID: "Client ID", SECRET: "Client Secret"})
    LOGS.mkdir(exist_ok=True)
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
            paid = run_inquiry(token())
            save()
            if not paid:
                paid = wait_paid(a.wait)
            if paid:
                run_inquiry(token())
                save()
                run_refund(token(), "negative")
                save()
                run_refund(token(), "partial")
        elif a.step == "generate":
            run_generate(tok)
        elif a.step == "inquiry":
            run_inquiry(tok, a.ref, a.pref)
        else:
            run_refund(tok, a.do)
    finally:
        log = LOGS / f"bca_sit_{a.step}_{STAMP}.log"
        log.write_text(mask("\n".join(LOG_LINES)) + "\n", encoding="utf-8")
        total = sum(len(v) for v in RESULTS.values())
        ok = sum(1 for v in RESULTS.values() for item in v if item[3])
        print(f"\n{ok}/{total} sesuai harapan. Log lengkap: {log}")
        if a.xlsx and RESULTS:
            out = write_xlsx(a.xlsx)
            if out:
                print(f"Hasil di Excel: {out}  (pakai file ini untuk --xlsx langkah berikutnya)")


if __name__ == "__main__":
    main()
