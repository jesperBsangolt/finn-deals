import time

from finn_deals import finn
from finn_deals.main import run
import datetime as dt

from finn_deals.notify import Email, Ntfy
from finn_deals.scoring import classify, reference_price
from finn_deals.store import Store

CFG = {"active_hours": [0, 24], "min_samples": 5, "bootstrap_pages": 1, "defect_words": ["defekt", "knust skjerm"],
       "exclude_words": ["ønskes kjøpt"], "min_score": 7, "min_profit": 500,
       "searches": [{"name": "iPhone 13", "url": "https://www.finn.no/recommerce/forsale/search?q=iphone+13"}]}


def doc(i, heading, price, trade="Til salgs"):
    return {"ad_id": i, "heading": heading, "price": {"amount": price, "currency_code": "NOK"},
            "canonical_url": f"https://www.finn.no/recommerce/forsale/item/{i}", "location": "Oslo",
            "image": {"url": f"https://images.finncdn.no/{i}.jpg"}, "timestamp": int(time.time() * 1000),
            "trade_type": trade}


def test_params_from_url():
    p = finn.params_from_search_url("https://www.finn.no/recommerce/forsale/search?q=rtx+3080&price_to=6000&page=3&sort=X")
    assert p["q"] == ["rtx 3080"] and p["price_to"] == ["6000"] and p["sort"] == ["PUBLISHED_DESC"]
    assert "page" not in p and "searchkey" not in p


def test_parse_search_json():
    ls = finn.parse_search_json({"docs": [doc(1, "iPhone 13 128GB", 4500)]}, "s")
    assert ls[0].id == "1" and ls[0].price == 4500 and ls[0].published < 10**11


def test_reference_ignores_accessories():
    ref = reference_price([4500, 4800, 5000, 5200, 5500, 150, 99, 30000], 5)
    assert ref and 4800 <= ref[0] <= 5200


def test_classify():
    ref = (5000, 20)
    assert classify(3500, "iPhone 13", False, ref, {}, {}).reason == "under_marked"
    assert classify(4500, "iPhone 13", False, ref, {}, {}) is None
    assert classify(2000, "iPhone 13 knust skjerm", True, ref, {}, {}).reason == "reparasjon"
    assert classify(1, "iPhone 13", False, ref, {}, {}) is None
    assert classify(300, "iPhone 13", False, ref, {}, {}) is None  # tilbehør/feilpris


def test_full_run(tmp_path, capsys):
    store = Store(tmp_path / "db.sqlite")
    pages = [
        [doc(i, f"iPhone 13 128GB nr {i}", 4500 + i * 100) for i in range(1, 11)],  # 1. kjøring: grunnlag
        [doc(100, "iPhone 13 pent brukt", 3000), doc(101, "iPhone 13 knust skjerm", 2000),
         doc(102, "iPhone 13 ønskes kjøpt", 3000), doc(103, "iPhone 13", 5000),
         doc(104, "iPhone 13", 3000, trade="Ønskes kjøpt")],
    ]
    calls = []

    def fetch_search(url, name, page):
        docs = pages[len(calls)]
        calls.append(1)
        return finn.parse_search_json({"docs": docs}, name)

    def analyzer(l, c):
        return {"produkt": "iPhone 13", "tilstand": "brukt", "feil": [], "reparasjon": "", "reparasjonskost_nok": 0,
                "markedsverdi_nok": 5000, "fortjeneste_nok": 5000 - l.price, "deal_score": 8,
                "faresignaler": [], "oppsummering": "Bra kjøp."}

    s1 = run(CFG, store, fetch_search, lambda l: l, analyzer, Ntfy(None, dry_run=True))
    assert s1["nye"] == 10 and s1["kandidater"] == 0
    s2 = run(CFG, store, fetch_search, lambda l: l, analyzer, Ntfy(None, dry_run=True))
    assert s2["nye"] == 3 and s2["kandidater"] == 2 and s2["push"] == 2
    out = capsys.readouterr().out
    assert "pent brukt" in out and "knust skjerm" in out and "ønskes" not in out


def test_push_cap_and_digest(tmp_path, capsys):
    store = Store(tmp_path / "db.sqlite")
    cfg = dict(CFG, max_push_per_day=1, digest_hour=20, digest_via="push")
    pages = [[doc(i, f"iPhone 13 nr {i}", 4500 + i * 100) for i in range(1, 11)],
             [doc(100, "iPhone 13 A", 2500), doc(101, "iPhone 13 B", 2600), doc(102, "iPhone 13 C", 3600)]]
    scores = {"100": 9, "101": 9, "102": 7}

    def fetch_search(url, name, page):
        return finn.parse_search_json({"docs": pages.pop(0) if pages else []}, name)

    def analyzer(l, c):
        return {"produkt": "iPhone 13", "tilstand": "brukt", "feil": [], "reparasjon": "", "reparasjonskost_nok": 0,
                "markedsverdi_nok": 5000, "fortjeneste_nok": 5000 - l.price, "deal_score": scores[l.id],
                "faresignaler": [], "oppsummering": "Ok."}

    morning = dt.datetime(2026, 12, 9, 9, 0)
    run(cfg, store, fetch_search, lambda l: l, analyzer, Ntfy(None, dry_run=True), now_local=morning)
    s = run(cfg, store, fetch_search, lambda l: l, analyzer, Ntfy(None, dry_run=True), now_local=morning)
    assert s["push"] == 1 and s["til_oppsummering"] == 2   # tak på 1 push, resten venter
    capsys.readouterr()
    run(cfg, store, fetch_search, lambda l: l, analyzer, Ntfy(None, dry_run=True), now_local=morning.replace(hour=20))
    out = capsys.readouterr().out
    assert "2 andre gode funn" in out and store.pending_digest() == []
    run(cfg, store, fetch_search, lambda l: l, analyzer, Ntfy(None, dry_run=True), now_local=morning.replace(hour=21))
    assert "andre gode funn" not in capsys.readouterr().out  # bare én oppsummering per dag


def test_blocked_pauses(tmp_path):
    store = Store(tmp_path / "db.sqlite")

    def fetch_search(url, name, page):
        raise finn.Blocked("429")

    run(CFG, store, fetch_search, lambda l: l, None, Ntfy(None, dry_run=True))
    assert int(store.get_meta("blocked_until")) > time.time()
    called = []
    run(CFG, store, lambda *a: called.append(1) or [], lambda l: l, None, Ntfy(None, dry_run=True))
    assert not called


def test_parse_ad_html():
    html = """<html><head><meta property="og:image" content="https://img/1.jpg">
    <script type="application/ld+json">{"@type":"Product","description":"Fungerer fint, litt riper."}</script>
    </head></html>"""
    desc, imgs = finn.parse_ad_html(html)
    assert desc.startswith("Fungerer") and imgs == ["https://img/1.jpg"]


def test_without_ai(tmp_path, capsys):
    store = Store(tmp_path / "db.sqlite")
    pages = [[doc(i, f"iPhone 13 nr {i}", 4500 + i * 100) for i in range(1, 11)],
             [doc(100, "iPhone 13 A", 2500), doc(101, "iPhone 13 B", 3600), doc(102, "iPhone 13 knust skjerm", 2400)]]
    fetched = []

    def fetch_search(url, name, page):
        return finn.parse_search_json({"docs": pages.pop(0) if pages else []}, name)

    morning = dt.datetime(2026, 12, 9, 9, 0)
    run(CFG, store, fetch_search, fetched.append, None, Ntfy(None, dry_run=True), now_local=morning)
    s = run(CFG, store, fetch_search, fetched.append, None, Ntfy(None, dry_run=True), now_local=morning)
    assert not fetched  # ingen annonsesider hentes uten AI
    assert s["push"] == 1 and s["til_oppsummering"] == 2  # A (50 % under) push, B og knust skjerm til oppsummering
    capsys.readouterr()
    run(CFG, store, fetch_search, fetched.append, None, Ntfy(None, dry_run=True), now_local=morning.replace(hour=21))
    assert "under median" in capsys.readouterr().out


def test_within_area():
    from finn_deals.scoring import within_area
    cfg = {"hjem": {"lat": 59.91, "lon": 10.75, "maks_avstand_km": 50, "steder": ["Drammen"]}}
    assert within_area(59.95, 10.80, "Oslo", {}, cfg)[0]           # Oslo, noen km
    assert not within_area(60.39, 5.32, "Bergen", {}, cfg)[0]       # Bergen
    assert within_area(59.74, 10.20, "Drammen", {}, cfg)[0]         # alltid ok via steder
    assert within_area(60.39, 5.32, "Bergen", {"maks_avstand_km": 500}, cfg)[0]  # søket overstyrer
    assert within_area(None, None, None, {}, cfg)[0]                # ukjent posisjon tas med
    assert within_area(60.39, 5.32, "Bergen", {}, {})[0]            # ingen hjem satt: alt ok
    ls = finn.parse_search_json({"docs": [dict(doc(5, "x", 1000), coordinates={"lat": 59.9, "lon": 10.7})]}, "s")
    assert ls[0].lat == 59.9 and ls[0].lon == 10.7


def test_rotation_quiet_hours_and_transient(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    searches = [{"name": f"S{i}", "url": f"https://www.finn.no/x?q={i}"} for i in range(5)]
    cfg = dict(CFG, searches=searches, searches_per_run=2, active_hours=[7, 23])
    seen = []

    def fetch_search(url, name, page):
        seen.append(name)
        return []

    noon = dt.datetime(2026, 12, 10, 12, 0)
    run(cfg, store, fetch_search, lambda l: l, None, Ntfy(None, dry_run=True), now_local=noon)
    run(cfg, store, fetch_search, lambda l: l, None, Ntfy(None, dry_run=True), now_local=noon)
    run(cfg, store, fetch_search, lambda l: l, None, Ntfy(None, dry_run=True), now_local=noon)
    assert seen == ["S0", "S1", "S2", "S3", "S4", "S0"]
    seen.clear()
    run(cfg, store, fetch_search, lambda l: l, None, Ntfy(None, dry_run=True), now_local=noon.replace(hour=2))
    assert not seen  # natt: ingen forespørsler

    def flaky(url, name, page):
        seen.append(name)
        raise finn.Transient("503")

    run(dict(cfg, searches_per_run=5), store, flaky, lambda l: l, None, Ntfy(None, dry_run=True), now_local=noon)
    assert len(seen) == 2  # stopper runden etter to serverfeil, men ingen lang pause
    assert int(store.get_meta("blocked_until", "0")) < time.time()


def test_block_backoff(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    noon = dt.datetime(2026, 12, 10, 12, 0)

    def blocked(url, name, page):
        raise finn.Blocked("429", retry_after=None)

    run(CFG, store, blocked, lambda l: l, None, Ntfy(None, dry_run=True), now_local=noon)
    first = int(store.get_meta("blocked_until")) - time.time()
    store.set_meta("blocked_until", "0")
    run(CFG, store, blocked, lambda l: l, None, Ntfy(None, dry_run=True), now_local=noon)
    second = int(store.get_meta("blocked_until")) - time.time()
    assert 2.9 * 3600 < first < 3.1 * 3600 and 5.9 * 3600 < second < 6.1 * 3600
