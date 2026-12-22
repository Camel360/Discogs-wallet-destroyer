"""Single-user access policy. The optional LAN listener requires TLS and Basic auth."""
import base64
from collections import deque
from ipaddress import IPv4Address, IPv4Network
import os
import secrets
import time

from fastapi.responses import Response
from starlette.middleware.trustedhost import TrustedHostMiddleware


def listener():
    address = os.getenv("DISCOGS_LAN_IP")
    if not address:
        return "127.0.0.1", {}, None
    ip = IPv4Address(address)
    password = os.getenv("DISCOGS_LAN_PASSWORD", "")
    networks = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    if not any(ip in IPv4Network(net) for net in networks) or len(password) < 24:
        raise ValueError("Specify a private LAN IPv4 address and a long random LAN password.")
    tls = {"ssl_certfile": os.environ["DISCOGS_TLS_CERT"],
           "ssl_keyfile": os.environ["DISCOGS_TLS_KEY"]}
    auth = b"Basic " + base64.b64encode(f"discogs:{password}".encode())
    return str(ip), tls, auth


def protect(app, host, auth):
    requests = deque()
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[host] if auth else [host, "localhost"])

    @app.middleware("http")
    async def guard(request, call_next):
        if request.headers.get("sec-fetch-site") == "cross-site":
            return Response(status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers['host']}":
            return Response(status_code=403)
        if auth:
            if request.url.scheme != "https":
                return Response(status_code=403)
            if not secrets.compare_digest(request.headers.get("authorization", "").encode(), auth):
                return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Discogs"'})
        if request.method == "POST":
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or len(size) > 8 or int(size) > 8 * 1024 * 1024:
                return Response(status_code=413)
        if request.method == "POST" or request.url.path == "/api/wantlist":
            now = time.monotonic()
            while requests and now - requests[0] >= 60:
                requests.popleft()
            if len(requests) >= 20:
                return Response(status_code=429)
            requests.append(now)
        response = await call_next(request)
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})
        return response
