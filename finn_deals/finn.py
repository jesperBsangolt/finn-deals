"""Rolig henting av annonser fra Finn.no (Torget).

Henter kun første side av hvert søk (nyeste først), med god pause mellom
forespørsler. Får vi 403/429/503 stopper vi hele kjøringen og venter i flere
timer: sperrer skal respekteres, ikke omgås.
"""
from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlparse

import requests
from bs4 import BeautifulSoup

SEARCH_API = "https://www.finn.no/recommerce/forsale/search/api/search/{searchkey}"
USER_AGENT = "finn-deals/0.1 (privat bruk, lav frekvens)"


class Blocked(Exception):
    """Finn svarte med en sperre eller rate limit (401/403/429)."""

    def __init__(self, msg: str, retry_after: int | None = None):
        super().__init__(msg)
        self.retry_after = retry_after


class Transient(Exception):
    """Midlertidig serverfeil hos Finn (5xx) også etter ett nytt forsøk."""


@dataclass
class Listing:
    id: str
    search: str
    title: str
    price: int | None
    url: str
    image: str | None = None
    location: str | None = None
    published: int | None = None  # epoch sekunder
    trade_type: str | None = None
    lat: float | None = None
    lon: float | None = None
    description: str | None = None
    images: list[str] = field(default_factory=list)


class PoliteClient:
    def __init__(self, min_delay: float = 4.0, max_delay: float = 9.0):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "nb-NO,nb;q=0.9"})
        self.min_delay, self.max_delay = min_delay, max_delay
        self._last = 0.0

    def _get_once(self, url: str, **kw) -> requests.Response:
        wait = random.uniform(self.min_delay, self.max_delay) - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        r = self.s.get(url, timeout=20, **kw)
        self._last = time.time()
        return r

    def get(self, url: str, **kw) -> requests.Response:
        r = self._get_once(url, **kw)
        host = urlparse(url).netloc
        if r.status_code in (401, 403, 429):
            ra = r.headers.get("Retry-After", "")
            raise Blocked(f"{r.status_code} fra {host}", int(ra) if ra.isdigit() else None)
        if r.status_code >= 500:
            time.sleep(random.uniform(20, 40))  # ett rolig nytt forsøk
            r = self._get_once(url, **kw)
            if r.status_code in (401, 403, 429):
                ra = r.headers.get("Retry-After", "")
                raise Blocked(f"{r.status_code} fra {host}", int(ra) if ra.isdigit() else None)
            if r.status_code >= 500:
                raise Transient(f"{r.status_code} fra {host}")
        r.raise_for_status()
        return r


def params_from_search_url(url: str) -> dict:
    """Gjør en vanlig Finn-søke-URL fra nettleseren om til API-parametre.

    Eksempel: https://www.finn.no/recommerce/forsale/search?q=rtx+3080&price_to=6000
    """
    params: dict[str, list[str]] = {}
    for k, v in parse_qsl(urlparse(url).query, keep_blank_values=False):
        if k in ("page", "sort"):
            continue
        params.setdefault(k, []).append(v)
    params["sort"] = ["PUBLISHED_DESC"]
    return params


def _int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def parse_search_json(data: dict, search_name: str) -> list[Listing]:
    out = []
    for d in data.get("docs") or []:
        ad_id = str(d.get("ad_id") or d.get("id") or "")
        if not ad_id:
            continue
        price = d.get("price")
        amount = _int(price.get("amount")) if isinstance(price, dict) else _int(price)
        img = d.get("image") or (d.get("image_urls") or [None])[0]
        img_url = img.get("url") if isinstance(img, dict) else (img if isinstance(img, str) else None)
        ts = _int(d.get("timestamp"))
        if ts and ts > 10**11:  # millisekunder
            ts //= 1000
        url = d.get("canonical_url") or f"https://www.finn.no/recommerce/forsale/item/{ad_id}"
        lat = lon = None
        c = d.get("coordinates")
        if isinstance(c, dict):
            lat, lon = c.get("lat", c.get("latitude")), c.get("lon", c.get("lng", c.get("longitude")))
        elif isinstance(c, (list, tuple)) and len(c) == 2:
            lat, lon = c
        try:
            lat, lon = (float(lat), float(lon)) if lat is not None and lon is not None else (None, None)
        except (TypeError, ValueError):
            lat = lon = None
        out.append(Listing(
            id=ad_id, search=search_name, title=(d.get("heading") or "").strip(), price=amount,
            url=url, image=img_url, location=d.get("location"), published=ts,
            trade_type=d.get("trade_type"), lat=lat, lon=lon,
        ))
    return out


def search(client: PoliteClient, search_url: str, search_name: str, page: int = 1) -> list[Listing]:
    params = params_from_search_url(search_url)
    searchkey = (params.pop("searchkey", None) or ["SEARCH_ID_BAP_COMMON"])[0]
    if page > 1:
        params["page"] = [str(page)]
    r = client.get(SEARCH_API.format(searchkey=searchkey), params=params)
    return parse_search_json(r.json(), search_name)


def parse_ad_html(html: str) -> tuple[str | None, list[str]]:
    """Henter beskrivelse og bilde-URLer fra en annonseside (best effort)."""
    soup = BeautifulSoup(html, "html.parser")
    desc = None
    # 1) Strukturerte data (JSON-LD)
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            obj = json.loads(tag.string or "")
        except (ValueError, TypeError):
            continue
        for o in obj if isinstance(obj, list) else [obj]:
            if isinstance(o, dict) and o.get("description"):
                desc = o["description"]
                break
        if desc:
            break
    # 2) Beskrivelsesseksjonen på siden
    if not desc:
        node = soup.find(attrs={"data-testid": re.compile("description", re.I)}) or soup.find(
            "section", attrs={"aria-label": re.compile("beskrivelse", re.I)})
        if node:
            desc = node.get_text("\n", strip=True)
    # 3) Meta-beskrivelse (kan være forkortet)
    if not desc:
        m = soup.find("meta", property="og:description") or soup.find("meta", attrs={"name": "description"})
        if m:
            desc = m.get("content")
    images = []
    for m in soup.find_all("meta", property="og:image"):
        if m.get("content") and m["content"] not in images:
            images.append(m["content"])
    return (desc[:4000] if desc else None), images


def fetch_details(client: PoliteClient, listing: Listing) -> Listing:
    r = client.get(listing.url)
    listing.description, imgs = parse_ad_html(r.text)
    listing.images = imgs or ([listing.image] if listing.image else [])
    return listing
