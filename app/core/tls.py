"""TLS helpers for outbound HTTP clients.

On Windows, httpx's default CA bundle does not include certificates installed
in the Windows trust store. Use Python's system default context so enterprise
and locally managed root certificates remain trusted without disabling TLS
verification.
"""
import ssl


def system_ssl_context() -> ssl.SSLContext:
    """Return a verifying TLS context backed by the operating system roots."""
    return ssl.create_default_context()
