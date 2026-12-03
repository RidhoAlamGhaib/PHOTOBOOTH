"""Make an RSA key pair for BCA SNAP (same result as the openssl commands BCA gives):

    py tools\\make_bca_key.py C:\\Bcakey

Writes into that folder:
  private-key.pem  (PKCS#8, "BEGIN PRIVATE KEY")  -> paste into BCA_PRIVATE_KEY_PEM in NeoPhoto.py
  public-key.pem   ("BEGIN PUBLIC KEY")           -> give to BCA (portal / email)
Keep the folder outside the project; never send private-key.pem to anyone.
"""

import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    out.mkdir(parents=True, exist_ok=True)
    priv, pub = out / "private-key.pem", out / "public-key.pem"
    if priv.exists():
        sys.exit(f"{priv} sudah ada: hapus dulu kalau memang mau bikin kunci baru")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    pub.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                  serialization.PublicFormat.SubjectPublicKeyInfo))
    print(f"OK\n  {priv}  -> isi BCA_PRIVATE_KEY_PEM (jangan dikirim ke siapa pun)\n"
          f"  {pub}  -> kirim / daftarkan ke BCA")


if __name__ == "__main__":
    main()
