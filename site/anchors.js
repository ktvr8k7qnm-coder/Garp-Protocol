const anchorLabels = {
  not_submitted: ["Not submitted", "No calendar receipt is available yet."],
  pending: ["Awaiting Bitcoin attestation", "The timestamp calendar has returned a pending receipt. Blockchain verification is not yet available."],
  attestation_available: ["Bitcoin attestation available", "A Bitcoin attestation is present in the proof. Independent verification is required."],
  proof_unavailable: ["Proof could not be inspected", "The proof cannot currently be parsed or matched to the manifest."],
  client_unavailable: ["Timestamp client unavailable", "The timestamping client is unavailable; no new blockchain status can be confirmed."]
};
async function loadAnchorRegistry() {
  const status = document.getElementById("anchor-status");
  const detail = document.getElementById("anchor-detail");
  const date = document.getElementById("anchor-date");
  const links = document.getElementById("anchor-links");
  links.replaceChildren();
  try {
    const res = await fetch("./data/anchors/index.json", {cache:"no-store"});
    if (!res.ok) throw new Error("Registry not available");
    const registry = await res.json();
    const record = registry.records?.[0];
    if (!record) {
      status.textContent = "No timestamp snapshot yet";
      detail.textContent = "Awaiting the first available provider collection.";
      date.textContent = "Not available";
      return;
    }
    const message = anchorLabels[record.status] || ["Status unknown","No independently verified status."];
    status.textContent = message[0];
    detail.textContent = message[1];
    const observed = new Date(record.observed_at);
    date.textContent = Number.isNaN(observed.getTime()) ? "Not available" : observed.toISOString().replace("T"," ").replace(".000Z"," UTC");
    for (const [name,label,pattern] of [
      [record.manifest,"Download snapshot manifest",/^\d{4}-\d{2}-\d{2}\.json$/],
      [record.proof,"Download OpenTimestamps proof",/^\d{4}-\d{2}-\d{2}\.json\.ots$/]
    ]) {
      if (typeof name !== "string" || !pattern.test(name)) continue;
      const link = document.createElement("a");
      link.href = "./data/anchors/" + name;
      link.textContent = label;
      link.download = name;
      links.append(link);
    }
    const how = document.createElement("a");
    how.href = "https://opentimestamps.org/";
    how.textContent = "Independent verification ↗";
    how.target = "_blank"; how.rel = "noopener noreferrer";
    links.append(how);
  } catch {
    status.textContent = "Timestamp registry unavailable";
    detail.textContent = "Blockchain evidence has not been confirmed.";
    date.textContent = "Not available";
  }
}
loadAnchorRegistry();
setInterval(loadAnchorRegistry, 300000);
