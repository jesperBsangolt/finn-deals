"""Varsler på e-post (eller utskrift i tørrkjøring).

NB: Repoet er offentlig, og loggene i GitHub Actions er synlige for alle.
Derfor skrives annonser aldri til loggen, bare til e-post (eller skjerm ved --dry-run).
"""
from __future__ import annotations

import html
import logging
import smtplib
import ssl
from email.message import EmailMessage

from .finn import Listing
from .scoring import Candidate

log = logging.getLogger(__name__)


def kr(n) -> str:
    return f"{int(n):,} kr".replace(",", " ")


def format_subject(l: Listing, cand: Candidate, a: dict | None) -> str:
    score = f"{a['deal_score']}/10 · " if a else ""
    return f"Finn-deal: {score}{l.title} – {kr(l.price)}"


def format_html(l: Listing, cand: Candidate, a: dict | None) -> str:
    e = html.escape
    rows = [f"<h2 style='margin:0 0 8px'>{e(l.title)}</h2>",
            f"<p style='font-size:18px;margin:0'><b>{kr(l.price)}</b>"]
    if cand.reference:
        rows[-1] += f" &nbsp;(median {kr(cand.reference)}"
        rows[-1] += f", {cand.discount:.0%} under)" if cand.discount is not None else ")"
    rows[-1] += "</p>"
    if l.location:
        rows.append(f"<p style='margin:4px 0;color:#555'>{e(l.location)}</p>")
    img = (l.images or [l.image] if (l.images or l.image) else [None])[0]
    if img:
        rows.append(f"<p><a href='{e(l.url)}'><img src='{e(img)}' style='max-width:420px;border-radius:6px'></a></p>")
    if a:
        rows.append("<table cellpadding='4' style='border-collapse:collapse'>"
                    f"<tr><td>Score</td><td><b>{a['deal_score']}/10</b></td></tr>"
                    f"<tr><td>Produkt</td><td>{e(a['produkt'])}</td></tr>"
                    f"<tr><td>Tilstand</td><td>{e(a['tilstand'])}</td></tr>"
                    f"<tr><td>Markedsverdi</td><td>ca. {kr(a['markedsverdi_nok'])}</td></tr>"
                    f"<tr><td>Fortjeneste</td><td>ca. {kr(a['fortjeneste_nok'])}</td></tr>"
                    + (f"<tr><td>Reparasjon</td><td>{e(a['reparasjon'])} (ca. {kr(a['reparasjonskost_nok'])})</td></tr>"
                       if a.get("reparasjon") else "")
                    + (f"<tr><td>Faresignaler</td><td style='color:#b00'>{e('; '.join(a['faresignaler']))}</td></tr>"
                       if a.get("faresignaler") else "")
                    + "</table>")
        rows.append(f"<p>{e(a['oppsummering'])}</p>")
    rows.append(f"<p><a href='{e(l.url)}' style='font-size:16px'>Åpne annonsen på Finn →</a></p>")
    return "<div style='font-family:sans-serif'>" + "\n".join(rows) + "</div>"


class Email:
    """Sender via SMTP (standard: Gmail med app-passord)."""

    def __init__(self, sender: str | None, password: str | None, to: str | None,
                 host: str = "smtp.gmail.com", port: int = 465, dry_run: bool = False):
        self.sender, self.password, self.to = sender, password, to or sender
        self.host, self.port, self.dry_run = host, port, dry_run

    @property
    def enabled(self) -> bool:
        return bool(self.sender and self.password and self.to)

    def send(self, subject: str, body_html: str) -> bool:
        if self.dry_run:
            print(f"\n--- VARSEL ---\n{subject}\n{body_html}")
            return True
        if not self.enabled:
            log.warning("E-post er ikke satt opp, varsel ikke sendt")
            return False
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, self.sender, self.to
        msg.set_content("Åpne e-posten i HTML-visning.")
        msg.add_alternative(body_html, subtype="html")
        try:
            with smtplib.SMTP_SSL(self.host, self.port, context=ssl.create_default_context(), timeout=30) as s:
                s.login(self.sender, self.password)
                s.send_message(msg)
            return True
        except (smtplib.SMTPException, OSError) as ex:
            log.error("Kunne ikke sende e-post: %s", type(ex).__name__)
            return False


class Ntfy:
    """Push-varsel til mobilen via ntfy (https://ntfy.sh). Emnet (topic) fungerer som et passord:
    alle som kjenner navnet kan lese varslene, så bruk et langt, tilfeldig navn og hold det hemmelig."""

    def __init__(self, topic: str | None, server: str = "https://ntfy.sh", token: str | None = None,
                 dry_run: bool = False):
        self.topic, self.server, self.token, self.dry_run = topic, server.rstrip("/"), token, dry_run

    @property
    def enabled(self) -> bool:
        return bool(self.topic)

    def send(self, title: str, message: str, click: str | None = None, image: str | None = None,
             priority: int = 4, tags: list[str] | None = None) -> bool:
        if self.dry_run:
            print(f"\n--- PUSH (prioritet {priority}) ---\n{title}\n{message}\n{click or ''}")
            return True
        if not self.enabled:
            log.warning("NTFY_TOPIC er ikke satt, push ikke sendt")
            return False
        import requests
        body = {"topic": self.topic, "title": title[:250], "message": message[:3800], "priority": priority,
                "tags": tags or []}
        if click:
            body["click"] = click
            body["actions"] = [{"action": "view", "label": "Åpne på Finn", "url": click}]
        if image:
            body["attach"] = image
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            r = requests.post(self.server, json=body, headers=headers, timeout=20)
            r.raise_for_status()
            return True
        except requests.RequestException as ex:
            log.error("Kunne ikke sende push: %s", type(ex).__name__)
            return False


def format_push(l: Listing, cand: Candidate, a: dict | None) -> tuple[str, str]:
    title = f"{a['deal_score']}/10 · {l.title}" if a else l.title
    lines = [f"{kr(l.price)}" + (f" (median {kr(cand.reference)}, {cand.discount:.0%} under)"
                                 if cand.reference and cand.discount is not None else "")]
    if a:
        lines.append(f"Verdi ca. {kr(a['markedsverdi_nok'])} · fortjeneste ca. {kr(a['fortjeneste_nok'])}")
        if a.get("reparasjon"):
            lines.append(f"🔧 {a['reparasjon']} (ca. {kr(a['reparasjonskost_nok'])})")
        if a.get("faresignaler"):
            lines.append("⚠️ " + "; ".join(a["faresignaler"]))
        lines.append(a["oppsummering"])
    if l.location:
        lines.append(f"📍 {l.location}" + (f" ({cand.distance:.0f} km)" if cand.distance is not None else ""))
    return title, "\n".join(lines)


def format_digest_text(items: list[dict]) -> str:
    out = []
    for it in items:
        a = it.get("analysis") or {}
        score = f"{a['deal_score']}/10 · " if a.get("deal_score") is not None else ""
        profit = f" · +{kr(a['fortjeneste_nok'])}" if a.get("fortjeneste_nok") is not None else ""
        if a.get("rabatt") is not None:
            profit = f" · {a['rabatt']:.0%} under median {kr(a['median'])}"
        out.append(f"{score}{it['title']} – {kr(it['price'])}{profit}\n{it['url']}")
    return "\n\n".join(out)


def format_digest_html(items: list[dict]) -> str:
    e = html.escape
    rows = []
    for it in items:
        a = it.get("analysis") or {}
        rows.append(
            f"<tr><td><b>{a.get('deal_score', '–')}/10</b></td>"
            f"<td><a href='{e(it['url'])}'>{e(it['title'])}</a><br><small>{e(a.get('oppsummering', ''))}</small></td>"
            f"<td style='white-space:nowrap'>{kr(it['price'])}</td>"
            + (f"<td style='white-space:nowrap'>+{kr(a['fortjeneste_nok'])}</td></tr>" if "fortjeneste_nok" in a
               else f"<td style='white-space:nowrap'>{a.get('rabatt', 0):.0%} under median</td></tr>"))
    return ("<div style='font-family:sans-serif'><h2>Dagens andre gode funn</h2>"
            "<table cellpadding='6' style='border-collapse:collapse'>"
            "<tr><th>Score</th><th>Annonse</th><th>Pris</th><th>Fortjeneste</th></tr>"
            + "".join(rows) + "</table></div>")
