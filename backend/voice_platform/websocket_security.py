"""Origin and client address checks for workspace direct WebSocket sessions."""

from __future__ import annotations

import ipaddress
import os
import re
from urllib.parse import urlsplit

from fastapi import Request, WebSocket


MAX_SECURITY_RULES = 100
MAX_RULE_LENGTH = 253
_DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _domain(value: str) -> str:
    value = value.strip().lower().rstrip(".")
    wildcard = value.startswith("*.")
    host = value[2:] if wildcard else value
    if not host or len(host) > MAX_RULE_LENGTH or any(char in host for char in "/:@?#"):
        raise ValueError(f"Invalid allowed domain: {value}")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError(f"Invalid allowed domain: {value}") from exc
    try:
        host = ipaddress.ip_address(host).compressed
        if wildcard:
            raise ValueError("IP addresses cannot use a wildcard domain rule")
        return host
    except ValueError as exc:
        if str(exc) == "IP addresses cannot use a wildcard domain rule":
            raise
    if host != "localhost" and ("." not in host or any(not _DOMAIN_LABEL.fullmatch(label) for label in host.split("."))):
        raise ValueError(f"Invalid allowed domain: {value}")
    return f"*.{host}" if wildcard else host


def normalize_websocket_security(allowed_domains: object, allowed_ips: object) -> dict[str, list[str]]:
    if not isinstance(allowed_domains, list) or not isinstance(allowed_ips, list):
        raise ValueError("Allowed domains and IP addresses must be lists")
    if len(allowed_domains) > MAX_SECURITY_RULES or len(allowed_ips) > MAX_SECURITY_RULES:
        raise ValueError(f"Use no more than {MAX_SECURITY_RULES} rules in each allowlist")
    domains: list[str] = []
    for value in allowed_domains:
        if not isinstance(value, str) or not value.strip():
            continue
        normalized = _domain(value)
        if normalized not in domains:
            domains.append(normalized)
    networks: list[str] = []
    for value in allowed_ips:
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            normalized = str(ipaddress.ip_network(value.strip(), strict=False))
        except ValueError as exc:
            raise ValueError(f"Invalid IP address or CIDR range: {value.strip()}") from exc
        if normalized not in networks:
            networks.append(normalized)
    return {"allowed_domains": domains, "allowed_ips": networks}


def _origin_host(origin: str | None) -> str | None:
    if not origin or origin == "null":
        return None
    try:
        parsed = urlsplit(origin)
        if parsed.scheme not in {"http", "https", "ws", "wss"} or not parsed.hostname:
            return None
        if parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            return None
        host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        return ipaddress.ip_address(host).compressed if _is_ip(host) else host
    except (UnicodeError, ValueError):
        return None


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _domain_allowed(host: str, rules: list[str]) -> bool:
    for rule in rules:
        if rule.startswith("*."):
            suffix = rule[1:]
            if host.endswith(suffix) and host != rule[2:]:
                return True
        elif host == rule:
            return True
    return False


def _trusted_proxy_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    raw = os.getenv("VOICE_TRUSTED_PROXY_CIDRS", "")
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for value in raw.split(","):
        value = value.strip()
        if value:
            networks.append(ipaddress.ip_network(value, strict=False))
    return networks


def _is_trusted(address: ipaddress.IPv4Address | ipaddress.IPv6Address,
                trusted: list[ipaddress.IPv4Network | ipaddress.IPv6Network]) -> bool:
    return any(address.version == network.version and address in network for network in trusted)


def _client_ip(request: Request | WebSocket) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    peer = request.client.host if request.client else None
    if not peer:
        return None
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return None
    try:
        trusted = _trusted_proxy_networks()
    except ValueError:
        return None
    if not trusted or not _is_trusted(address, trusted):
        return address

    # Walk from the trusted network edge inward. Untrusted entries farther left
    # in X-Forwarded-For are ignored, since clients can supply those themselves.
    forwarded = request.headers.get("x-forwarded-for", "")
    chain: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for item in forwarded.split(","):
        try:
            chain.append(ipaddress.ip_address(item.strip()))
        except ValueError:
            return None
    chain.append(address)
    for candidate in reversed(chain):
        if _is_trusted(candidate, trusted):
            continue
        return candidate
    return None


def websocket_security_rejection(profile: dict, request: Request | WebSocket) -> str | None:
    security = profile.get("security") or {}
    domains = security.get("allowed_domains") or []
    allowed_ips = security.get("allowed_ips") or []
    if domains:
        host = _origin_host(request.headers.get("origin"))
        if host is None or not _domain_allowed(host, domains):
            return "origin_not_allowed"
    if allowed_ips:
        address = _client_ip(request)
        if address is None:
            return "client_ip_unavailable"
        for rule in allowed_ips:
            network = ipaddress.ip_network(rule, strict=False)
            if address.version == network.version and address in network:
                break
        else:
            return "ip_not_allowed"
    return None
