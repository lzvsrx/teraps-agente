"""Read public web pages for evidence and change detection."""
import hashlib
import ipaddress
import json
import socket
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin, urlsplit

import urllib3
from lxml import html

MAX_PAGE = 1_500_000


def public_page(url):
    for _ in range(4):
        target = urlsplit(url)
        if (target.scheme not in {"http", "https"} or not target.hostname or
                target.username or target.password or target.port not in {None, 80, 443}):
            raise ValueError("Use uma URL pública HTTP ou HTTPS.")
        port = target.port or (443 if target.scheme == "https" else 80)
        addresses = socket.getaddrinfo(target.hostname, port, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(entry[4][0]).is_global for entry in addresses):
            raise ValueError("O endereço precisa apontar para um servidor público.")
        endpoint = next((entry[4][0] for entry in addresses if entry[0] == socket.AF_INET), addresses[0][4][0])
        if target.scheme == "https":
            pool = urllib3.HTTPSConnectionPool(endpoint, port, server_hostname=target.hostname,
                                               assert_hostname=target.hostname)
        else:
            pool = urllib3.HTTPConnectionPool(endpoint, port)
        try:
            response = pool.request(
                "GET", (target.path or "/") + ("?" + target.query if target.query else ""),
                headers={"Host": target.netloc, "User-Agent": "Teraps/1.0", "Accept": "text/html,text/plain"},
                redirect=False, preload_content=False, retries=False,
                timeout=urllib3.Timeout(connect=4, read=5),
            )
            if response.status in {301, 302, 303, 307, 308} and response.headers.get("Location"):
                url = urljoin(url, response.headers["Location"])
                continue
            if response.status != 200:
                raise ValueError(f"A página respondeu HTTP {response.status}.")
            content_type = response.headers.get("Content-Type", "").lower()
            if not any(kind in content_type for kind in ("text/html", "text/plain", "application/xhtml+xml")):
                raise ValueError("A fonte precisa servir HTML ou texto.")
            raw = response.read(MAX_PAGE + 1, decode_content=True)
            if len(raw) > MAX_PAGE:
                raise ValueError("A página excede o limite de leitura.")
            if "text/plain" in content_type:
                return {"title": target.hostname, "url": url, "text": raw.decode("utf-8", "replace"),
                        "price": None, "currency": ""}
            doc = html.fromstring(raw)
            title = " ".join(doc.xpath("//title/text()")).strip() or target.hostname
            price, currency = page_price(doc)
            for node in doc.xpath("//script|//style|//nav|//footer|//header|//aside|//noscript"):
                node.drop_tree()
            region = doc.xpath("//main|//article") or doc.xpath("//body") or [doc]
            content = " ".join(region[0].text_content().split())
            if not content:
                raise ValueError("A página não retornou texto legível.")
            return {"title": title, "url": url, "text": content, "price": price, "currency": currency}
        finally:
            pool.close()
    raise ValueError("A página fez redirecionamentos demais.")


def page_price(doc):
    def amounts(value):
        if isinstance(value, dict):
            currency = value.get("priceCurrency")
            price = value.get("price", value.get("lowPrice"))
            if price is not None and currency:
                yield price, currency
            for child in value.values():
                yield from amounts(child)
        elif isinstance(value, list):
            for child in value:
                yield from amounts(child)
    candidates = []
    for script in doc.xpath('//script[@type="application/ld+json"]/text()'):
        try:
            candidates.extend(amounts(json.loads(script)))
        except (ValueError, RecursionError):
            continue
    for prefix in ("product:price", "og:price"):
        amount = doc.xpath(f'//meta[@property="{prefix}:amount"]/@content')
        currency = doc.xpath(f'//meta[@property="{prefix}:currency"]/@content')
        if amount and currency:
            candidates.append((amount[0], currency[0]))
    for amount, currency in candidates:
        try:
            value = Decimal(str(amount).replace(",", "."))
            if value.is_finite() and value >= 0 and len(str(value)) < 20:
                return str(value), str(currency)[:10].upper()
        except InvalidOperation:
            continue
    return None, ""


def evidence(page, query=""):
    words = set(query.casefold().split())
    content = page["text"]
    blocks = [content[offset:offset + 540] for offset in range(0, min(len(content), 180_000), 540)]
    excerpt = max(blocks, key=lambda chunk: len(words.intersection(chunk.casefold().split())), default="")
    return {"title": page["title"][:250], "url": page["url"], "snippet": excerpt,
            "price": page["price"], "currency": page["currency"],
            "fingerprint": hashlib.sha256(content.encode()).hexdigest()}
