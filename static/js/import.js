document.addEventListener("DOMContentLoaded", () => {
  const btn = document.getElementById("previewSmsBtn");
  const textarea = document.getElementById("smsRawText");
  const box = document.getElementById("smsPreviewBox");
  if (!btn || !textarea || !box) return;

  function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str || "";
    return div.innerHTML;
  }

  btn.addEventListener("click", async () => {
    const raw = textarea.value.trim();
    if (!raw) {
      box.innerHTML = '<div class="alert alert-warning">Paste one or more messages first.</div>';
      return;
    }
    btn.disabled = true;
    try {
      const res = await fetch(btn.dataset.url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": window.CSRF_TOKEN,
        },
        body: JSON.stringify({ raw_text: raw }),
      });
      const data = await res.json();
      if (!data.count) {
        box.innerHTML = '<div class="alert alert-warning">No transaction alerts recognized in that text.</div>';
        return;
      }
      const rows = data.transactions
        .map(
          (t) => `
          <tr>
            <td class="tabular text-muted">${escapeHtml(t.date)}</td>
            <td><strong>${escapeHtml(t.merchant_clean)}</strong>${t.vpa ? `<div class="text-muted" style="font-size:11px;">${escapeHtml(t.vpa)}</div>` : ""}</td>
            <td class="tabular text-muted">${escapeHtml(t.utr || "—")}</td>
            <td class="tabular" style="text-align:right;font-weight:600;">${t.direction === "credit" ? "+" : "-"}₹${Number(t.amount).toLocaleString("en-IN")}</td>
          </tr>`
        )
        .join("");
      box.innerHTML = `
        <div class="alert alert-info" style="margin-bottom:8px;">Parsed ${data.count} transaction(s). Click <strong>Import messages</strong> to save and categorize them.</div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Merchant</th><th>UTR</th><th style="text-align:right;">Amount</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      `;
    } catch (err) {
      box.innerHTML = `<div class="alert alert-error">${escapeHtml(err.message)}</div>`;
    } finally {
      btn.disabled = false;
    }
  });
});
