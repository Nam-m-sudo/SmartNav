"""
Makes a self-signed HTTPS certificate so the phone browser will allow the
camera. It is remade automatically whenever the laptop's WiFi IP changes.

The phone will show a "connection not private" warning the first time -
that is expected for a home-made certificate; you tap "Advanced -> Proceed".
"""

import datetime
import ipaddress
import json
import socket

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

import config


def local_ips():
    """All IPv4 addresses of this laptop that a phone on the same WiFi could use."""
    ips = set()
    try:
        # Trick: "connecting" a UDP socket sends nothing, but tells us which
        # network card would be used to reach the internet = the WiFi IP.
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    ips.discard("127.0.0.1")
    return sorted(ips)


# Addresses of VIRTUAL network cards (VirtualBox, Android emulator, VMware,
# Hyper-V/WSL). A phone can never reach these - never print them as THE address.
VIRTUAL_PREFIXES = ("192.168.56.", "192.168.99.", "172.17.", "169.254.")


def internet_ip():
    """The IP of the network card Windows really uses (WiFi / hotspot)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))          # sends nothing; just picks the card
        ip = s.getsockname()[0]
        s.close()
        return ip if ip != "127.0.0.1" else None
    except OSError:
        return None


def primary_ip():
    """Address to open on the phone. (Fix: the old version preferred ANY
    192.168.x address and printed VirtualBox's 192.168.56.1 on the hotspot.)"""
    ip = internet_ip()
    if ip and not ip.startswith(VIRTUAL_PREFIXES):
        return ip
    real = [i for i in local_ips() if not i.startswith(VIRTUAL_PREFIXES)]
    # iPhone hotspot = 172.20.10.x, Android hotspot / home WiFi = 192.168.x / 10.x
    for prefix in ("172.20.10.", "192.168.", "10.", "172."):
        for i in real:
            if i.startswith(prefix):
                return i
    return real[0] if real else (ip or "127.0.0.1")


def other_ips():
    """Every other address, printed too (in case the first one doesn't open)."""
    main = primary_ip()
    return [i for i in local_ips() if i != main and not i.startswith(VIRTUAL_PREFIXES)]


def ensure_certificate():
    """Returns (cert_path, key_path), creating/refreshing them if needed."""
    config.CERT_DIR.mkdir(exist_ok=True)
    cert_path = config.CERT_DIR / "cert.pem"
    key_path = config.CERT_DIR / "key.pem"
    meta_path = config.CERT_DIR / "ips.json"

    ips = local_ips()
    if cert_path.exists() and key_path.exists() and meta_path.exists():
        try:
            if json.loads(meta_path.read_text()) == ips:
                return cert_path, key_path
        except ValueError:
            pass

    print("[https] creating certificate for", ips or ["localhost"])
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SmartNav local server")])
    alt_names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    alt_names += [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips]
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    meta_path.write_text(json.dumps(ips))
    return cert_path, key_path
