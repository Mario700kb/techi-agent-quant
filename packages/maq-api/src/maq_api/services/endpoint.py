"""Is a gateway URL acceptable for the Mac-to-Windows link? (server-side check)

The API only talks to the gateway from the server; the bearer token never
reaches the browser. The endpoint itself must stay off the internet:

=====================================  =========================================
``http://127.0.0.1`` / ``localhost``   ok: same machine or an SSH tunnel
``http://<private IP>`` / ``*.ts.net``  ok with a warning: plain HTTP on a private
                                       network (Tailscale encrypts; a LAN does not)
``https://<private IP or hostname>``   ok: TLS (set MAQ_GATEWAY_CA_BUNDLE for a
                                       self-signed certificate)
``http://<other hostname>``            refused: cannot prove it is private
any public IP address                  refused
=====================================  =========================================
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlsplit

PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(net)
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)


@dataclass(frozen=True)
class EndpointCheck:
    ok: bool
    transport: str  # loopback | private_http | tailscale | https | refused
    detail: str
    warning: str | None = None


def check_gateway_url(url: str | None) -> EndpointCheck:
    if not url:
        return EndpointCheck(False, "refused", "MAQ_GATEWAY_URL is not set")
    parts = urlsplit(url)
    scheme, host = parts.scheme.lower(), (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return EndpointCheck(False, "refused", f"not an http(s) URL: {url!r}")
    if parts.username or parts.password:
        return EndpointCheck(
            False, "refused", "credentials in the URL are not allowed; use MAQ_GATEWAY_TOKEN"
        )
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if address.is_loopback:
            return EndpointCheck(True, "loopback", "same machine or SSH tunnel")
        private = any(address in n for n in PRIVATE_NETWORKS if n.version == address.version)
        if not private:
            return EndpointCheck(
                False, "refused", f"{host} is a public address; the gateway must stay private"
            )
        if scheme == "https":
            return EndpointCheck(True, "https", "TLS on a private network")
        tailscale = address.version == 4 and address in PRIVATE_NETWORKS[3]
        if tailscale:
            return EndpointCheck(True, "tailscale", "Tailscale address (WireGuard-encrypted)")
        return EndpointCheck(
            True, "private_http", "plain HTTP on a private network",
            warning="traffic (including the bearer token) is unencrypted on this LAN; prefer Tailscale, an SSH tunnel or HTTPS",
        )  # fmt: skip
    if host == "localhost":
        return EndpointCheck(True, "loopback", "same machine or SSH tunnel")
    if host.endswith(".ts.net"):
        return EndpointCheck(True, "tailscale", "Tailscale MagicDNS name (WireGuard-encrypted)")
    if scheme == "https":
        return EndpointCheck(
            True, "https", f"TLS to {host}",
            warning="make sure this hostname resolves to a private address only",
        )  # fmt: skip
    return EndpointCheck(
        False,
        "refused",
        f"plain HTTP to {host!r} cannot be verified as private; use HTTPS, an IP or a tunnel",
    )


def endpoint_security(
    endpoint: EndpointCheck | None, *, ca_bundle: str | None, reachable: bool | None
) -> dict[str, object] | None:
    """What the link to the gateway actually protects (review P-02, 2026-11-25).

    ``encryption``: ``tls`` (https), ``wireguard`` (Tailscale), ``none`` (plain HTTP on a LAN) or
    ``loopback`` (never leaves the machine, or an SSH tunnel the API cannot see). For TLS the
    client always verifies the certificate (``verify`` is never off: the CA bundle of
    ``MAQ_GATEWAY_CA_BUNDLE`` or the system trust store), so ``certificate_verified`` is ``True``
    only after a completed request; before that it is ``None`` (not yet shown), never assumed.
    """
    if endpoint is None or not endpoint.ok:
        return None
    encryption = {"https": "tls", "tailscale": "wireguard", "private_http": "none",
                  "loopback": "loopback"}.get(endpoint.transport, "unknown")  # fmt: skip
    tls = encryption == "tls"
    return {
        "transport": endpoint.transport,
        "encryption": encryption,
        "certificate_check": ("ca_bundle" if ca_bundle else "system_trust") if tls else None,
        "certificate_verified": (True if reachable is True else None) if tls else None,
    }
