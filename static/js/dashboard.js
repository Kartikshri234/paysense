document.addEventListener("DOMContentLoaded", () => {
  const forecastData = window.PAYSENSE_FORECAST;
  const breakdownData = window.PAYSENSE_BREAKDOWN;

  if (window.Chart && forecastData && document.getElementById("forecastChart")) {
    const budgetSeries = forecastData.labels.map(() => forecastData.budgetLine);
    new Chart(document.getElementById("forecastChart"), {
      type: "line",
      data: {
        labels: forecastData.labels,
        datasets: [
          {
            label: "P90 upper",
            data: forecastData.p90,
            borderColor: "transparent",
            backgroundColor: "rgba(15, 118, 110, 0.12)",
            fill: "+1",
            pointRadius: 0,
            tension: 0.25,
          },
          {
            label: "P10 lower",
            data: forecastData.p10,
            borderColor: "transparent",
            backgroundColor: "rgba(15, 118, 110, 0.12)",
            fill: false,
            pointRadius: 0,
            tension: 0.25,
          },
          {
            label: "Projected (P50)",
            data: forecastData.p50,
            borderColor: "#0f766e",
            borderDash: [5, 4],
            borderWidth: 2,
            fill: false,
            pointRadius: 0,
            tension: 0.25,
          },
          {
            label: "Actual spend",
            data: forecastData.actual,
            borderColor: "#0f172a",
            borderWidth: 2.5,
            fill: false,
            pointRadius: 2,
            spanGaps: false,
            tension: 0.2,
          },
          {
            label: "Variable pool cap",
            data: budgetSeries,
            borderColor: "#d97706",
            borderDash: [3, 3],
            borderWidth: 1.5,
            pointRadius: 0,
            fill: false,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { position: "bottom", labels: { boxWidth: 12, font: { size: 11 } } },
        },
        scales: {
          y: {
            beginAtZero: true,
            ticks: { callback: (v) => "₹" + Number(v).toLocaleString("en-IN") },
          },
        },
      },
    });
  }

  if (window.Chart && breakdownData && breakdownData.values.length > 0 && document.getElementById("categoryChart")) {
    new Chart(document.getElementById("categoryChart"), {
      type: "doughnut",
      data: {
        labels: breakdownData.labels,
        datasets: [
          {
            data: breakdownData.values,
            backgroundColor: breakdownData.colors,
            borderWidth: 1,
            borderColor: "#fff",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "62%",
        plugins: {
          legend: { position: "bottom", labels: { boxWidth: 10, font: { size: 11 } } },
          tooltip: {
            callbacks: {
              label: (ctx) => `${ctx.label}: ₹${Number(ctx.raw).toLocaleString("en-IN")}`,
            },
          },
        },
      },
    });
  }

  const lockBtn = document.getElementById("lockVaultBtn");
  const vaultMsg = document.getElementById("vaultMsg");
  if (lockBtn) {
    lockBtn.addEventListener("click", async () => {
      lockBtn.disabled = true;
      try {
        const res = await fetch(lockBtn.dataset.url, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": window.CSRF_TOKEN,
          },
          body: JSON.stringify({ amount: lockBtn.dataset.amount }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not lock vault entry");
        vaultMsg.textContent = `Locked ₹${Math.round(data.amount).toLocaleString("en-IN")} into vault.`;
        setTimeout(() => window.location.reload(), 700);
      } catch (err) {
        vaultMsg.textContent = err.message;
        lockBtn.disabled = false;
      }
    });
  }

  const simInput = document.getElementById("simSpendInput");
  const simOutput = document.getElementById("simSpendOutput");
  if (simInput && simOutput) {
    simInput.addEventListener("input", () => {
      const extra = Number(simInput.value || 0);
      if (!extra || extra <= 0) {
        simOutput.textContent = "Enter an amount to preview how the next days adjust.";
        return;
      }
      const remPool = Number(simInput.dataset.remaining || 0);
      const spentToday = Number(simInput.dataset.spentToday || 0);
      const remDays = Math.max(Number(simInput.dataset.remainingDays || 1) - 1, 1);
      const recDays = Math.min(Math.max(Number(simInput.dataset.recoveryDays || 4), 1), remDays);
      const newPool = remPool - spentToday - extra;
      if (newPool <= 0) {
        simOutput.innerHTML = `<strong class="text-danger">Over monthly variable pool by ₹${Math.round(Math.abs(newPool)).toLocaleString("en-IN")}.</strong>`;
      } else {
        const nextDaily = Math.round(newPool / remDays);
        const dropPerDay = Math.round(extra / recDays);
        simOutput.innerHTML = `New avg limit: <strong class="tabular">₹${nextDaily.toLocaleString("en-IN")}/day</strong> (~₹${dropPerDay.toLocaleString("en-IN")}/day trim over ${recDays}d).`;
      }
    });
  }
});
