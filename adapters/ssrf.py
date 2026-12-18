"""SSRF protection and DNS-rebinding prevention for external database connections."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from sqlalchemy.engine import make_url

from adapters.base import ConnectionConfig

DEFAULT_PORTS: dict[str, int] = {
    "mysql": 3306,
    "mariadb": 3306,
    "postgres": 5432,
    "postgresql": 5432,
    "mssql": 1433,
    "sqlserver": 1433,
    "oracle": 1521,
}

PROHIBITED_PORTS: frozenset[int] = frozenset(
    {
        21,
        22,
        23,
        25,
        53,
        67,
        68,
        69,
        80,
        110,
        111,
        119,
        123,
        135,
        137,
        138,
        139,
        143,
        161,
        162,
        389,
        443,
        445,
        465,
        514,
        587,
        636,
        993,
        995,
        2049,
        2375,
        2376,
        2379,
        2380,
        3000,
        3128,
        4001,
        5000,
        5985,
        5986,
        6379,
        6443,
        8000,
        8001,
        8080,
        8081,
        8443,
        8500,
        8888,
        9000,
        9090,
        9200,
        9300,
        10250,
        10255,
        11211,
    }
)

_PROHIBITED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.internal",
        "instance-data",
        "kubernetes.default",
        "kubernetes.default.svc",
    }
)

_PROHIBITED_SUFFIXES: tuple[str, ...] = (
    ".localhost",
    ".local",
    ".localdomain",
    ".internal",
    ".home.arpa",
    ".corp",
    ".intranet",
    ".lan",
)

_PROHIBITED_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # RFC 6598 CGNAT / Alibaba metadata 100.100.100.200
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # Link-local + AWS/GCP/Azure metadata
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fec0::/10"),
    ipaddress.ip_network("ff00::/8"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)

_NUMERIC_HOST_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]*|[0-9]+)$", re.IGNORECASE)
_INSTANCE_NAME_RE = re.compile(r"^[A-Za-z0-9_$-]{1,64}$")

DnsResolver = Callable[[str, int], list[str]]


class SSRFBlockedError(ValueError):
    """Raised when a target database host, IP, or port violates SSRF rules."""


@dataclass(frozen=True)
class ResolvedTarget:
    """Validated remote database endpoint with pinned resolved IP."""

    original_host: str
    pinned_ip: str
    port: int
    resolved_ips: tuple[str, ...]
    instance_name: str = ""


def _strip_host_wrappers(raw_host: str) -> str:
    cleaned = (raw_host or "").strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1].strip()
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0].strip()
    return cleaned.rstrip(".").lower()


def _split_host_and_instance(raw_host: str, dialect: str) -> tuple[str, str]:
    cleaned = (raw_host or "").strip()
    if dialect in {"mssql", "sqlserver"} and "\\" in cleaned:
        parts = cleaned.split("\\", 1)
        host_part = parts[0].strip()
        inst_part = parts[1].strip()
        if not inst_part or not _INSTANCE_NAME_RE.fullmatch(inst_part):
            raise SSRFBlockedError("Connection blocked: invalid server instance specification.")
        return host_part, inst_part
    return cleaned, ""


def _try_parse_ip_obfuscated(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse canonical IPv4/IPv6 as well as integer, hex, octal, and short IPv4 forms."""
    if not host:
        return None
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass

    # Handle pure integer or hex host forms like 2130706433 or 0x7f000001
    if _NUMERIC_HOST_RE.fullmatch(host):
        try:
            int_val = int(host, 0)
            if 0 <= int_val <= 0xFFFFFFFF:
                return ipaddress.IPv4Address(int_val)
        except ValueError:
            pass

    # Handle octal/hex dotted IPv4 forms like 0177.0.0.1 or 127.1
    if "." in host and all(re.fullmatch(r"(?:0x[0-9a-f]+|0[0-7]*|[0-9]+)", part, re.I) for part in host.split(".")):
        try:
            packed = socket.inet_aton(host)
            return ipaddress.IPv4Address(packed)
        except OSError:
            pass
    return None


def is_ip_disallowed(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP belongs to loopback, private, link-local, metadata, or non-global space."""
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None and is_ip_disallowed(ip_obj.ipv4_mapped):
            return True
        if ip_obj.sixtofour is not None and is_ip_disallowed(ip_obj.sixtofour):
            return True
        if ip_obj.teredo is not None:
            client_ip, server_ip = ip_obj.teredo
            if is_ip_disallowed(client_ip) or is_ip_disallowed(server_ip):
                return True

    if (
        ip_obj.is_loopback
        or ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    ):
        return True

    for net in _PROHIBITED_NETWORKS:
        if ip_obj.version == net.version and ip_obj in net:
            return True
    return False


def _default_dns_resolve(host: str, port: int) -> list[str]:
    ips: list[str] = []
    seen: set[str] = set()
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        infos = socket.getaddrinfo(host, None)

    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        raw_ip = str(sockaddr[0]).split("%", 1)[0].strip()
        try:
            normalized = str(ipaddress.ip_address(raw_ip))
        except ValueError:
            continue
        if normalized not in seen:
            seen.add(normalized)
            ips.append(normalized)
    return ips


def _resolve_platform_db_endpoints(platform_db_url: str | None) -> list[tuple[str, set[str], int, str]]:
    """Return normalized `(host, ips, port, db_name)` tuples for the configured platform DB."""
    url_raw = (platform_db_url or "").strip()
    if not url_raw:
        try:
            from platform_db.config import get_settings

            url_raw = (get_settings().database_url or "").strip()
        except Exception:
            url_raw = ""
    if not url_raw:
        return []

    try:
        parsed = make_url(url_raw)
    except Exception:
        return []

    host = _strip_host_wrappers(parsed.host or "")
    if not host:
        return []
    port = int(parsed.port or 5432)
    db_name = (parsed.database or "").strip().lower()
    ips: set[str] = set()
    parsed_ip = _try_parse_ip_obfuscated(host)
    if parsed_ip is not None:
        ips.add(str(parsed_ip))
    else:
        try:
            ips.update(_default_dns_resolve(host, port))
        except OSError:
            pass
    if host in {"localhost", "127.0.0.1", "::1"}:
        ips.update({"127.0.0.1", "::1"})
    return [(host, ips, port, db_name)]


def _matches_platform_db(
    *,
    clean_host: str,
    resolved_ips: Iterable[str],
    port: int,
    platform_db_url: str | None,
) -> bool:
    targets = _resolve_platform_db_endpoints(platform_db_url)
    if not targets:
        return False
    cand_ips = set(resolved_ips)
    if clean_host in {"localhost", "127.0.0.1", "::1"}:
        cand_ips.update({"127.0.0.1", "::1"})

    for p_host, p_ips, p_port, _ in targets:
        if port != p_port:
            continue
        if clean_host == p_host or (p_ips and cand_ips and bool(p_ips & cand_ips)):
            return True
    return False


def _allow_private_targets_enabled() -> bool:
    """Allow private/loopback DB targets ONLY in local dev when explicitly opted in."""
    try:
        from platform_db.config import get_settings

        settings = get_settings()
        if settings.app_env != "local":
            return False
        return bool(getattr(settings, "allow_private_db_targets", False))
    except Exception:
        app_env = os.getenv("APP_ENV", "local").strip().lower() or "local"
        if app_env != "local":
            return False
        return os.getenv("ALLOW_PRIVATE_DB_TARGETS", "").strip().lower() in {"1", "true", "yes", "on"}


def validate_database_target(
    cfg: ConnectionConfig,
    *,
    platform_db_url: str | None = None,
    allow_private_targets: bool | None = None,
    resolver: DnsResolver | None = None,
) -> ResolvedTarget | None:
    """Validate a user-supplied database target against SSRF, metadata, and platform DB rules.

    Returns ``None`` for SQLite (local file engine) and ``ResolvedTarget`` with a DNS-rebinding-
    pinned IP address for network dialects. Raises ``SSRFBlockedError`` when blocked.
    """
    dialect = (cfg.db_type or "").strip().lower()
    if not dialect or dialect == "sqlite":
        if "\x00" in str(cfg.database or ""):
            raise SSRFBlockedError("Connection blocked: invalid SQLite database path.")
        return None

    raw_host, instance_name = _split_host_and_instance(cfg.host or "", dialect)
    if not raw_host:
        raise SSRFBlockedError("Connection blocked: database host is required.")

    if any(ch in raw_host for ch in ("@", "/", "?", "#", "\\", " ", "\t", "\r", "\n")):
        raise SSRFBlockedError("Connection blocked: invalid characters in database host.")

    clean_host = _strip_host_wrappers(raw_host)
    if not clean_host:
        raise SSRFBlockedError("Connection blocked: database host is required.")

    port = int(cfg.port or DEFAULT_PORTS.get(dialect, 0) or 0)
    if port < 1 or port > 65535 or port in PROHIBITED_PORTS:
        raise SSRFBlockedError("Connection blocked: target port is not permitted for database access.")

    priv_allowed = _allow_private_targets_enabled() if allow_private_targets is None else bool(allow_private_targets)
    resolve_fn = resolver or _default_dns_resolve

    # Check literal / obfuscated IP targets before DNS
    literal_ip = _try_parse_ip_obfuscated(clean_host)
    if literal_ip is not None:
        canonical_ip = str(literal_ip)
        if _matches_platform_db(
            clean_host=canonical_ip,
            resolved_ips=[canonical_ip],
            port=port,
            platform_db_url=platform_db_url,
        ):
            raise SSRFBlockedError(
                "Connection blocked: connecting to the platform's own database is not allowed."
            )
        if not priv_allowed and is_ip_disallowed(literal_ip):
            raise SSRFBlockedError(
                "Connection blocked: connections to loopback, private, link-local, or metadata addresses are not allowed."
            )
        return ResolvedTarget(
            original_host=raw_host,
            pinned_ip=canonical_ip,
            port=port,
            resolved_ips=(canonical_ip,),
            instance_name=instance_name,
        )

    # Check reserved / internal hostname strings unconditionally (unless explicit private test opt-in)
    if clean_host in _PROHIBITED_HOSTNAMES or clean_host.endswith(_PROHIBITED_SUFFIXES):
        if _matches_platform_db(
            clean_host=clean_host,
            resolved_ips=(),
            port=port,
            platform_db_url=platform_db_url,
        ):
            raise SSRFBlockedError(
                "Connection blocked: connecting to the platform's own database is not allowed."
            )
        if not priv_allowed:
            raise SSRFBlockedError(
                "Connection blocked: connections to localhost or internal hostnames are not allowed."
            )

    # Perform DNS resolution + immediate re-resolution to detect DNS rebinding
    try:
        first_ips = resolve_fn(clean_host, port)
        second_ips = resolve_fn(clean_host, port)
    except SSRFBlockedError:
        raise
    except OSError as exc:
        raise SSRFBlockedError("Connection blocked: could not resolve database hostname.") from exc

    if not first_ips or not second_ips:
        raise SSRFBlockedError("Connection blocked: database hostname returned no IP addresses.")

    all_ips: list[str] = []
    for ip_str in list(first_ips) + list(second_ips):
        if ip_str not in all_ips:
            all_ips.append(ip_str)

    if _matches_platform_db(
        clean_host=clean_host,
        resolved_ips=all_ips,
        port=port,
        platform_db_url=platform_db_url,
    ):
        raise SSRFBlockedError(
            "Connection blocked: connecting to the platform's own database is not allowed."
        )

    for ip_str in all_ips:
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise SSRFBlockedError("Connection blocked: resolved address is invalid.") from exc
        if not priv_allowed and is_ip_disallowed(ip_obj):
            raise SSRFBlockedError(
                "Connection blocked: hostname resolved to a private, loopback, link-local, or internal address."
            )

    # Detect DNS rebinding between consecutive resolutions: require stable overlap
    stable_ips = [ip for ip in first_ips if ip in set(second_ips)]
    if not stable_ips:
        raise SSRFBlockedError(
            "Connection blocked: unstable DNS resolution detected (possible DNS rebinding)."
        )

    pinned_ip = stable_ips[0]
    return ResolvedTarget(
        original_host=raw_host,
        pinned_ip=pinned_ip,
        port=port,
        resolved_ips=tuple(all_ips),
        instance_name=instance_name,
    )
