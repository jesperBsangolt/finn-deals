"""Claude vurderer kandidatene: modell, tilstand, feil, verdi og potensiell fortjeneste."""
from __future__ import annotations

import json
import logging

import anthropic

from .finn import Listing
from .scoring import Candidate

log = logging.getLogger(__name__)

SCHEMA = {
    "type": "object",
    "properties": {
        "produkt": {"type": "string", "description": "Presis modell, f.eks. 'iPhone 13 Pro 256 GB' eller 'Trek Fuel EX 8 2021 str L'"},
        "tilstand": {"type": "string", "enum": ["ny", "som ny", "pent brukt", "brukt", "slitt", "defekt", "til deler", "ukjent"]},
        "feil": {"type": "array", "items": {"type": "string"}},
        "reparasjon": {"type": "string", "description": "Hva som må fikses og hvor vanskelig, eller tom streng"},
        "reparasjonskost_nok": {"type": "integer", "description": "Anslått kost for deler/reparasjon gjort selv"},
        "markedsverdi_nok": {"type": "integer", "description": "Typisk salgspris brukt i Norge i god stand"},
        "fortjeneste_nok": {"type": "integer", "description": "markedsverdi - pris - reparasjonskost, realistisk"},
        "deal_score": {"type": "integer", "description": "0-10, hvor god handel dette er for en som kan reparere"},
        "faresignaler": {"type": "array", "items": {"type": "string"}, "description": "Svindeltegn, iCloud-lås, stjålet, uklart, osv."},
        "oppsummering": {"type": "string", "description": "1-2 setninger på norsk"},
    },
    "required": ["produkt", "tilstand", "feil", "reparasjon", "reparasjonskost_nok", "markedsverdi_nok",
                 "fortjeneste_nok", "deal_score", "faresignaler", "oppsummering"],
    "additionalProperties": False,
}

SYSTEM = """Du vurderer bruktannonser fra Finn.no for en kjøper som vil finne gode kjøp innen elektronikk og sykler, \
og som kan gjøre enklere reparasjoner selv (skjermbytte, batteri, rengjøring, service på sykkel). \
Vær nøktern og konkret. Bruk norske bruktpriser i NOK. Hvis annonsen mangler informasjon, si det og trekk ned. \
Varsle om faresignaler: for lav pris uten forklaring, aktiveringslås/iCloud/MDM, «kun Vipps forskudd», stjålet gods, \
uklare bilder, kopiprodukter. deal_score 8-10 betyr at du selv ville tatt kontakt med selger med en gang."""


def analyze(client: anthropic.Anthropic, model: str, l: Listing, cand: Candidate, max_images: int = 3) -> dict | None:
    ref_txt = (f"Referanse fra lignende annonser i samme søk: median {cand.reference} kr ({cand.samples} annonser). "
               if cand.reference else "Ingen prisreferanse ennå. ")
    text = (f"Søk: {l.search}\nTittel: {l.title}\nPris: {l.price} kr\nSted: {l.location or 'ukjent'}\n"
            f"{ref_txt}\nGrunn til at den ble plukket ut: {cand.reason}\n\nBeskrivelse:\n{l.description or '(ikke tilgjengelig)'}")
    content = [{"type": "image", "source": {"type": "url", "url": u}} for u in (l.images or [])[:max_images]]
    content.append({"type": "text", "text": text})
    try:
        resp = client.beta.messages.create(
            model=model,
            max_tokens=4000,
            system=SYSTEM,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.BadRequestError as e:
        if content and content[0].get("type") == "image" and "image" in str(e).lower():
            log.warning("Bildefeil, prøver uten bilder")
            l.images = []
            return analyze(client, model, l, cand, max_images=0)
        log.error("Claude avviste forespørselen: %s", type(e).__name__)
        return None
    except anthropic.APIError as e:
        log.error("Claude-feil: %s", type(e).__name__)
        return None
    if resp.stop_reason == "refusal":
        log.warning("Claude avslo å vurdere en annonse")
        return None
    txt = next((b.text for b in resp.content if b.type == "text"), None)
    if not txt:
        return None
    try:
        return json.loads(txt)
    except ValueError:
        log.error("Ugyldig JSON fra Claude")
        return None
