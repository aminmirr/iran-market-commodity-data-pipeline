#!/usr/bin/env python3
"""Diagnose the TSETMC connection before running the collector.

Run this with the VPN off (Iranian IP). It checks, in order:
  1. DNS resolution
  2. TCP connect to port 443
  3. TLS handshake with certificate verification
  4. A real API call

Each step prints PASS/FAIL and, on failure, what to do about it.

Usage:
    .venv/bin/python scripts/check_tsetmc.py
    .venv/bin/python scripts/check_tsetmc.py --ins 35425587644337450
"""
from __future__ import annotations

import argparse
import json
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request

HOST = "cdn.tsetmc.com"
API = "https://cdn.tsetmc.com/api"
HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://main.tsetmc.com/",
    "Origin": "https://main.tsetmc.com",
}
DEFAULT_INS = "35425587644337450"  # فملی


def step(n: int, title: str) -> None:
    print(f"\n[{n}/4] {title}")


def ok(msg: str) -> None:
    print(f"  PASS  {msg}")


def fail(msg: str, hint: str = "") -> None:
    print(f"  FAIL  {msg}")
    if hint:
        for line in hint.strip().splitlines():
            print(f"        {line}")


def check_dns() -> bool:
    step(1, f"DNS: resolving {HOST}")
    t0 = time.time()
    try:
        infos = socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)
        ips = sorted({i[4][0] for i in infos})
        ok(f"{', '.join(ips)}  ({time.time() - t0:.2f}s)")
        return True
    except socket.gaierror as exc:
        fail(
            f"{exc}",
            """
The system resolver cannot resolve the host.
Try:  dig +short cdn.tsetmc.com @8.8.8.8
If that answers but the default resolver does not, your DNS is the problem,
not TSETMC. Reconnect the VPN, or set DNS to 8.8.8.8 / 1.1.1.1.
""",
        )
        return False


def check_tcp() -> bool:
    step(2, f"TCP: connecting to {HOST}:443")
    t0 = time.time()
    try:
        with socket.create_connection((HOST, 443), timeout=30):
            ok(f"connected ({time.time() - t0:.2f}s)")
            return True
    except OSError as exc:
        fail(
            f"{exc} after {time.time() - t0:.1f}s",
            """
The TCP path to TSETMC is blocked or throttled.
TSETMC only answers Iranian IPs. Turn the VPN off and use an Iranian connection.
If it already is off, the route is down: try another network (mobile hotspot).
""",
        )
        return False


def check_tls() -> bool:
    step(3, f"TLS: handshake with certificate verification")
    t0 = time.time()
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((HOST, 443), timeout=60) as sock:
            with ctx.wrap_socket(sock, server_hostname=HOST) as ss:
                cert = ss.getpeercert()
                issuer = dict(x[0] for x in cert.get("issuer", ()))
                subj = dict(x[0] for x in cert.get("subject", ()))
                ok(f"verified ({time.time() - t0:.2f}s)")
                print(f"        subject: {subj.get('commonName', '?')}")
                print(f"        issuer : {issuer.get('commonName', '?')}")
                return True
    except ssl.SSLCertVerificationError as exc:
        fail(
            f"{exc}",
            """
The certificate chain is not trusted by this Python.
This usually means a VPN or proxy is intercepting TLS with its own CA:
curl trusts it (it reads the macOS keychain), Python does not (it reads certifi).

Fix: build a bundle that includes the system keychain and point Python at it.

  security find-certificate -a -p /Library/Keychains/System.keychain > /tmp/ca.pem
  security find-certificate -a -p ~/Library/Keychains/login.keychain-db >> /tmp/ca.pem
  cat "$(.venv/bin/python -c 'import certifi;print(certifi.where())')" >> /tmp/ca.pem
  export SSL_CERT_FILE=/tmp/ca.pem

Then run this check again. If it passes, run the collector in the same shell.
""",
        )
        return False
    except (ssl.SSLError, OSError) as exc:
        fail(
            f"{type(exc).__name__}: {exc} after {time.time() - t0:.1f}s",
            """
The handshake started but never finished. The path is being cut mid-TLS,
which is what a blocked or heavily throttled route looks like.
Turn the VPN off / use an Iranian connection and try again.
""",
        )
        return False


def check_api(ins: str) -> bool:
    step(4, f"API: GET /Instrument/GetInstrumentInfo/{ins}")
    url = f"{API}/Instrument/GetInstrumentInfo/{ins}"
    req = urllib.request.Request(url, headers=HEADERS)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.load(resp)
        info = (body or {}).get("instrumentInfo") or {}
        name = info.get("lVal30", "?")
        ok(f"HTTP {resp.status} in {time.time() - t0:.2f}s -> {name}")
        return True
    except urllib.error.HTTPError as exc:
        hint = ""
        if exc.code == 403:
            hint = "HTTP 403: TSETMC refused the request. Iranian IP required, VPN off."
        fail(f"HTTP {exc.code}", hint)
        return False
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}", "The TLS layer passed but the request did not complete.")
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diagnose the TSETMC connection.")
    parser.add_argument("--ins", default=DEFAULT_INS, help="instrument code to query (default: فملی)")
    args = parser.parse_args(argv)

    print("TSETMC connectivity check")
    print("=" * 50)

    if not check_dns():
        return 1
    if not check_tcp():
        return 2
    if not check_tls():
        return 3
    if not check_api(args.ins):
        return 4

    print("\n" + "=" * 50)
    print("All four checks passed. You can run the collector now:")
    print("  .venv/bin/python -m collectors.tsetmc")
    return 0


if __name__ == "__main__":
    sys.exit(main())
