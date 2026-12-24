"""Validation for customer-configured post-call webhook and MCP endpoints."""

import re
import ipaddress
import os
import socket
from urllib.parse import urlsplit


_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,127}")
_MCP_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")


def validate_endpoint_url(value: object, field_name: str, *, resolve: bool = False) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value != value.strip() or len(value) > 2048:
        raise ValueError(f"{field_name} must be a valid HTTPS URL")
    parsed = urlsplit(value)
    local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if (parsed.scheme != "https" and not local_http) or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError(f"{field_name} must use HTTPS (HTTP is allowed only for localhost)")
    if resolve:
        validate_endpoint_destination(value, field_name)
    return value


def validate_endpoint_destination(value: str, field_name: str) -> None:
    """Reject public URL names that resolve to a non-public destination.

    Call this immediately before every outbound request, including when a saved
    configuration is loaded. Checking all answers blocks mixed public/private
    DNS responses and common rebinding attempts. Redirects must remain disabled
    by callers because every redirect would need to be revalidated separately.
    """
    parsed = urlsplit(value)
    host = parsed.hostname
    if not host:
        raise ValueError(f"{field_name} must have a valid hostname")
    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]
    except ValueError:
        try:
            answers = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80),
                                         type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError(f"{field_name} hostname could not be resolved") from exc
        addresses = []
        for answer in answers:
            try:
                addresses.append(ipaddress.ip_address(answer[4][0]))
            except ValueError:
                continue
    local_addresses = bool(addresses) and all(address.is_loopback for address in addresses)
    if local_addresses and os.getenv("VOICE_ALLOW_LOCAL_POSTCALL_ENDPOINTS", "").strip().lower() == "true":
        return
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError(f"{field_name} must resolve only to public IP addresses")


def validate_env_name(value: object, field_name: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _ENV_NAME.fullmatch(value):
        raise ValueError(f"{field_name} must name an uppercase environment variable")
    return value


def normalize_mcp_servers(value: object) -> list[dict[str, str | None]]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 10:
        raise ValueError("Configure up to 10 MCP servers")
    normalized: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for server in value:
        if not isinstance(server, dict):
            raise ValueError("Each MCP server needs a name, URL and transport")
        name = server.get("name")
        if not isinstance(name, str) or not _MCP_NAME.fullmatch(name) or name in seen:
            raise ValueError("MCP server names must be unique and use letters, numbers, _ or -")
        url = validate_endpoint_url(server.get("url"), f"MCP server {name} URL")
        if url is None:
            raise ValueError(f"MCP server {name} requires a URL")
        transport = server.get("transport", "http")
        if transport not in {"http", "sse"}:
            raise ValueError("MCP transport must be http or sse")
        token_env = validate_env_name(server.get("token_env"), f"MCP server {name} token environment variable")
        seen.add(name)
        normalized.append({"name": name, "url": url, "transport": transport, "token_env": token_env})
    return normalized
