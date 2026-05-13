async function load() {
  const res = await fetch("/api/summary");
  const data = await res.json();

  const warnings = document.getElementById("warnings");
  warnings.innerHTML = "";

  if (!data.warnings || data.warnings.length === 0) {
    warnings.innerHTML = '<div class="ok">No warnings</div>';
  } else {
    for (const warning of data.warnings) {
      const div = document.createElement("div");
      div.className = "warning";
      div.textContent = warning;
      warnings.appendChild(div);
    }
  }

  document.getElementById("status").textContent = JSON.stringify(data.reports, null, 2);

  const tbody = document.getElementById("tools");
  tbody.innerHTML = "";

  for (const tool of data.tool_usage.tools) {
    const tr = document.createElement("tr");
    const bad = String(tool.effectiveness_signal || "").startsWith("needs attention");
    if (bad) tr.className = "bad";

    tr.innerHTML = `
      <td>${tool.tool}</td>
      <td>${tool.calls}</td>
      <td>${tool.failures}</td>
      <td>${tool.retry_rate}</td>
      <td>${tool.avg_latency_ms}ms</td>
      <td>${tool.p95_latency_ms}ms</td>
      <td>${tool.edit_followups}</td>
      <td>${tool.effectiveness_signal}</td>
    `;
    tbody.appendChild(tr);
  }

  document.getElementById("recent").textContent = JSON.stringify(data.recent, null, 2);
}

load();
setInterval(load, 3000);
