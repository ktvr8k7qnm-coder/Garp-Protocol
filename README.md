# GARP — Global AI Reliability Protocol

GARP collects provider-reported incident and component status from the official public status APIs for OpenAI, Anthropic, Groq, Hugging Face, and Cloudflare. It publishes a static dashboard and machine-readable advisory feed through GitHub Pages. GARP is an independent project and is not endorsed by these providers.

## What it reports

- Provider status and API availability are reported separately. A failed or partial fetch is **unavailable**, never operational.
- Incident timestamps are normalized to UTC. Each provider incident keeps its upstream identifier as a stable `event_id`; changed provider data is appended as a new revision.
- The incident archive and five-minute provider observations are retained in `site/data/`. Each record contains a SHA-256 hash over its canonical JSON fields. Hashes detect byte changes; they do not prove a provider claim, and do not themselves provide an external timestamp. Daily archive commitments and OpenTimestamps proofs are published separately in `site/data/anchors/`.
- Hourly incident-start density, 24-hour and 7-day observation trends, and potential cross-provider temporal correlation signals are derived only from collected API responses. Concurrent reports indicate overlap, not a shared cause.
- Risk is advisory and provider-reported. It is not a request success rate or a substitute for live health checks; routing systems must make their own decisions.

No sample or synthetic monitoring data is included. Before the first successful collection, the feed explicitly reports `data_status: unavailable` and `risk_level: unknown`.

## Run locally

Requires Python 3.9+ and the standard library for collection. The optional blockchain timestamp client requires Python 3.11+.

```sh
python -m unittest discover -s tests -v
python scripts/collect.py --data-dir site/data
python -m http.server 8000 --directory site
```

Open `http://localhost:8000`. A collection requires network access to the official status APIs. If a provider API cannot be reached, its unavailable state and the collection error are recorded rather than replaced with a healthy status.

## Automation and deployment

`.github/workflows/garp.yml` runs collection every five minutes and after changes to `main`. It appends observations and incident revisions, then publishes `site/` using GitHub Pages Actions. The repository must allow GitHub Actions to write contents and deploy Pages; the workflow grants only the required job permissions. Public GitHub repositories and GitHub Pages are used without paid services or API credentials. The workflow submits daily archive SHA-256 manifests to OpenTimestamps public calendars. It never uses a wallet or private key. Calendar availability and GitHub scheduling are best effort, not an SLA.

## Blockchain timestamp evidence

Each UTC day with real provider data, the workflow writes a single immutable JSON manifest with byte-level SHA-256 digests for the collected incident archive, observations, latest data and advisory feed. The original files remain in repository history. Only a digest commitment is timestamped. `index.json` reports pending, available attestation, or unavailable states; neither a pending receipt nor a parsed attestation is called verified.

To independently check a downloaded manifest and its `.ots` proof, use `ots verify <manifest>.json.ots` with a synchronized Bitcoin Core node. Calendar responses are not an SLA or proof of provider-report accuracy. `integrity.anchored` in the live feed remains false because the daily proof covers a historical snapshot, not every current observation.

Run `python -m pip install opentimestamps-client==0.8.0` and `python scripts/anchor.py --data-dir site/data` to submit or upgrade proofs locally.

The public risk feed is `risk-feed.json`; the append-only incident archive is `data/incidents.json`. Data schemas are versioned with `schema_version`. API sources:

- OpenAI: `https://status.openai.com/api/v2/`
- Anthropic: `https://status.anthropic.com/api/v2/`
- Groq: `https://status.groq.com/api/v2/`
- Hugging Face: `https://status.huggingface.co/api/v2/`
- Cloudflare: `https://www.cloudflarestatus.com/api/v2/`
