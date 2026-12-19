#!/usr/bin/env python3
"""Collect and normalize provider-reported status data for the GARP dashboard."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import urllib.error
from urllib.parse import urlparse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


PROVIDERS = {
    "openai": {
        "name": "OpenAI",
        "base_url": "https://status.openai.com/api/v2",
    },
    "anthropic": {
        "name": "Anthropic",
        "base_url": "https://status.anthropic.com/api/v2",
    },
    "groq": {
        "name": "Groq",
        "base_url": "https://status.groq.com/api/v2",
    },
    "huggingface": {
        "name": "Hugging Face",
        "base_url": "https://status.huggingface.co/api/v2",
    },
    "cloudflare": {
        "name": "Cloudflare",
        "base_url": "https://www.cloudflarestatus.com/api/v2",
    },
}
STATUS_INDICATORS = {"none", "minor", "major", "critical", "maintenance"}
INACTIVE_INCIDENT_STATUSES = {"resolved", "completed", "closed", "postmortem"}
SCHEMA_VERSION = "1.0"
USER_AGENT = "GARP-status-collector/1.0"


class APIDataError(ValueError):
    """Raised when an official status API response has an invalid shape."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def format_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def parse_timestamp(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise APIDataError("timestamp is not a string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise APIDataError(f"invalid timestamp {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise APIDataError(f"timestamp has no UTC offset: {value!r}")
    return format_utc(parsed)


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def add_hash(record: dict[str, Any]) -> dict[str, Any]:
    result = dict(record)
    result["sha256"] = hashlib.sha256(canonical_json(result)).hexdigest()
    return result


def verify_hash(record: dict[str, Any]) -> bool:
    expected = record.get("sha256")
    payload = {key: value for key, value in record.items() if key != "sha256"}
    return isinstance(expected, str) and hashlib.sha256(
        canonical_json(payload)
    ).hexdigest() == expected


def fetch_json(url: str) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise APIDataError("response root is not a JSON object")
    return payload


def normalize_incident(
    provider_id: str, incident: dict[str, Any], incidents_url: str
) -> dict[str, Any]:
    upstream_id = incident.get("id")
    if not isinstance(upstream_id, (str, int)) or not str(upstream_id):
        raise APIDataError("incident has no provider incident ID")

    components = incident.get("components", [])
    if not isinstance(components, list):
        raise APIDataError(f"incident {upstream_id} components is not a list")
    component_names = [
        item["name"]
        for item in components
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]

    status = incident.get("status")
    shortlink = incident.get("shortlink")
    if not isinstance(shortlink, str) or urlparse(shortlink).scheme != "https":
        shortlink = incidents_url
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": f"{provider_id}:{upstream_id}",
        "provider": provider_id,
        "provider_incident_id": str(upstream_id),
        "source_url": shortlink,
        "title": incident.get("name") if isinstance(incident.get("name"), str) else None,
        "status": status if isinstance(status, str) else "unknown",
        "impact": incident.get("impact")
        if isinstance(incident.get("impact"), str)
        else None,
        "started_at": parse_timestamp(incident.get("created_at")),
        "updated_at": parse_timestamp(incident.get("updated_at")),
        "ended_at": parse_timestamp(incident.get("resolved_at")),
        "affected_services": component_names,
        "evidence_type": "provider_report",
    }


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def load_incident_history(path: Path) -> list[dict[str, Any]]:
    data = load_json(path, {"schema_version": SCHEMA_VERSION, "records": []})
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        raise ValueError(f"Invalid incident history format: {path}")
    records = data["records"]
    for record in records:
        if not isinstance(record, dict) or not verify_hash(record):
            raise ValueError(f"Incident record integrity check failed: {path}")
    return records


def load_observations(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records = []
    with path.open(encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Invalid observation JSON at {path}:{line_number}"
                ) from exc
            if not isinstance(record, dict) or not verify_hash(record):
                raise ValueError(
                    f"Observation record integrity check failed at {path}:{line_number}"
                )
            records.append(record)
    return records


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    atomic_write(path, content)


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            file.write(content)
        os.replace(temporary_path, path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def collect_provider(provider_id: str) -> dict[str, Any]:
    provider = PROVIDERS[provider_id]
    base_url = provider["base_url"]
    summary_url = f"{base_url}/summary.json"
    incidents_url = f"{base_url}/incidents.json"
    result: dict[str, Any] = {
        "name": provider["name"],
        "status_page_url": base_url.rsplit("/api/v2", 1)[0],
        "summary_available": False,
        "incidents_available": False,
        "status": None,
        "status_description": None,
        "components": [],
        "active_incident_count": None,
        "errors": [],
    }

    try:
        summary = fetch_json(summary_url)
        status_data = summary.get("status")
        if not isinstance(status_data, dict):
            raise APIDataError("summary response has no status object")
        result["summary_available"] = True
        indicator = status_data.get("indicator")
        if isinstance(indicator, str) and indicator in STATUS_INDICATORS:
            result["status"] = indicator
        else:
            result["errors"].append("Summary status indicator is missing or unknown.")
        description = status_data.get("description")
        if isinstance(description, str):
            result["status_description"] = description
        components = summary.get("components", [])
        if isinstance(components, list):
            result["components"] = [
                {"name": component.get("name"), "status": component.get("status")}
                for component in components
                if isinstance(component, dict)
                and isinstance(component.get("name"), str)
                and isinstance(component.get("status"), str)
            ]
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, APIDataError) as exc:
        result["errors"].append(f"Summary API unavailable: {exc}")

    try:
        incidents_response = fetch_json(incidents_url)
        incidents = incidents_response.get("incidents")
        if not isinstance(incidents, list):
            raise APIDataError("incident response has no incidents list")
        result["incidents_available"] = True
        result["active_incident_count"] = 0
        normalized = []
        for incident in incidents:
            if not isinstance(incident, dict):
                result["errors"].append("Ignored a non-object incident.")
                result["incidents_available"] = False
                continue
            try:
                item = normalize_incident(provider_id, incident, incidents_url)
            except APIDataError as exc:
                result["errors"].append(f"Ignored malformed incident: {exc}")
                result["incidents_available"] = False
                continue
            normalized.append(item)
            if item["status"].lower() not in INACTIVE_INCIDENT_STATUSES:
                result["active_incident_count"] += 1
        result["incidents"] = normalized
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, APIDataError) as exc:
        result["errors"].append(f"Incident API unavailable: {exc}")
        result["incidents"] = []

    if result["summary_available"] and result["incidents_available"]:
        result["availability"] = "available"
    elif result["summary_available"] or result["incidents_available"]:
        result["availability"] = "partial"
    else:
        result["availability"] = "unavailable"
    return result


def latest_revisions(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for record in records:
        current = latest.get(record["event_id"])
        if current is None or record["revision"] > current["revision"]:
            latest[record["event_id"]] = record
    return latest


def same_provider_revision(
    previous: dict[str, Any], current: dict[str, Any]
) -> bool:
    ignored = {"sha256", "revision", "observed_at"}
    return {key: value for key, value in previous.items() if key not in ignored} == {
        key: value for key, value in current.items() if key not in ignored
    }


def append_incident_revisions(
    records: list[dict[str, Any]],
    provider_data: dict[str, dict[str, Any]],
    observed_at: str,
) -> None:
    latest = latest_revisions(records)
    for provider_id, provider in provider_data.items():
        for incident in provider.get("incidents", []):
            previous = latest.get(incident["event_id"])
            if previous and same_provider_revision(previous, incident):
                continue
            revision = (previous["revision"] + 1) if previous else 1
            record = {
                **incident,
                "revision": revision,
                "observed_at": observed_at,
            }
            hashed = add_hash(record)
            records.append(hashed)
            latest[incident["event_id"]] = hashed


def build_observations(
    provider_data: dict[str, dict[str, Any]], observed_at: str
) -> list[dict[str, Any]]:
    observations = []
    for provider_id, provider in provider_data.items():
        observations.append(
            add_hash(
                {
                    "schema_version": SCHEMA_VERSION,
                    "provider": provider_id,
                    "observed_at": observed_at,
                    "availability": provider["availability"],
                    "summary_available": provider["summary_available"],
                    "incidents_available": provider["incidents_available"],
                    "status": provider["status"],
                    "active_incident_count": provider["active_incident_count"],
                }
            )
        )
    return observations


def _bin_start(timestamp: datetime, interval: str) -> datetime:
    timestamp = timestamp.astimezone(timezone.utc)
    if interval == "hour":
        return timestamp.replace(minute=0, second=0, microsecond=0)
    return timestamp.replace(hour=0, minute=0, second=0, microsecond=0)


def _aggregate_trend(
    observations: list[dict[str, Any]],
    current_time: datetime,
    interval: str,
    periods: int,
) -> list[dict[str, Any]]:
    delta = timedelta(hours=1) if interval == "hour" else timedelta(days=1)
    start = _bin_start(current_time, interval) - delta * (periods - 1)
    bins: dict[datetime, list[dict[str, Any]]] = defaultdict(list)
    for observation in observations:
        try:
            timestamp = datetime.fromisoformat(
                observation["observed_at"].replace("Z", "+00:00")
            )
        except (KeyError, AttributeError, ValueError):
            continue
        bucket = _bin_start(timestamp, interval)
        if start <= bucket <= _bin_start(current_time, interval):
            bins[bucket].append(observation)

    trend = []
    for index in range(periods):
        bucket = start + delta * index
        samples = bins.get(bucket, [])
        incident_values = [
            item["active_incident_count"]
            for item in samples
            if item.get("incidents_available")
            and isinstance(item.get("active_incident_count"), (int, float))
        ]
        available = sum(
            1
            for item in samples
            if item.get("summary_available") and item.get("incidents_available")
        )
        total = len(samples)
        trend.append(
            {
                "period_start": format_utc(bucket),
                "average_active_incidents": (
                    round(sum(incident_values) / len(incident_values), 2)
                    if incident_values
                    else None
                ),
                "coverage_percent": round(100 * available / total, 1)
                if total
                else None,
                "provider_observations": total,
            }
        )
    return trend


def build_heatmap(
    records: list[dict[str, Any]], current_time: datetime, hours: int = 168
) -> list[dict[str, Any]]:
    end = _bin_start(current_time, "hour")
    start = end - timedelta(hours=hours - 1)
    counts: dict[datetime, set[str]] = defaultdict(set)
    latest = latest_revisions(records)
    for event_id, record in latest.items():
        started_at = record.get("started_at")
        if not started_at:
            continue
        try:
            timestamp = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            continue
        bucket = _bin_start(timestamp, "hour")
        if start <= bucket <= end:
            counts[bucket].add(event_id)
    return [
        {
            "period_start": format_utc(start + timedelta(hours=index)),
            "incident_starts": len(counts.get(start + timedelta(hours=index), set())),
        }
        for index in range(hours)
    ]


def assess_risk(
    provider_data: dict[str, dict[str, Any]],
    active_incidents: list[dict[str, Any]],
) -> str:
    indicators = [item["status"] for item in provider_data.values() if item["status"]]
    if "critical" in indicators:
        return "critical"
    if any(item in {"minor", "major", "maintenance"} for item in indicators):
        return "elevated"
    if active_incidents:
        return "elevated"
    complete = all(
        item["summary_available"]
        and item["incidents_available"]
        and item["status"] == "none"
        for item in provider_data.values()
    )
    return "reported_operational" if complete else "unknown"


def make_outputs(
    provider_data: dict[str, dict[str, Any]],
    incident_records: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    observed_at: str,
    current_time: datetime,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    active_incidents = [
        incident
        for provider in provider_data.values()
        for incident in provider.get("incidents", [])
        if incident["status"].lower() not in INACTIVE_INCIDENT_STATUSES
    ]
    active_providers = sorted({incident["provider"] for incident in active_incidents})
    correlation_signals = (
        [
            {
                "observed_at": observed_at,
                "provider_ids": active_providers,
                "incident_ids": sorted(
                    incident["event_id"] for incident in active_incidents
                ),
                "classification": "cross_provider_temporal_overlap",
                "causality_claimed": False,
            }
        ]
        if len(active_providers) > 1
        else []
    )
    summary_coverage = sum(
        1 for item in provider_data.values() if item["summary_available"]
    )
    incidents_coverage = sum(
        1 for item in provider_data.values() if item["incidents_available"]
    )
    any_available = summary_coverage + incidents_coverage > 0
    all_available = summary_coverage == len(PROVIDERS) and incidents_coverage == len(
        PROVIDERS
    )
    provider_status = {
        key: {
            field: value
            for field, value in provider.items()
            if field not in {"incidents", "errors"}
        }
        | {"errors": provider["errors"]}
        for key, provider in provider_data.items()
    }
    latest = {
        "schema_version": SCHEMA_VERSION,
        "as_of": observed_at,
        "data_status": "available" if all_available else (
            "partial" if any_available else "unavailable"
        ),
        "provider_coverage": {
            "total": len(PROVIDERS),
            "summary_available": summary_coverage,
            "incident_feeds_available": incidents_coverage,
        },
        "risk_level": assess_risk(provider_data, active_incidents),
        "providers": provider_status,
        "active_incidents": active_incidents,
        "correlation_signals": correlation_signals,
        "hourly_incident_density": build_heatmap(
            incident_records, current_time
        ),
        "trends": {
            "24_hours": _aggregate_trend(observations, current_time, "hour", 24),
            "7_days": _aggregate_trend(observations, current_time, "day", 7),
        },
        "integrity": {
            "algorithm": "SHA-256",
            "incident_records": len(incident_records),
            "observation_records": len(observations),
            "canonicalization": "UTF-8 JSON with sorted keys and compact separators",
            "anchored": False,
        },
    }
    feed = {
        "schema_version": SCHEMA_VERSION,
        "as_of": observed_at,
        "data_status": latest["data_status"],
        "risk_level": latest["risk_level"],
        "routing_advice": "advisory_only; validate with live health checks",
        "provider_coverage": latest["provider_coverage"],
        "providers": provider_status,
        "active_incidents": active_incidents,
        "correlation_signals": correlation_signals,
        "integrity": latest["integrity"],
    }
    history = {
        "schema_version": SCHEMA_VERSION,
        "records": sorted(
            incident_records,
            key=lambda item: (
                item.get("observed_at", ""),
                item.get("event_id", ""),
                item.get("revision", 0),
            ),
        ),
    }
    return latest, feed, history


def collect(data_dir: Path, now: datetime | None = None) -> dict[str, Any]:
    history_path = data_dir / "incidents.json"
    observations_path = data_dir / "observations.jsonl"
    records = load_incident_history(history_path)
    observations = load_observations(observations_path)

    provider_data = {
        provider_id: collect_provider(provider_id) for provider_id in PROVIDERS
    }
    current_time = (now or utc_now()).astimezone(timezone.utc).replace(microsecond=0)
    observed_at = format_utc(current_time)
    append_incident_revisions(records, provider_data, observed_at)
    observations.extend(build_observations(provider_data, observed_at))

    latest, feed, history = make_outputs(
        provider_data, records, observations, observed_at, current_time
    )
    write_json(history_path, history)
    write_json(data_dir / "latest.json", latest)
    write_json(data_dir / "risk-feed.json", feed)
    atomic_write(
        observations_path,
        "".join(
            json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n"
            for item in observations
        ),
    )
    return latest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("site/data"),
        help="directory for generated status data (default: site/data)",
    )
    arguments = parser.parse_args()
    result = collect(arguments.data_dir)
    print(
        f"GARP collection complete: {result['data_status']} data, "
        f"{result['provider_coverage']['summary_available']}/{len(PROVIDERS)} "
        "summary APIs available."
    )
    for provider_id, provider in result["providers"].items():
        if provider["errors"]:
            print(f"{provider_id}: " + " ".join(provider["errors"]))


if __name__ == "__main__":
    main()
