document.addEventListener("DOMContentLoaded", () => {
  const yearly = window.PAYSENSE_YEARLY;
  const pva = window.PAYSENSE_PVA;

  if (window.Chart && yearly && document.getElementById("yearlyChart")) {
    new Chart(document.getElementById("yearlyChart"), {
      type: "bar",
      data: {
        labels: yearly.labels,
        datasets: [
          { label: "Income", data: yearly.income, backgroundColor: "rgba(5, 150, 105, 0.72)", borderRadius: 4 },
          { label: "Expenses", data: yearly.expenses, backgroundColor: "rgba(220, 38, 38, 0.65)", borderRadius: 4 },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
        scales: {
          y: {
            beginAtZero: true,
            ticks: { callback: (v) => "₹" + Number(v).toLocaleString("en-IN") },
          },
        },
      },
    });
  }

  if (window.Chart && Array.isArray(pva) && pva.length > 0 && document.getElementById("pvaChart")) {
    new Chart(document.getElementById("pvaChart"), {
      type: "bar",
      data: {
        labels: pva.map((r) => r.name),
        datasets: [
          { label: "Planned", data: pva.map((r) => r.planned), backgroundColor: "rgba(15, 118, 110, 0.35)", borderRadius: 4 },
          {
            label: "Actual",
            data: pva.map((r) => r.actual),
            backgroundColor: pva.map((r) => (r.over ? "rgba(220, 38, 38, 0.75)" : "rgba(15, 118, 110, 0.85)")),
            borderRadius: 4,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
        scales: {
          y: {
            beginAtZero: true,
            ticks: { callback: (v) => "₹" + Number(v).toLocaleString("en-IN") },
          },
        },
      },
    });
  }
});
