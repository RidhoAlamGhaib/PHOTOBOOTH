"""Does the private key in NeoPhoto.py belong to the public key BCA has?

    py tools\\bca_check_key.py                          (fingerprint + signing self-test)
    py tools\\bca_check_key.py C:\\Bcakey\\public-key.pem  (also compare with that public key)

BCA answers "4017300 Unauthorized. [Signature]" on the access-token call when the
signature does not verify with the PUBLIC key registered for the Client ID. This tool:
  1. derives the public key from BCA_PRIVATE_KEY_PEM and prints its SHA-256 fingerprint
     (a public key and its fingerprint are not secret: BCA can compare it with theirs);
  2. signs "<ClientID>|<timestamp>" the same way as the booth and checks it with that
     public key (proves the signing itself is right);
  3. compares with every public-key file given (MATCH / BEDA).
The private key is never printed.
"""

import datetime
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bca_test import bca_settings   # noqa: E402  (same folder)

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


def fingerprint(public_key):
    der = public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def load_public(path):
    data = Path(path).read_bytes()
    try:
        return serialization.load_pem_public_key(data)
    except ValueError:
        pass
    try:                                              # a certificate instead of a bare key
        from cryptography import x509
        return x509.load_pem_x509_certificate(data).public_key()
    except ValueError:
        return serialization.load_der_public_key(data)


def main():
    s = bca_settings()
    pem = s.get("BCA_PRIVATE_KEY_PEM", "").strip()
    cid = s.get("BCA_CLIENT_ID", "")
    if not pem:
        sys.exit("BCA_PRIVATE_KEY_PEM di NeoPhoto.py masih kosong")
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError) as e:
        sys.exit(f"Private key tidak bisa dibaca ({e}). Pastikan yang di-paste blok lengkap "
                 f"'-----BEGIN ... PRIVATE KEY-----' sampai '-----END ... PRIVATE KEY-----'.")
    if not isinstance(key, rsa.RSAPrivateKey):
        sys.exit("Private key bukan RSA: BCA SNAP butuh RSA 2048")
    pub = key.public_key()
    print(f"Private key di NeoPhoto.py: RSA {key.key_size} bit")
    print(f"Fingerprint public key-nya (SHA-256):\n  {fingerprint(pub)}")

    ts = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).strftime("%Y-%m-%dT%H:%M:%S+07:00")
    data = f"{cid}|{ts}".encode()
    sig = key.sign(data, padding.PKCS1v15(), hashes.SHA256())
    try:
        pub.verify(sig, data, padding.PKCS1v15(), hashes.SHA256())
        print("Tes tanda tangan (SHA256withRSA, 'ClientID|timestamp'): OK, cara signing benar")
    except InvalidSignature:
        print("Tes tanda tangan: GAGAL (tidak seharusnya terjadi)")
    if not cid:
        print("PERINGATAN: BCA_CLIENT_ID kosong")

    for path in sys.argv[1:]:
        try:
            other = load_public(path)
        except Exception as e:
            print(f"\n{path}: tidak bisa dibaca ({e})")
            continue
        same = fingerprint(other) == fingerprint(pub)
        print(f"\n{path}\n  fingerprint {fingerprint(other)}\n  "
              + ("MATCH: private key di NeoPhoto.py pasangan file ini" if same else
                 "BEDA: private key di NeoPhoto.py BUKAN pasangan file ini"))


if __name__ == "__main__":
    main()
