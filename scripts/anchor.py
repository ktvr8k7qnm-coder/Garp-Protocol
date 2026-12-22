#!/usr/bin/env python3
"""Publish daily immutable archive commitments and OpenTimestamps proofs."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

FILES = ("incidents.json", "observations.jsonl", "latest.json", "risk-feed.json")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}\.json\Z")

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)

def make_manifest(data, anchor_dir):
    latest = json.loads((data / "latest.json").read_text(encoding="utf-8"))
    if latest.get("data_status") not in {"available", "partial"}:
        return
    observed = latest.get("as_of")
    if not observed:
        return
    # Only create one immutable commitment per UTC day, following a real collection.
    date = datetime.fromisoformat(observed.replace("Z", "+00:00")).astimezone(timezone.utc).date()
    path = anchor_dir / f"{date}.json"
    if path.exists():
        return
    write_json(path, {"schema_version": "1.0", "observed_at": observed,
                      "data_status": latest["data_status"], "coverage": latest["provider_coverage"],
                      "algorithm": "SHA-256", "files": {name: sha(data / name) for name in FILES}})

def run_ots(*args):
    try:
        result = subprocess.run(["ots", *map(str,args)], text=True, capture_output=True, timeout=50)
        return result.returncode == 0, result.stdout + result.stderr
    except (OSError, subprocess.TimeoutExpired):
        return False, ""

def inspect_proof(path):
    proof = Path(str(path) + ".ots")
    if not proof.exists():
        return "not_submitted"
    ok, output = run_ots("info", proof)
    if not ok or sha(path) not in output:
        return "proof_unavailable"
    if re.search(r"BitcoinBlockHeaderAttestation\(\d+\)", output):
        # A parsed attestation is not a cryptographically verified Bitcoin block.
        return "attestation_available"
    if "PendingAttestation" in output:
        return "pending"
    return "proof_unavailable"

def publish(data):
    anchor_dir = data / "anchors"
    anchor_dir.mkdir(parents=True, exist_ok=True)
    make_manifest(data, anchor_dir)
    manifests = sorted((p for p in anchor_dir.glob("*.json") if DATE.fullmatch(p.name)), reverse=True)
    client = bool(shutil.which("ots"))
    records = []
    # Limit remote operations so timestamping cannot monopolize regular collection.
    remote_budget = 2
    for path in manifests:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        proof = Path(str(path) + ".ots")
        state = inspect_proof(path) if client else "client_unavailable"
        if client and remote_budget and state in {"not_submitted", "pending"}:
            if state == "not_submitted":
                run_ots("stamp", path)
            else:
                run_ots("upgrade", proof)
            remote_budget -= 1
            state = inspect_proof(path)
        records.append({"manifest": path.name, "manifest_sha256": sha(path),
                        "observed_at": manifest["observed_at"], "status": state,
                        "proof": proof.name if proof.exists() else None})
    write_json(anchor_dir / "index.json", {"schema_version":"1.0",
               "network":"Bitcoin via OpenTimestamps", "checked_at":datetime.now(timezone.utc).isoformat(),
               "verification":"independent Bitcoin node verification required",
               "client_available":client, "records":records})
    print(f"GARP timestamp registry: {len(records)} snapshot(s); client available: {client}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("site/data"))
    publish(parser.parse_args().data_dir)
