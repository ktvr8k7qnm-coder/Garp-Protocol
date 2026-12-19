# GARP v0.1 — Global AI Reliability Protocol
Draft, 2026-12-19. Independent proposal; no provider endorsement.

## Event exchange
UTF-8 JSON; UTC RFC 3339 timestamps; immutable event IDs; revisions append rather than overwrite. Separate provider-reported incidents from independently measured observations. Unknown is not healthy. Never infer root cause from temporal coincidence alone.

Required fields: schema_version, event_id, provider, source_url, observed_at, status, revision. Optional: started_at, ended_at, region, affected_services, evidence_type, upstream_dependencies.

## Risk measurement
Report active incidents, distinct affected providers, provider coverage, and observation freshness separately. For each UTC hour, report incident starts and observed provider-hours. Do not interpret incident counts as request failure rates. Correlation is not causation.

## Integrity
Canonicalize JSON using RFC 8785 before hashing in production. Publish daily Merkle roots with an independently verifiable timestamp or blockchain anchor. Anchoring proves commitment to bytes, not truth. No token required. Prototype does not implement anchoring.

## Routing
Expose risk signals to existing gateways. Never switch automatically solely on a public incident report; require live health checks, customer authorization, capacity, privacy and cost constraints.

## Governance
Public schema, versioned changes, public issue process, transparent methodology, portable data. Commercial services may charge for hosted feeds, analytics and SLA reporting. No claim of exclusive standard rights.

## Run
Open index.html in a browser for an offline demonstration. All sample data are synthetic. No live monitoring or blockchain deployment is included.
