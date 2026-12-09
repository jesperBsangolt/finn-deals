# Midlertidig diagnose: finner riktig Finn-endepunkt. Skriver bare statuskoder og nøkkelnavn, aldri annonseinnhold.
import json, re, time, requests
UA = {"User-Agent": "finn-deals/0.1 (privat bruk, lav frekvens)", "Accept-Language": "nb-NO"}
urls = [
    "https://www.finn.no/api/search-qf?searchkey=SEARCH_ID_BAP_COMMON&vertical=bap&q=steam+deck",
    "https://www.finn.no/api/search-qf?searchkey=SEARCH_ID_BAP_ALL&q=steam+deck",
    "https://www.finn.no/recommerce/forsale/search/api/search/SEARCH_ID_BAP_COMMON?q=steam+deck",
    "https://www.finn.no/recommerce/forsale/search?q=steam+deck",
]
for u in urls:
    time.sleep(5)
    try:
        r = requests.get(u, headers=UA, timeout=20)
    except Exception as e:
        print("URL", u, "EXC", type(e).__name__); continue
    t = r.text
    print("URL", u, "STATUS", r.status_code, "CT", r.headers.get("content-type"), "LEN", len(t))
    print("  counts: docs", t.count('"docs"'), "ad_id", t.count('"ad_id"'), "heading", t.count('"heading"'),
          "next_data", t.count("__NEXT_DATA__"), "ld+json", t.count("ld+json"), "canonical_url", t.count('"canonical_url"'))
    try:
        d = r.json(); print("  json top keys", list(d)[:20])
        if d.get("docs"): print("  doc keys", sorted(d["docs"][0].keys())); print("  price", type(d["docs"][0].get("price")).__name__, list(d["docs"][0].get("price") or {}) if isinstance(d["docs"][0].get("price"), dict) else "")
    except Exception:
        for m in re.finditer(r'<script[^>]*(id|type)="([^"]+)"', t):
            print("  script", m.group(1), m.group(2))
        i = t.find('"ad_id"')
        if i > 0:
            print("  around ad_id keys:", sorted(set(re.findall(r'"([a-z_]+)":', t[max(0, i-1500):i+1500])))[:60])
        for m in re.finditer(r'https://www\.finn\.no/[a-z/_-]*api[a-z/_-]*', t):
            print("  api ref", m.group(0))
