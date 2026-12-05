"""Local certificate authority for `npm.local_cert=true` containers.

Keeps one self-signed root CA on disk and issues per-domain leaf certificates
signed by it. The CA is name-constrained (default: `.local` only), so even if
its key leaks it cannot be used to impersonate public sites on devices that
trust it.
"""
import datetime
import ipaddress
import os

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from config import LOCAL_CA_DIR, LOCAL_CA_NAME, LOCAL_CA_PERMITTED_DOMAINS
from fsutil import atomic_write

CA_VALIDITY_DAYS = 3650
# Apple platforms reject TLS leaf certs valid for more than 825 days, even from
# user-installed roots; stay well under that and renew automatically.
LEAF_VALIDITY_DAYS = 397
RENEW_BEFORE_DAYS = 30

CA_KEY_PATH = os.path.join(LOCAL_CA_DIR, "ca.key")
CA_CERT_PATH = os.path.join(LOCAL_CA_DIR, "ca.crt")
LEAF_DIR = os.path.join(LOCAL_CA_DIR, "certs")


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _key_pem(key):
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def _cert_pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def _create_ca():
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, LOCAL_CA_NAME)])
    now = _now()
    permitted = [x509.DNSName(d.strip().lstrip(".")) for d in LOCAL_CA_PERMITTED_DOMAINS.split(",") if d.strip()]
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=CA_VALIDITY_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True,
                content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
    )
    if permitted:
        builder = builder.add_extension(
            x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True
        )
    cert = builder.sign(key, hashes.SHA256())
    atomic_write(CA_KEY_PATH, _key_pem(key), mode=0o600)
    atomic_write(CA_CERT_PATH, _cert_pem(cert))
    print(f"Local CA: created new root CA '{LOCAL_CA_NAME}' in {LOCAL_CA_DIR} (permitted: {LOCAL_CA_PERMITTED_DOMAINS})")
    return key, cert


def load_or_create_ca():
    """Returns (key, cert) for the local CA, creating it on first use."""
    if os.path.exists(CA_KEY_PATH) and os.path.exists(CA_CERT_PATH):
        with open(CA_KEY_PATH, "rb") as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        with open(CA_CERT_PATH, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
        return key, cert
    return _create_ca()


def ca_cert_pem():
    _, cert = load_or_create_ca()
    return _cert_pem(cert)


def _leaf_paths(domain):
    safe = domain.replace("/", "_")
    return os.path.join(LEAF_DIR, f"{safe}.crt"), os.path.join(LEAF_DIR, f"{safe}.key")


def _leaf_is_usable(cert, ca_cert, domain):
    if cert.issuer != ca_cert.subject:
        return False
    try:
        cert.verify_directly_issued_by(ca_cert)
    except Exception:
        return False
    if cert.not_valid_after_utc - _now() < datetime.timedelta(days=RENEW_BEFORE_DAYS):
        return False
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return False
    return domain in san.get_values_for_type(x509.DNSName)


def _issue_leaf(domain, ca_key, ca_cert):
    key = ec.generate_private_key(ec.SECP256R1())
    now = _now()
    sans = [x509.DNSName(domain)]
    try:
        sans = [x509.IPAddress(ipaddress.ip_address(domain))]
    except ValueError:
        pass
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, domain)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=LEAF_VALIDITY_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_encipherment=False, content_commitment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=False,
                crl_sign=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    cert_path, key_path = _leaf_paths(domain)
    atomic_write(key_path, _key_pem(key), mode=0o600)
    atomic_write(cert_path, _cert_pem(cert))
    print(f"Local CA: issued certificate for {domain} (valid until {cert.not_valid_after_utc:%Y-%m-%d})")
    return _cert_pem(cert), _key_pem(key)


def get_leaf(domain):
    """Returns (cert_pem, key_pem) for domain, issuing or renewing it if needed."""
    ca_key, ca_cert = load_or_create_ca()
    cert_path, key_path = _leaf_paths(domain)
    if os.path.exists(cert_path) and os.path.exists(key_path):
        with open(cert_path, "rb") as f:
            cert_bytes = f.read()
        with open(key_path, "rb") as f:
            key_bytes = f.read()
        try:
            if _leaf_is_usable(x509.load_pem_x509_certificate(cert_bytes), ca_cert, domain):
                return cert_bytes.decode(), key_bytes.decode()
        except ValueError:
            pass
    return _issue_leaf(domain, ca_key, ca_cert)
