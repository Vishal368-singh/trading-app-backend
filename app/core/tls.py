"""TLS helpers for outbound HTTP clients.

On Windows, httpx's default CA bundle does not include certificates installed
in the Windows trust store. Use Python's system default context so enterprise
and locally managed root certificates remain trusted without disabling TLS
verification.
"""
import ssl
import sys


def system_ssl_context(extra_ca_bundle: str | None = None) -> ssl.SSLContext:
    """Return a verifying TLS context backed by the operating system roots."""
    context = ssl.create_default_context()
    if sys.platform == "win32" and hasattr(ssl, "enum_certificates"):
        roots = [
            ssl.DER_cert_to_PEM_cert(cert)
            for cert, encoding, _trust in ssl.enum_certificates("ROOT")
            if encoding == "x509_asn"
        ]
        if roots:
            context.load_verify_locations(cadata="".join(roots))
    if extra_ca_bundle:
        context.load_verify_locations(cafile=extra_ca_bundle)
    return context
