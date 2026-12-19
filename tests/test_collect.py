import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from scripts import collect as collector


def provider_result(provider_id, incidents=None, status="none", available=True):
    provider = collector.PROVIDERS[provider_id]
    incidents = incidents or []
    return {
        "name": provider["name"],
        "status_page_url": provider["base_url"].rsplit("/api/v2", 1)[0],
        "summary_available": available,
        "incidents_available": available,
        "status": status if available else None,
        "status_description": "All systems operational" if available else None,
        "components": [],
        "active_incident_count": sum(
            item["status"].lower() not in collector.INACTIVE_INCIDENT_STATUSES
            for item in incidents
        )
        if available
        else None,
        "availability": "available" if available else "unavailable",
        "errors": [] if available else ["API unavailable"],
        "incidents": incidents if available else [],
    }


def incident(provider_id="openai", status="investigating"):
    return {
        "schema_version": collector.SCHEMA_VERSION,
        "event_id": f"{provider_id}:external-123",
        "provider": provider_id,
        "provider_incident_id": "external-123",
        "source_url": "https://status.example.test/incidents/external-123",
        "title": "API latency",
        "status": status,
        "impact": "major",
        "started_at": "2026-12-19T10:00:00Z",
        "updated_at": "2026-12-19T10:05:00Z",
        "ended_at": None,
        "affected_services": ["API"],
        "evidence_type": "provider_report",
    }


class TimestampAndAPIParsingTests(unittest.TestCase):
    def test_normalizes_explicit_offsets_to_utc(self):
        self.assertEqual(
            collector.parse_timestamp("2026-12-19T13:00:00+02:00"),
            "2026-12-19T11:00:00Z",
        )
        with self.assertRaises(collector.APIDataError):
            collector.parse_timestamp("2026-12-19T13:00:00")

    def test_provider_incident_identifier_and_timestamps_are_preserved(self):
        payload = {
            "id": "provider-id",
            "name": "Latency",
            "status": "investigating",
            "created_at": "2026-12-19T13:00:00+02:00",
            "updated_at": "2026-12-19T14:00:00Z",
            "resolved_at": None,
            "components": [{"name": "API"}],
        }
        normalized = collector.normalize_incident(
            "openai", payload, "https://status.openai.com/api/v2/incidents.json"
        )
        self.assertEqual(normalized["event_id"], "openai:provider-id")
        self.assertEqual(normalized["started_at"], "2026-12-19T11:00:00Z")
        self.assertEqual(normalized["ended_at"], None)
        self.assertEqual(normalized["evidence_type"], "provider_report")

    def test_provider_uses_official_summary_and_incident_api_paths(self):
        summary = {
            "status": {"indicator": "none", "description": "All systems operational"},
            "components": [{"name": "API", "status": "operational"}],
        }
        incident_payload = {
            "incidents": [
                {
                    "id": "official-incident-id",
                    "name": "Elevated latency",
                    "status": "resolved",
                    "created_at": "2026-12-19T13:00:00Z",
                    "updated_at": "2026-12-19T13:05:00Z",
                    "resolved_at": "2026-12-19T13:06:00Z",
                    "impact": "minor",
                    "components": [{"name": "API"}],
                    "shortlink": "https://stspg.io/example",
                }
            ]
        }
        base_url = collector.PROVIDERS["openai"]["base_url"]
        with patch.object(
            collector, "fetch_json", side_effect=[summary, incident_payload]
        ) as fetch:
            result = collector.collect_provider("openai")
        self.assertEqual(
            [call.args[0] for call in fetch.call_args_list],
            [f"{base_url}/summary.json", f"{base_url}/incidents.json"],
        )
        self.assertEqual(result["status"], "none")
        self.assertEqual(result["availability"], "available")
        self.assertEqual(result["incidents"][0]["event_id"], "openai:official-incident-id")
        self.assertEqual(result["active_incident_count"], 0)

    def test_unavailable_summary_never_becomes_operational(self):
        with patch.object(
            collector,
            "fetch_json",
            side_effect=collector.urllib.error.URLError("offline"),
        ):
            result = collector.collect_provider("openai")
        self.assertEqual(result["availability"], "unavailable")
        self.assertIsNone(result["status"])
        self.assertTrue(result["errors"])


class HistoryAndRiskTests(unittest.TestCase):
    def test_collection_appends_hashed_revisions_only_when_provider_data_changes(self):
        event = incident()
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary)

            def fetch(_provider_id):
                return provider_result("openai", [event]) if _provider_id == "openai" else provider_result(_provider_id)

            with patch.object(collector, "collect_provider", side_effect=fetch):
                first = collector.collect(
                    data_dir, datetime(2026, 12, 19, 10, 10, tzinfo=timezone.utc)
                )
                second = collector.collect(
                    data_dir, datetime(2026, 12, 19, 10, 15, tzinfo=timezone.utc)
                )

            history = json.loads((data_dir / "incidents.json").read_text())
            observations = [
                json.loads(line)
                for line in (data_dir / "observations.jsonl").read_text().splitlines()
            ]
            self.assertEqual(len(history["records"]), 1)
            self.assertEqual(history["records"][0]["event_id"], "openai:external-123")
            self.assertEqual(history["records"][0]["revision"], 1)
            self.assertTrue(collector.verify_hash(history["records"][0]))
            self.assertEqual(len(observations), 10)
            self.assertTrue(all(collector.verify_hash(item) for item in observations))
            self.assertEqual(second["data_status"], "available")
            self.assertEqual(second["risk_level"], "elevated")
            self.assertEqual(first["as_of"], "2026-12-19T10:10:00Z")

    def test_changed_incident_is_appended_as_a_revision(self):
        records = []
        initial = incident()
        updated = {**initial, "status": "monitoring"}
        collector.append_incident_revisions(
            records, {"openai": {"incidents": [initial]}}, "2026-12-19T10:10:00Z"
        )
        collector.append_incident_revisions(
            records, {"openai": {"incidents": [updated]}}, "2026-12-19T10:15:00Z"
        )
        self.assertEqual([item["revision"] for item in records], [1, 2])
        self.assertTrue(all(collector.verify_hash(item) for item in records))

    def test_corrupted_history_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "incidents.json"
            record = collector.add_hash({"event_id": "openai:1", "revision": 1})
            record["revision"] = 2
            path.write_text(json.dumps({"records": [record]}))
            with self.assertRaisesRegex(ValueError, "integrity check failed"):
                collector.load_incident_history(path)

    def test_missing_data_is_unknown_not_healthy(self):
        data = {
            provider_id: provider_result(provider_id, available=False)
            for provider_id in collector.PROVIDERS
        }
        latest, feed, _ = collector.make_outputs(
            data,
            [],
            [],
            "2026-12-19T10:10:00Z",
            datetime(2026, 12, 19, 10, 10, tzinfo=timezone.utc),
        )
        self.assertEqual(latest["data_status"], "unavailable")
        self.assertEqual(latest["risk_level"], "unknown")
        self.assertEqual(feed["risk_level"], "unknown")

    def test_cross_provider_overlap_is_reported_without_claiming_causation(self):
        event_a = incident("openai")
        event_b = incident("anthropic")
        provider_data = {
            provider_id: provider_result(
                provider_id,
                [event_a] if provider_id == "openai" else (
                    [event_b] if provider_id == "anthropic" else []
                ),
            )
            for provider_id in collector.PROVIDERS
        }
        latest, _, _ = collector.make_outputs(
            provider_data,
            [],
            [],
            "2026-12-19T10:10:00Z",
            datetime(2026, 12, 19, 10, 10, tzinfo=timezone.utc),
        )
        self.assertEqual(len(latest["correlation_signals"]), 1)
        self.assertFalse(latest["correlation_signals"][0]["causality_claimed"])
        self.assertEqual(
            latest["correlation_signals"][0]["provider_ids"], ["anthropic", "openai"]
        )


if __name__ == "__main__":
    unittest.main()
