"""A fake shop directory for testing the whole pipeline without touching a real site.

    python -m leadscout.devtools.mock_site [port]

/search?q=<query>   six listings per query; one shop appears under every query (dedupe test)
/search?...&block=1 shows a 'verify you are human' page (block-handling test)
All names, numbers and addresses are invented.
"""
from __future__ import annotations

import html
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from ..exporter import slug

SHARED = ("Shared Provision Store", "+91 90000 00001", "https://shared-provision.example.com")


def render(query: str, blocked: bool) -> str:
    if blocked or "captcha" in query.lower():
        return "<html><head><title>Check</title></head><body><p>Please verify you are human to continue.</p></body></html>"
    seed = sum(map(ord, query))
    cards = [f'<div class="listing"><h3 class="name">{SHARED[0]}</h3><span class="cat">Retail</span>'
             f'<p class="addr">1, Main Road, Mockpur</p><span class="phone">{SHARED[1]}</span>'
             f'<a class="site" href="{SHARED[2]}">website</a></div>']
    for i in range(1, 5):
        name = f"{html.escape(query.title())} Shop {i}"
        phone = f"90000{(seed * 7 + i * 13) % 100000:05d}"
        site = f'<a class="site" href="https://{slug(query)}-{i}.example.com">website</a>' if i % 2 == 0 else ""
        cards.append(f'<div class="listing"><h3 class="name">{name}</h3><span class="cat">Retail</span>'
                     f'<p class="addr">{i + 10}, Market Road, Mockpur</p><span class="phone">{phone}</span>{site}</div>')
    cards.append('<div class="listing"><h3 class="name">Listing With No Contact</h3><span class="cat">Retail</span></div>')
    return f"<html><head><title>{html.escape(query)}</title></head><body>{''.join(cards)}</body></html>"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        qs = parse_qs(urlparse(self.path).query)
        body = render(qs.get("q", [""])[0], qs.get("block", [""])[0] == "1").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def serve(port: int = 8765) -> HTTPServer:
    return HTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"mock site on http://127.0.0.1:{port}/search?q=pharmacy")
    serve(port).serve_forever()
