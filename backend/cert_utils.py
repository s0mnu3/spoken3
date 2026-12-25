"""Self-signed HTTPS certificate helper for Android LAN microphone access."""

from __future__ import annotations

import datetime
import ipaddress
import socket
from pathlib import Path
from typing import List, Tuple

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


def get_lan_ips() -> List[str]:
    """Discover local IPv4 addresses for LAN phone access."""
    ips = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ips.add(s.getsockname()[0])
    except OSError:
        pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass

    return sorted(ips)


def ensure_self_signed_cert(cert_dir: Path) -> Tuple[Path, Path]:
    """Generate (or reuse) a self-signed TLS cert with localhost + LAN IP SANs."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "spoken-cert.pem"
    key_path = cert_dir / "spoken-key.pem"

    lan_ips = get_lan_ips()
    san_ips = ["127.0.0.1"] + lan_ips

    # Always regenerate if missing (fast: <100ms) so newly changed LAN IPs stay valid
    if cert_path.exists() and key_path.exists():
        try:
            existing = x509.load_pem_x509_certificate(cert_path.read_bytes())
            san = existing.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            existing_ips = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
            if set(san_ips).issubset(existing_ips):
                return cert_path, key_path
        except Exception:
            pass

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "Spoken Local Dev"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Spoken"),
        ]
    )

    alt_names = [x509.DNSName("localhost")]
    for ip_str in san_ips:
        try:
            alt_names.append(x509.IPAddress(ipaddress.ip_address(ip_str)))
        except ValueError:
            pass

    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .sign(key, hashes.SHA256())
    )

    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path
