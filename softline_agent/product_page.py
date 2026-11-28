"""Read bounded product descriptions from catalog-owned Softline URLs."""
from collections import OrderedDict
from html.parser import HTMLParser
from time import monotonic
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

LIMIT = 750_000
TIMEOUT = 3


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Description(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "template", "header", "nav", "footer"}:
            self.skip.append(tag)
        if not self.skip and tag in {"p", "br", "li", "div", "tr", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.parts.append(data.strip())


class ProductPages:
    def __init__(self):
        self.opener = build_opener(NoRedirect())
        self.cache = OrderedDict()

    def read(self, product):
        url = product.get("url") or ""
        try:
            u = urlsplit(url)
            allowed = (u.scheme == "https" and u.netloc == "store.softline.ru" and u.path.startswith("/")
                       and u.path.count("/") >= 2 and not u.fragment and not u.query)
        except ValueError:
            allowed = False
        if not allowed:
            return {"status": "unapproved_url"}
        now = monotonic()
        cached = self.cache.get(url)
        if cached and cached[0] > now:
            self.cache.move_to_end(url)
            return cached[1]
        try:
            result = self.fetch(url, product)
        except (OSError, URLError, ValueError):
            result = {"status": "page_unavailable", "source_url": url}
        self.cache[url] = (now + (900 if result["status"] == "found" else 120), result)
        self.cache.move_to_end(url)
        if len(self.cache) > 128:
            self.cache.popitem(last=False)
        return result

    def fetch(self, url, product):
        request = Request(url, headers={"Accept": "text/html", "User-Agent": "SoftlineStoreAssistant/1.0"})
        with self.opener.open(request, timeout=TIMEOUT) as response:
            if response.headers.get_content_type() != "text/html":
                return {"status": "unexpected_content", "source_url": url}
            deadline = monotonic() + TIMEOUT
            body = bytearray()
            while monotonic() < deadline:
                chunk = response.read1(min(65536, LIMIT + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
                if len(body) > LIMIT:
                    return {"status": "page_too_large", "source_url": url}
            else:
                return {"status": "page_timeout", "source_url": url}
            charset = response.headers.get_content_charset() or "utf-8"
        parser = Description()
        parser.feed(body.decode(charset, errors="replace"))
        lines = [" ".join(line.split()) for line in " ".join(parser.parts).splitlines()]
        identity = (product.get("sku") or product["name"]).casefold()
        if not any(identity in line.casefold() for line in lines):
            return {"status": "identity_unconfirmed", "source_url": url}
        relevant = [line for line in lines if any(term in line.casefold() for term in
                    ("совместим", "платформа", "лиценз", "системные требован", "поддерж", "редакц", "ограничен", "функци"))]
        return {"status": "found", "source_url": url, "title": product["name"],
                "text": "\n".join(relevant)[:4500]}
