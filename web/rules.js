const rulesDialog = document.getElementById("rules-dialog");
const rulesForm = document.getElementById("rules-form");
const rulesStatus = document.getElementById("rules-status");
const rulesResults = document.getElementById("rules-results");
const rulesSubmit = rulesForm.querySelector('button[type="submit"]');

document.getElementById("open-rules").addEventListener("click", () => rulesDialog.showModal());

function showRulesStatus(message) {
  rulesStatus.textContent = message;
  rulesStatus.hidden = !message;
}

function ruleResult({ text, source }) {
  const item = document.createElement("li");
  const title = document.createElement("strong");
  const details = [source.insurer, source.edition, `стр. ${source.page}`];
  if (source.clause_number) details.push(`п. ${source.clause_number}`);
  title.textContent = details.filter(Boolean).join(" · ");

  const quote = document.createElement("blockquote");
  quote.textContent = text;
  item.append(title, quote);

  if (source.pdf_url) {
    const url = new URL(source.pdf_url);
    if (url.protocol === "https:" || url.protocol === "http:") {
      url.hash = `page=${source.page}`;
      const link = document.createElement("a");
      link.href = url.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Открыть страницу в PDF";
      item.append(link);
    }
  }
  return item;
}

rulesForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (rulesSubmit.disabled) return;
  const query = document.getElementById("rules-query").value.trim();
  const insuranceType = document.getElementById("rules-type").value || null;
  rulesSubmit.disabled = true;
  rulesResults.hidden = true;
  rulesResults.replaceChildren();
  showRulesStatus("Ищу в базе правил…");
  try {
    const response = await fetch("/api/search-rules", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, insurance_type: insuranceType }),
    });
    const result = await response.json();
    if (!response.ok) {
      showRulesStatus(result.message || "Не удалось выполнить поиск.");
      return;
    }
    rulesResults.replaceChildren(...result.matches.map(ruleResult));
    rulesResults.hidden = result.matches.length === 0;
    showRulesStatus(result.matches.length ? "" : "Подходящих фрагментов не найдено.");
  } catch {
    showRulesStatus("Не удалось подключиться к поиску.");
  } finally {
    rulesSubmit.disabled = false;
  }
});
