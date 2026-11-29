"""Provider error formatting helpers for debug-facing LLM clients."""

from __future__ import annotations

import socket
import urllib.error
from urllib.parse import urlparse


def _host_from_url(url: str) -> str:
    parsed = urlparse(url)
    return parsed.netloc or url


def _reason_from_exception(exc: BaseException) -> BaseException | str:
    if isinstance(exc, urllib.error.URLError):
        return exc.reason
    return exc


def format_provider_network_error(
    *,
    provider: str,
    endpoint_url: str,
    exc: BaseException,
) -> str:
    """Return actionable network errors without leaking provider internals."""

    reason = _reason_from_exception(exc)
    reason_text = str(reason or exc)
    reason_lower = reason_text.lower()
    host = _host_from_url(endpoint_url)

    if isinstance(reason, socket.gaierror) or "getaddrinfo" in reason_lower or "name or service not known" in reason_lower:
        return (
            f"{provider} provider network unavailable: DNS lookup failed for {host}. "
            f"Check that the tunnel/server is running and the API base URL is current. "
            f"endpoint={endpoint_url}"
        )
    if isinstance(exc, (TimeoutError, socket.timeout)) or isinstance(reason, socket.timeout) or "timed out" in reason_lower:
        return (
            f"{provider} provider network unavailable: request timed out. "
            f"Check server load or reduce context size. endpoint={endpoint_url}"
        )
    if isinstance(reason, ConnectionRefusedError) or "connection refused" in reason_lower:
        return (
            f"{provider} provider network unavailable: connection refused by {host}. "
            f"Check that the server is running. endpoint={endpoint_url}"
        )
    return f"{provider} provider request failed at {endpoint_url}: {reason_text}"
