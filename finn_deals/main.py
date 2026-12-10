"""Kjører én runde: hent nye annonser, finn kandidater, vurder med Claude, varsle."""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import sys
import time
from zoneinfo import ZoneInfo

import yaml

from . import finn
from .notify import Email, Ntfy, format_digest_html, format_digest_text, format_push
from .scoring import classify, has_any, reference_price, within_area
from .store import Store

log = logging.getLogger("finn_deals")


TZ = ZoneInfo("Europe/Oslo")


def run(cfg: dict, store: Store, fetch_search, fetch_details, analyzer, push: Ntfy, email: Email | None = None,
        now_local: dt.datetime | None = None) -> dict:
    cfg = dict(cfg, ai_enabled=analyzer is not None)
    stats = {"hentet": 0, "nye": 0, "kandidater": 0, "vurdert": 0, "push": 0, "til_oppsummering": 0,
             "utenfor_område": 0, "med_koordinater": 0}
    now_local = now_local or dt.datetime.now(TZ)
    now = int(time.time())
    start_h, end_h = cfg.get("active_hours", [7, 23])
    if not (start_h <= now_local.hour < end_h):
        log.info("Utenfor aktive timer (%02d–%02d), hopper over", start_h, end_h)
        return stats
    if int(store.get_meta("blocked_until", "0")) > now:
        log.warning("Finn sperret oss nylig. Venter til %s før neste forsøk.",
                    dt.datetime.fromtimestamp(int(store.get_meta("blocked_until")), dt.timezone.utc))
        return stats

    def pause(e: finn.Blocked) -> None:
        streak = int(store.get_meta("block_streak", "0")) + 1
        store.set_meta("block_streak", str(streak))
        if e.retry_after:
            secs = max(e.retry_after, 900)
        else:  # 3 t, 6 t, 12 t (maks)
            secs = int(min(cfg.get("block_pause_hours", 3) * 2 ** (streak - 1), 12) * 3600)
        store.set_meta("blocked_until", str(now + secs))
        log.error("Sperret av Finn (%s). Pauser i %.1f timer.", e, secs / 3600)
        if streak == 1:
            push.send("Finn-deal: pause", f"Finn svarte med sperre ({e}). Pauser i {secs / 3600:.0f} t "
                      "og går saktere etterpå.", priority=2, tags=["warning"])

    g_excl = cfg.get("exclude_words", [])
    defect_words = cfg.get("defect_words", [])
    min_samples = cfg.get("min_samples", 8)
    candidates = []
    blocked = False
    transient = 0

    # Bare en del av søkene per kjøring, på rundgang, så hver kjøring sender få forespørsler.
    all_searches = cfg["searches"]
    per_run = min(cfg.get("searches_per_run", len(all_searches)), len(all_searches))
    start = int(store.get_meta("rotate", "0")) % len(all_searches)
    searches = [all_searches[(start + i) % len(all_searches)] for i in range(per_run)]
    store.set_meta("rotate", str((start + per_run) % len(all_searches)))

    for s in searches:
        name = s["name"]
        first_time = store.count(name) == 0
        pages = cfg.get("bootstrap_pages", 3) if store.count(name) < min_samples else 1
        new = []
        for page in range(1, pages + 1):
            try:
                listings = fetch_search(s["url"], name, page)
            except finn.Blocked as e:
                pause(e)
                blocked = True
                break
            except Exception as e:  # serverfeil/nettverksfeil: hopp over søket denne runden
                log.warning("Hopper over søket %s: %s", name, e)
                transient += 1
                break
            stats["hentet"] += len(listings)
            stats["med_koordinater"] += sum(1 for x in listings if x.lat is not None)
            fresh = 0
            for l in listings:
                if l.trade_type and "salg" not in l.trade_type.lower():
                    continue  # "Ønskes kjøpt", "Gis bort"
                if has_any(l.title, g_excl + s.get("exclude_words", [])):
                    continue
                if s.get("must_contain") and not has_any(l.title, s["must_contain"]):
                    continue
                if store.known(l.id):
                    continue
                fresh += 1
                defect = has_any(l.title, defect_words)
                store.add(l, defect)
                new.append((l, defect))
            if fresh == 0:
                break
        stats["nye"] += len(new)
        store.commit()
        if blocked:
            break
        if transient >= 2:
            log.warning("Finn svarer ustabilt, avslutter runden tidlig")
            break
        if first_time:
            log.info("%s: første kjøring, samlet %d annonser som prisgrunnlag", name, len(new))
            continue
        ref = reference_price(store.prices(name, cfg.get("reference_days", 30)), min_samples)
        for l, defect in new:
            c = classify(l.price, l.title, defect, ref, s, cfg)
            if not c:
                continue
            ok, c.distance = within_area(l.lat, l.lon, l.location, s, cfg)
            if ok:
                candidates.append((l, c))
            else:
                stats["utenfor_område"] += 1

    stats["kandidater"] = len(candidates)
    candidates.sort(key=lambda lc: -(lc[1].discount or 0))

    today = now_local.date().isoformat()
    pushes_today = int(store.get_meta(f"push:{today}", "0"))
    used_today = int(store.get_meta(f"analyses:{today}", "0"))
    per_run = cfg.get("max_analyses_per_run", 6)
    per_day = cfg.get("max_analyses_per_day", 40)

    for l, c in candidates:
        if blocked or (analyzer and (stats["vurdert"] >= per_run or used_today >= per_day)):
            break
        if analyzer:  # annonsesiden hentes bare når AI skal lese beskrivelsen
            try:
                fetch_details(l)
            except finn.Blocked as e:
                pause(e)
                blocked = True
                break
            except Exception as e:
                log.warning("Fikk ikke hentet en annonseside: %s", type(e).__name__)
                l.images = [l.image] if l.image else []
        a = None
        if analyzer:
            a = analyzer(l, c)
            stats["vurdert"] += 1
            used_today += 1
            store.set_meta(f"analyses:{today}", str(used_today))
            good = bool(a) and a["deal_score"] >= cfg.get("min_score", 7) and a["fortjeneste_nok"] >= cfg.get("min_profit", 500)
            top = good and a["deal_score"] >= cfg.get("push_min_score", 8) and a["fortjeneste_nok"] >= cfg.get("push_min_profit", 1000)
        else:  # uten AI: bare prisstatistikk
            good = c.reason != "ai"
            push_disc = cfg.get("push_min_discount_repair", 0.6) if c.reason == "reparasjon" else cfg.get("push_min_discount", 0.4)
            top = good and (c.discount or 0) >= push_disc
        status = 0
        if top and pushes_today < cfg.get("max_push_per_day", 5):
            title, msg = format_push(l, c, a)
            if push.send(title, msg, click=l.url, image=(l.images or [l.image])[0], priority=4, tags=["moneybag"]):
                status = 1
                pushes_today += 1
                store.set_meta(f"push:{today}", str(pushes_today))
                stats["push"] += 1
        if good and status == 0:
            status = 2
            stats["til_oppsummering"] += 1
        store.save_analysis(l.id, a or {"rabatt": c.discount, "median": c.reference}, status)
        store.commit()

    if not blocked:
        store.set_meta("block_streak", "0")
    send_digest(cfg, store, push, email, now_local)
    store.prune(cfg.get("keep_days", 60))
    store.commit()
    return stats


def send_digest(cfg: dict, store: Store, push: Ntfy, email: Email | None, now_local: dt.datetime) -> None:
    """Én samlet melding per dag med de gode funnene som ikke ble push-varslet."""
    if not cfg.get("daily_digest", True) or now_local.hour < cfg.get("digest_hour", 20):
        return
    today = now_local.date().isoformat()
    if store.get_meta("digest_sent") == today:
        return
    items = store.pending_digest()
    store.set_meta("digest_sent", today)
    if not items:
        return
    title = f"Finn-deals: {len(items)} andre gode funn i dag"
    sent = False
    if email and (email.enabled or email.dry_run) and cfg.get("digest_via", "email") == "email":
        sent = email.send(title, format_digest_html(items))
    if not sent:
        sent = push.send(title, format_digest_text(items[:15]), priority=2, tags=["clipboard"])
    if sent:
        store.mark_digested([i["id"] for i in items])


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Finn deal-finner")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--db", default="data/finn.sqlite")
    p.add_argument("--dry-run", action="store_true", help="Ingen Claude, push eller e-post, bare utskrift")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    with open(args.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    hjem = os.environ.get("HJEM", "").strip()
    if hjem:
        try:
            lat, lon, *rest = [float(x) for x in hjem.replace(" ", "").split(",")]
            cfg["hjem"] = {"lat": lat, "lon": lon, "maks_avstand_km": rest[0] if rest else 50,
                           "ta_med_ukjent_sted": True}
            log.info("Områdefilter er på")
        except ValueError:
            log.error("HJEM har feil format. Bruk: breddegrad,lengdegrad,km  f.eks. 59.91,10.75,50")
    store = Store(args.db)
    client = finn.PoliteClient(cfg.get("min_delay", 4), cfg.get("max_delay", 9))

    analyzer = None
    if not args.dry_run and os.environ.get("ANTHROPIC_API_KEY"):
        import anthropic
        from .analyze import analyze
        ac = anthropic.Anthropic()
        model = cfg.get("model", "claude-opus-5-5")
        analyzer = lambda l, c: analyze(ac, model, l, c)  # noqa: E731
    elif not args.dry_run:
        log.info("Ingen ANTHROPIC_API_KEY: kjører med bare prisstatistikk (uten AI)")

    push = Ntfy(os.environ.get("NTFY_TOPIC"), os.environ.get("NTFY_SERVER") or "https://ntfy.sh",
                os.environ.get("NTFY_TOKEN"), dry_run=args.dry_run)
    email = Email(os.environ.get("EMAIL_FROM"), os.environ.get("EMAIL_APP_PASSWORD"), os.environ.get("EMAIL_TO"),
                     host=os.environ.get("SMTP_HOST") or "smtp.gmail.com",
                     port=int(os.environ.get("SMTP_PORT") or 465), dry_run=args.dry_run)
    stats = run(cfg, store,
                fetch_search=lambda url, name, page: finn.search(client, url, name, page),
                fetch_details=lambda l: finn.fetch_details(client, l),
                analyzer=analyzer, push=push, email=email)
    log.info("Ferdig: %s", stats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
