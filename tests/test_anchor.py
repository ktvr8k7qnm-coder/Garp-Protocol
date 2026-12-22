import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts import anchor

class AnchorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        for name in anchor.FILES:
            (self.data / name).write_text("{}")
        self.latest = {"data_status":"partial","as_of":"2026-12-19T23:57:00Z","provider_coverage":{"total":5,"summary_available":1}}
        (self.data / "latest.json").write_text(json.dumps(self.latest))

    def test_immutable_manifest_and_unavailable_client(self):
        with patch.object(anchor.shutil, "which", return_value=None):
            anchor.publish(self.data)
            path = self.data / "anchors" / "2026-12-19.json"
            original = path.read_bytes()
            (self.data / "incidents.json").write_text("changed")
            anchor.publish(self.data)
            self.assertEqual(original,path.read_bytes())
            entry = json.loads((path.parent / "index.json").read_text())["records"][0]
            self.assertEqual(entry["status"], "client_unavailable")
            self.assertEqual(entry["manifest_sha256"], anchor.sha(path))

    def test_no_manifest_without_real_data(self):
        self.latest["data_status"] = "unavailable"
        (self.data / "latest.json").write_text(json.dumps(self.latest))
        with patch.object(anchor.shutil,"which",return_value=None):
            anchor.publish(self.data)
        self.assertEqual(json.loads((self.data/"anchors"/"index.json").read_text())["records"],[])

    def test_attestation_not_claimed_verified(self):
        path = self.data / "manifest.json"
        path.write_text("{}")
        Path(str(path)+".ots").write_bytes(b"mock")
        with patch.object(anchor,"run_ots",return_value=(True, anchor.sha(path)+" BitcoinBlockHeaderAttestation(123)")):
            self.assertEqual(anchor.inspect_proof(path),"attestation_available")
        with patch.object(anchor,"run_ots",return_value=(True, "BitcoinBlockHeaderAttestation(123)")):
            self.assertEqual(anchor.inspect_proof(path),"proof_unavailable")
