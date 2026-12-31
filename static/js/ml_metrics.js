document.addEventListener("DOMContentLoaded", () => {
  const payload = window.PAYSENSE_ML_CHARTS;
  if (!window.Chart || !payload) return;

  const benchEl = document.getElementById("benchmarkChart");
  if (benchEl && payload.benchmark) {
    new Chart(benchEl, {
      type: "bar",
      data: {
        labels: payload.benchmark.labels,
        datasets: [
          { label: "Rule Baseline", data: payload.benchmark.rules, backgroundColor: "rgba(100, 116, 139, 0.55)", borderRadius: 4 },
          { label: "ML Only", data: payload.benchmark.ml, backgroundColor: "rgba(59, 130, 246, 0.65)", borderRadius: 4 },
          { label: "Hybrid (Gated)", data: payload.benchmark.hybrid, backgroundColor: "rgba(15, 118, 110, 0.85)", borderRadius: 4 },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
        scales: {
          y: { beginAtZero: true, max: 1.05, ticks: { callback: (v) => Number(v).toFixed(2) } },
        },
      },
    });
  }

  const confEl = document.getElementById("confidenceChart");
  if (confEl && payload.confidence) {
    new Chart(confEl, {
      type: "bar",
      data: {
        labels: payload.confidence.labels,
        datasets: [
          {
            label: "Transactions",
            data: payload.confidence.values,
            backgroundColor: ["#f59e0b", "#60a5fa", "#14b8a6", "#059669"],
            borderRadius: 4,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          y: { beginAtZero: true, ticks: { precision: 0 } },
        },
      },
    });
  }
});
