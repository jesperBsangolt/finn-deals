# Deal-finner for Finn.no

Finner gode kjøp på Finn Torget innen elektronikk og sykler, og sender push-varsel til mobilen via ntfy-appen, uten å bombardere deg.
Kjører i skyen (GitHub Actions), så PC-en din kan være av.

## Slik virker den

1. **Henter rolig**: hvert 15. minutt (07–23) hentes første side av noen av søkene i `config.yaml`, nyeste først. Ingen innlogging.
2. **Bygger prisreferanse**: alle annonser lagres, og for hvert søk regnes en robust median over siste 30 dager
   (tilbehør, «1 kr»-annonser og defekte varer holdes utenfor).
3. **Plukker kandidater gratis**: nye annonser som ligger minst 25 % under medianen, defekte varer minst 45 % under,
   eller alt nytt i «ai»-søk (sykler og «defekt»-søket, der prisene spriker for mye for en median).
4. **Claude vurderer**: for kandidatene hentes beskrivelse og bilder, og Claude anslår modell, tilstand, feil,
   reparasjonskost, markedsverdi, fortjeneste, faresignaler og en score 0–10.
5. **Varsler, uten masse støy**:
   - **Push med en gang** bare for toppfunn: score ≥ 8 og fortjeneste ≥ 1000 kr, og aldri mer enn 5 per dag.
     Trykk på varselet for å åpne annonsen.
   - **Én samlet melding kl. 20** med de andre gode funnene (score 7, eller toppfunn utover dagens tak).
   - Alt dette kan justeres i `config.yaml`, også å slå av oppsummeringen.

Første gang et søk kjøres samles bare prisgrunnlag (inntil 3 sider), så det kommer ingen varsler fra det søket før neste runde.

**Skånsom henting**: hver kjøring henter bare 5 av søkene (på rundgang), med 6–14 sekunders pause mellom
forespørsler, og ingenting hentes mellom kl. 23 og 07.

**Hvis Finn sperrer** (svar 403/429): kjøringen stopper, du får én melding, og den venter 3 timer
(eller så lenge Finn ber om). Kommer en ny sperre, dobles pausen, opptil 12 timer. Midlertidige serverfeil (5xx)
gir ett nytt forsøk og ellers bare at søket hoppes over den runden. Den prøver aldri å omgå sperrer.

## Oppsett (ca. 15 minutter)

### 1. Push-varsler (ntfy)
1. Installer appen **ntfy** på mobilen (gratis, finnes i App Store og Google Play).
2. Finn på et langt, tilfeldig emnenavn, f.eks. `finn-deals-k7q2x9vb4m`. Navnet fungerer som et passord:
   alle som kjenner det kan lese varslene, så ikke bruk noe som er lett å gjette, og ikke del det.
3. I appen: trykk **+**, skriv inn emnenavnet og abonner.
4. Valgfritt: vil du heller ha den daglige oppsummeringen på e-post, sett `digest_via: email` i `config.yaml`
   og legg inn `EMAIL_FROM`, `EMAIL_APP_PASSWORD` (Gmail-app-passord fra https://myaccount.google.com/apppasswords)
   og eventuelt `EMAIL_TO` som secrets.

### 2. Anthropic API-nøkkel (valgfritt)
Uten nøkkel kjører verktøyet på **bare prisstatistikk**: push når noe ligger minst 40 % under medianen
(defekte varer 60 %), resten i den daglige oppsummeringen. Sykkel- og «defekt»-søkene gir lite uten AI,
fordi prisene spriker for mye.

Vil du ha AI-vurdering senere: lag en nøkkel på https://console.anthropic.com (krever kreditt),
sett en månedsgrense under Billing, og legg den inn som secret `ANTHROPIC_API_KEY`. Da slås AI på automatisk.

### 3. GitHub
1. Legg koden i et repo (se «Kostnad» om offentlig eller privat).
2. Repo → Settings → Secrets and variables → Actions → *New repository secret*:
   - `ANTHROPIC_API_KEY` (valgfri, se over)
   - `NTFY_TOPIC` (emnenavnet fra steg 1)
3. Actions-fanen → «Finn deal-finner» → *Run workflow* for å teste med en gang.

## Tilpasse

**Område (hvor du bor)** settes som secret, så det ikke blir synlig i det offentlige repoet:
Settings → Secrets and variables → Actions → *New repository secret*, navn `HJEM`,
verdi `breddegrad,lengdegrad,km`, f.eks. `59.91,10.75,50`. Koordinatene finner du ved å høyreklikke
på stedet i Google Maps. Uten `HJEM` får du varsler fra hele landet.

Resten styres i `config.yaml`. Du kan redigere den rett på GitHub (blyant-ikonet), også fra mobilen:
- **Søk**: søk på finn.no i nettleseren, sett filtre (pris, område, kategori), og lim inn URL-en. Ett søk per modell gir best median.
- `must_contain` / `exclude_words`: ord som må finnes / ikke må finnes i tittelen.
- `discount`, `min_score`, `min_profit`: hvor streng den skal være.
- `max_analyses_per_run` / `max_analyses_per_day`: kostnadstak for Claude.

## Kostnad
- GitHub Actions: **offentlig repo** har ubegrensede gratis minutter, så hvert 15. minutt er gratis.
  Hemmelighetene (nøkler) og databasen er ikke synlige for andre, bare koden og søkelisten.
  Kjøreloggene i et offentlig repo er synlige, så programmet skriver aldri annonser eller funn til loggen,
  bare antall (f.eks. «12 nye, 1 push»). Funnene kommer kun til deg.
  **Privat repo** har 2000 gratis minutter/mnd. En kjøring tar 2–3 minutter, så da må cron i
  `.github/workflows/finn-deals.yml` settes til én gang i timen (`0 6-21 * * *`) for å holde seg gratis.
- Claude (`claude-opus-5-5`): ca. 0,3 kr per vurdering. Med taket på 40 per dag blir det maks ca. 350 kr/mnd,
  typisk mye mindre. Vil du ned i pris kan `model` settes til `claude-haiku-5-5` (rundt 40 ganger billigere, men mindre treffsikker).

## Kjøre lokalt
```bash
pip install -r requirements.txt
python -m finn_deals.main --dry-run      # ingen Claude, ingen push, bare utskrift
python -m pytest -q
```

## Om vilkår
Finns brukervilkår forbyr automatisert innsamling. Dette verktøyet er laget for personlig bruk med lav frekvens,
deler ingen data videre og respekterer sperrer. Du bruker det på eget ansvar.
