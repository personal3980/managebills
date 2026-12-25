"""Create a private CA and a certificate for the internal MySQL service."""

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

folder = Path("/server")
ca = Path("/trust/ca.pem")
cert = folder / "server.pem"
key = folder / "server-key.pem"
now = datetime.now(timezone.utc)
if all(p.exists() for p in (ca, cert, key)) and x509.load_pem_x509_certificate(
    cert.read_bytes()
).not_valid_after_utc > now + timedelta(days=30):
    raise SystemExit(0)
os.umask(0o077)
pem = serialization.Encoding.PEM
authority = rsa.generate_private_key(public_exponent=65537, key_size=3072)
server = rsa.generate_private_key(public_exponent=65537, key_size=3072)
issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ManageBills internal CA")])


def certificate(name, public_key, is_ca):
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(issuer)
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1825))
        .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), critical=True)
    )
    if not is_ca:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.DNSName("mysql")]), critical=False
        )
    return builder.sign(authority, hashes.SHA256()).public_bytes(pem)


key.write_bytes(
    server.private_bytes(
        pem, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )
)
cert.write_bytes(
    certificate(
        x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mysql")]), server.public_key(), False
    )
)
ca.write_bytes(certificate(issuer, authority.public_key(), True))
ca.chmod(0o444)
for file in (cert, key):
    os.chown(file, 999, 999)
    file.chmod(0o400)
