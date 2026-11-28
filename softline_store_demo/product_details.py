"""Read public product details without changing the catalog snapshot."""
import gzip
import json
import re
from collections import OrderedDict
from datetime import datetime, timezone
from html import escape
from html.parser import HTMLParser
from threading import BoundedSemaphore, Condition
from time import monotonic
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener

from softline_agent.product_page import NoRedirect

STORE = "store.softline.ru"
MAX_PAGE_BYTES = 2_000_000
FETCH_TIMEOUT = 12
VOID = set("area base br col embed hr img input link meta param source track wbr".split())
PARAGRAPHS = set("br div h1 h2 h3 h4 h5 li ol p table tr ul".split())
CONTENT_TAGS = set("p br strong b em i u sub sup h3 h4 h5 h6 ul ol li a img table caption thead tbody tfoot tr th td".split())
IGNORED_TAGS = set("script style noscript template button iframe form input select textarea object".split())
COMPARISON_ICONS = {"#check-circle-filled": "Есть", "#x-circle": "—"}


class Element:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.classes = set((self.attrs.get("class") or "").split())
        self.children = []

    def matching(self, *, cls=None, tag=None, **attrs):
        pending = [self]
        while pending:
            node = pending.pop()
            if ((cls is None or cls in node.classes) and (tag is None or node.tag == tag)
                    and all(node.attrs.get(key) == value for key, value in attrs.items())):
                yield node
            pending.extend(child for child in reversed(node.children) if isinstance(child, Element))

    def first(self, **kwargs):
        return next(self.matching(**kwargs), EMPTY)

    def text(self, *, multiline=False, omit_tables=False):
        parts = []

        def collect(node):
            if node.tag in IGNORED_TAGS or node.tag == "svg" or (omit_tables and node.tag == "table"):
                return
            if node.tag in PARAGRAPHS:
                parts.append("\n")
            if multiline and node.tag == "li":
                parts.append("• ")
            for child in node.children:
                if isinstance(child, Element):
                    collect(child)
                else:
                    parts.append(re.sub(r"\s+", " ", child))
            if node.tag in PARAGRAPHS:
                parts.append("\n")
            elif node.tag in {"td", "th"}:
                parts.append(" ")

        collect(self)
        value = "".join(parts)
        if multiline:
            return "\n".join(line for line in (" ".join(line.split()) for line in value.splitlines()) if line)
        return " ".join(value.split())


EMPTY = Element("")


def public_asset(value, base_url, host):
    try:
        url = urlsplit(urljoin(base_url, value))
    except ValueError:
        return None
    if url.scheme == "https" and url.netloc == host:
        return url.geturl()
    return None


def format_product_content(node, source_url):
    """Rebuild supported document markup with escaped content and fixed attributes."""
    if isinstance(node, str):
        return escape(node)
    if node.tag in IGNORED_TAGS or "hidden" in node.attrs or re.search(
        r"(?:^|;)\s*display\s*:\s*none\b", node.attrs.get("style") or "", re.I
    ):
        return ""
    if node.tag == "svg":
        icon = node.first(tag="use").attrs.get("xlink:href")
        return COMPARISON_ICONS.get(icon, "")
    if node.tag == "br":
        return "<br>"
    if node.tag == "img":
        source = node.attrs.get("data-src") or node.attrs.get("src")
        image = source and public_asset(source, source_url, "img.softline.com")
        return (f'<img src="{escape(image)}" alt="{escape(node.attrs.get("alt") or "")}" loading="lazy">'
                if image else "")

    content = "".join(format_product_content(child, source_url) for child in node.children)
    if node.tag == "a":
        href = node.attrs.get("href")
        link = href and public_asset(href, source_url, STORE)
        return f'<a href="{escape(link)}" target="_blank" rel="noopener">{content}</a>' if link else content
    if node.tag == "table":
        return ('<div class="product-table-scroll" role="region" aria-label="Таблица сравнения" tabindex="0">'
                f"<table>{content}</table></div>")
    if node.tag == "tr" and node.first(cls="js-upsale-to-cart-wrapper") is not EMPTY:
        return ""

    tag = "h3" if node.tag in {"h1", "h2"} else node.tag
    if tag not in CONTENT_TAGS:
        return content
    attrs = ""
    if tag in {"th", "td"}:
        for name in ("colspan", "rowspan"):
            value = node.attrs.get(name) or ""
            if re.fullmatch(r"[1-9][0-9]?", value):
                attrs += f' {name}="{value}"'
        scope = node.attrs.get("scope")
        if tag == "th" and scope in {"col", "row", "colgroup", "rowgroup"}:
            attrs += f' scope="{scope}"'
    return f"<{tag}{attrs}>{content}</{tag}>"


class ProductMarkup(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Element("")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Element(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)
            if len(self.stack) > 128:
                raise ValueError("Product page nesting exceeds limit")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.stack.pop()

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def product_path(url, offer_id):
    parsed = urlsplit(url)
    path = parsed.path.rstrip("/")
    if (parsed.scheme == "https" and parsed.netloc == STORE and not parsed.query and not parsed.fragment
            and re.fullmatch(r"/[^/]+/[^/]*-" + re.escape(offer_id), path)):
        return path
    return None


def price_minor(value):
    match = re.fullmatch(r"(\d{1,12})(?:[,.](\d{1,2}))?", value.replace(" ", ""))
    if match:
        amount = int(match[1]) * 100 + int((match[2] or "").ljust(2, "0"))
        return amount or None
    return None


def price_details(document, path, description):
    actions = document.first(cls="b-product-tabs-menu__actions")
    buy = document.first(id="buy-container")
    unavailable = buy.first(cls="b-call-price").text().casefold()
    if "нет в наличии" in unavailable or "снят с продажи" in unavailable:
        return {"mode": "unavailable", "available": False}
    price_node = actions.first(cls="js-price-with-discount")
    if price_node is EMPTY:
        price_node = buy.first(cls="js-price-with-discount")
    price = price_minor(price_node.text())
    if (actions.first(cls="js-add-to-request") is not EMPTY
            or buy.first(cls="js-add-to-request") is not EMPTY) and price is None:
        return {"mode": "request"}

    purchase = buy.first(id="product_counter_wrapper")
    quantity = purchase.first(tag="input", name="product-amount").attrs.get("value") or ""
    unit_price = price_minor(purchase.first(cls="js-price-by-one").text())
    if price:
        add_to_cart = actions.first(cls="js-add-to-cart") is not EMPTY or buy.first(cls="js-add-to-cart") is not EMPTY
        return {"mode": "listed", "minor": price, "unit_minor": unit_price,
                "quantity": int(quantity) if re.fullmatch(r"[0-9]{1,6}", quantity) else None,
                "available": True if add_to_cart else None}

    for node in description.matching(tag="script", type="application/ld+json"):
        try:
            data = json.loads("".join(c for c in node.children if isinstance(c, str)))
        except ValueError:
            continue
        offer = data.get("offers") if isinstance(data, dict) and data.get("@type") == "Product" else None
        if not isinstance(offer, dict) or offer.get("priceCurrency") != "RUB":
            continue
        url = offer.get("url")
        if not isinstance(url, str) or product_path(url, path.rsplit("-", 1)[-1]) != path:
            continue
        availability = str(offer.get("availability", "")).rsplit("/", 1)[-1]
        if availability in {"OutOfStock", "Discontinued", "SoldOut"}:
            return {"mode": "unavailable", "available": False}
        value = price_minor(str(offer.get("price", "")))
        if value:
            return {"mode": "listed", "minor": value,
                    "available": True if availability == "InStock" else None}
    return None


def read_reviews(document, tab, path):
    summary = document.first(cls="b-product-rate-btn__text").text()
    if tab.first(cls="b-overall-rating__no-reviews") is not EMPTY or summary.casefold() == "нет отзывов":
        return {"summary": "Нет отзывов", "items": []}
    items = []
    for review in tab.matching(cls="b-review"):
        author = review.first(cls="b-review__user-name").text()
        date = review.first(cls="b-review__date").text()
        body = review.first(cls="b-review__list").text(multiline=True)
        stars = sum(star.attrs.get("xlink:href") == "#star" or star.attrs.get("href") == "#star"
                    for star in review.first(cls="b-review__stars-list").matching(tag="use"))
        variant = review.first(cls="b-review__product")
        other_variant = (variant.attrs.get("href") or "").rstrip("/") != path
        if author or date or body or stars:
            items.append({"author": author, "date": date, "text": body[:6000], "stars": stars or None,
                          "variant": variant.text() if other_variant else ""})
        if len(items) >= 20:
            break
    return {"summary": summary, "items": items} if summary or items else None


def parse_details(html, url, offer_id):
    parser = ProductMarkup()
    parser.feed(html)
    parser.close()
    document = parser.root
    path = product_path(url, offer_id)
    canonical = document.first(tag="link", rel="canonical").attrs.get("href") or ""
    if not path or product_path(canonical, offer_id) != path:
        return None
    title = document.first(tag="h1", cls="b-product-head__name").text()
    tabs = document.first(id="product-tab-content")
    if not title or tabs is EMPTY:
        return None

    def product_tab(name):
        return tabs.first(cls="b-product__content-item", **{"data-tab": name})

    description = product_tab("description")
    short_description = document.first(id="description-block").first(cls="b-pure-content")
    if short_description is EMPTY:
        short_description = description.first(cls="b-pure-content")
    specs = []
    for group in product_tab("properties").matching(cls="b-product__specs-box"):
        rows = []
        for item in group.matching(cls="b-product-specs__item"):
            label = item.first(cls="b-product-specs__label").text()
            value = item.first(cls="b-product-specs__value").text()
            if label and value:
                rows.append([label, value])
        if rows:
            specs.append({"name": group.first(cls="b-product-specs__title").text(), "rows": rows})

    gallery = description.first(cls="js-main-gallery")
    images = []
    for image in gallery.matching(tag="img"):
        url_parts = urlsplit(image.attrs.get("data-src") or image.attrs.get("src") or "")
        if url_parts.scheme == "https" and url_parts.netloc == "img.softline.com":
            images.append(url_parts.geturl())

    delivery_tab = product_tab("delivery")
    delivery = []
    for row in delivery_tab.matching(cls="b-delivery-details-table__row"):
        label = row.first(cls="b-delivery-details-table__title").text().rstrip(":")
        value = row.first(cls="b-delivery-details-table__value").text()
        if label and value:
            delivery.append([label, value])
    notice = description.first(cls="b-product-features__text").text()
    payment = [item.first(tag="span").text()
               for item in delivery_tab.matching(cls="b-delivery-details__list-item")]
    comparison = product_tab("comparing").first(tag="table")
    paragraphs = [paragraph.text() for paragraph in short_description.matching(tag="p")]
    description_text = short_description.text(multiline=True, omit_tables=True)[:24000]
    preview = next((text for text in paragraphs if len(text) >= 100), description_text.split("\n", 1)[0])
    return {
        "source_url": canonical,
        "description": description_text,
        "description_preview": preview[:600],
        "description_html": format_product_content(short_description, canonical),
        "comparison_html": format_product_content(comparison, canonical),
        "summary": list(dict.fromkeys(row.text() for row in description.matching(cls="b-product-hardware__short-spec"))),
        "specs": specs,
        "images": list(dict.fromkeys(images))[:12],
        "price": price_details(document, path, description),
        "reviews": read_reviews(document, product_tab("reviews"), path),
        "delivery": delivery,
        "payment": [text for text in payment if text],
        "notice": delivery_tab.first(cls="b-notification__content").text() or notice,
    }


class ProductDetails:
    def __init__(self):
        self.cache = OrderedDict()
        self.condition = Condition()
        self.slots = BoundedSemaphore(4)
        self.pending = set()

    def read(self, offer):
        url = offer.get("url") or ""
        offer_id = str(offer["offer_id"])
        try:
            if not product_path(url, offer_id):
                return None
        except ValueError:
            return None

        with self.condition:
            if not self.condition.wait_for(lambda: url not in self.pending, timeout=FETCH_TIMEOUT + 1):
                return None
            previous = self.cache.get(url)
            if previous and previous[0] > monotonic():
                self.cache.move_to_end(url)
                return previous[1]
            if not self.slots.acquire(blocking=False):
                return None
            self.pending.add(url)

        result = None
        try:
            request = Request(url, headers={"Accept": "text/html", "Accept-Encoding": "gzip",
                                            "User-Agent": "SoftlineStoreDemo/1.0"})
            deadline = monotonic() + FETCH_TIMEOUT
            with build_opener(NoRedirect()).open(request, timeout=FETCH_TIMEOUT) as response:
                if response.headers.get_content_type() != "text/html":
                    return None
                charset = response.headers.get_content_charset() or "utf-8"
                encoding = response.headers.get("Content-Encoding", "").lower()
                if encoding not in {"", "identity", "gzip"}:
                    return None
                stream = gzip.GzipFile(fileobj=response) if encoding == "gzip" else response
                body = bytearray()
                while monotonic() < deadline:
                    chunk = stream.read1(min(65_536, MAX_PAGE_BYTES + 1 - len(body)))
                    if not chunk:
                        result = parse_details(body.decode(charset, errors="replace"), url, offer_id)
                        break
                    body.extend(chunk)
                    if len(body) > MAX_PAGE_BYTES:
                        break
            if result:
                result["checked_at"] = datetime.now(timezone.utc).isoformat()
            return result
        except (OSError, EOFError, LookupError, ValueError):
            return None
        finally:
            with self.condition:
                self.cache[url] = (monotonic() + (600 if result else 30), result)
                self.cache.move_to_end(url)
                if len(self.cache) > 128:
                    self.cache.popitem(last=False)
                self.pending.remove(url)
                self.slots.release()
                self.condition.notify_all()
