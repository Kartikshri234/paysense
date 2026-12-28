document.addEventListener("DOMContentLoaded", () => {
  const slider = document.getElementById("savingsSlider");
  if (!slider) return;

  const savingsValue = document.getElementById("savingsValue");
  const savingsHidden = document.getElementById("savingsHidden");
  const summaryEl = document.getElementById("optimizerSummary");
  const poolEl = document.getElementById("poolValue");
  const dailyEl = document.getElementById("dailyEstValue");
  const badgeEl = document.getElementById("feasibilityBadge");
  const bodyEl = document.getElementById("allocationBody");

  const inr = (v) => "₹" + Math.round(Number(v || 0)).toLocaleString("en-IN");

  let timer = null;

  async function runOptimize(target) {
    const res = await fetch(slider.dataset.url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": window.CSRF_TOKEN,
      },
      body: JSON.stringify({ savings_target: Number(target) }),
    });
    if (!res.ok) return;
    const data = await res.json();

    savingsValue.textContent = inr(data.effective_savings);
    savingsHidden.value = Math.round(data.effective_savings);
    summaryEl.textContent = data.summary;
    poolEl.textContent = inr(data.discretionary_pool);
    dailyEl.textContent = inr(data.daily_estimate) + "/day";

    if (data.feasible) {
      badgeEl.className = "badge badge-good";
      badgeEl.textContent = "Feasible without cutting essentials";
    } else {
      badgeEl.className = "badge badge-warn";
      badgeEl.textContent = "Exceeds minimum floors";
    }

    if (Array.isArray(data.goals_eta)) {
      data.goals_eta.forEach((g) => {
        const row = document.querySelector(`[data-goal-id="${g.id}"] .goal-eta-val`);
        if (row) {
          row.textContent = g.eta_months === 0 ? "Done" : g.eta_months ? `~${g.eta_months} mo` : "—";
        }
      });
    }

    if (bodyEl && Array.isArray(data.allocations)) {
      bodyEl.innerHTML = data.allocations
        .map((a) => {
          const typeBadge = a.is_essential
            ? '<span class="badge badge-accent">Essential</span>'
            : '<span class="badge">Flexible</span>';
          let deltaHtml = '<span class="text-muted">₹0</span>';
          if (a.change_amount < 0) {
            deltaHtml = `<span class="text-danger">-${inr(Math.abs(a.change_amount))} (${a.change_pct}%)</span>`;
          } else if (a.change_amount > 0) {
            deltaHtml = `<span class="text-good">+${inr(a.change_amount)}</span>`;
          }
          return `
            <tr>
              <td><strong>${escapeHtml(a.name)}</strong></td>
              <td>${typeBadge}</td>
              <td class="tabular text-muted" style="text-align:right;">${inr(a.reference_amount)}</td>
              <td class="tabular text-muted" style="text-align:right;">${inr(a.baseline_amount)}</td>
              <td class="tabular" style="text-align:right;font-weight:700;">${inr(a.planned_amount)}</td>
              <td class="tabular" style="text-align:right;">${deltaHtml}</td>
              <td class="text-muted" style="font-size:12.5px;">${escapeHtml(a.rationale)}</td>
            </tr>
          `;
        })
        .join("");
    }
  }

  function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str || "";
    return div.innerHTML;
  }

  slider.addEventListener("input", () => {
    savingsValue.textContent = inr(slider.value);
    clearTimeout(timer);
    timer = setTimeout(() => runOptimize(slider.value), 160);
  });

  // Compute initial daily allowance estimate on load.
  runOptimize(slider.value);
});
