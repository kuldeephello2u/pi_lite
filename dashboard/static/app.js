async function updateDashboard() {
    try {
        const response = await fetch('/api/summary');
        const data = await response.json();

        // System Status
        document.getElementById('nodes').textContent = data.system.nodes;
        document.getElementById('edges').textContent = data.system.edges;
        document.getElementById('rss').textContent = data.system.rss_mb;
        document.getElementById('snapshot').textContent = data.system.snapshot_size_kb;
        document.getElementById('uptime').textContent = data.system.uptime_seconds;

        // Tool Effectiveness
        const tbody = document.querySelector('#tools-table tbody');
        tbody.innerHTML = '';
        for (const [name, stats] of Object.entries(data.tools)) {
            const row = document.createElement('tr');
            row.innerHTML = `
                <td>${name}</td>
                <td>${stats.calls}</td>
                <td>${stats.avg_latency_ms}ms</td>
                <td>${stats.failure_rate}%</td>
                <td>${stats.abandon_rate}%</td>
                <td><span class="signal signal-${stats.usefulness_signal}">${stats.usefulness_signal}</span></td>
            `;
            tbody.appendChild(row);
        }

        // Cache
        document.getElementById('cache-hits').textContent = data.cache.hits || 0;
        document.getElementById('cache-misses').textContent = data.cache.misses || 0;
        const total = (data.cache.hits || 0) + (data.cache.misses || 0);
        const rate = total > 0 ? (data.cache.hits / total * 100).toFixed(1) : 0;
        document.getElementById('cache-rate').textContent = rate;

        // Invalidation
        document.getElementById('inval-events').textContent = data.invalidation.filesystem_events || 0;
        document.getElementById('inval-symbols').textContent = data.invalidation.files_reindexed || 0;

        // Security
        document.getElementById('sec-flows').textContent = (data.security.flows || []).length;
        document.getElementById('sec-violations').textContent = (data.security.boundary_violations || []).length;

        document.getElementById('last-update').textContent = `Last updated: ${new Date().toLocaleTimeString()}`;
    } catch (error) {
        console.error('Failed to update dashboard:', error);
    }
}

// Update every 5 seconds
setInterval(updateDashboard, 5000);
updateDashboard();
