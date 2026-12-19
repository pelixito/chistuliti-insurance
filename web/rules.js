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

const rulesMode = document.getElementById("rules-mode");
const examplesMode = document.getElementById("examples-mode");
const examplesInfo = document.getElementById("examples-info");
const examplesCounts = document.getElementById("examples-counts");
let searchingExamples = false;
let rulesRequest = 0;

function resultItem(details, text, href, label, page) {
  const item = document.createElement("li");
  const title = document.createElement("strong");
  title.textContent = details.filter(Boolean).join(" · ");
  const quote = document.createElement("blockquote");
  quote.textContent = text;
  item.append(title, quote);

  if (!href) return item;
  let url;
  try { url = new URL(href); } catch { return item; }
  if (url.protocol !== "https:" && url.protocol !== "http:") return item;
  if (page) url.hash = `page=${page}`;
  const link = document.createElement("a");
  link.href = url.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.textContent = label;
  item.append(link);
  return item;
}

function ruleResult({ text, source }) {
  const details = [source.insurer, source.edition, `стр. ${source.page}`];
  if (source.clause_number) details.push(`п. ${source.clause_number}`);
  const item = resultItem(details, text, source.pdf_url, "Открыть страницу в PDF", source.page);
  if (!source.pdf_url && source.kind === "rules" && /^[a-f0-9]{64}$/.test(source.document_id)
      && Number.isInteger(source.page) && source.page > 0) {
    const link = document.createElement("a");
    link.href = `/api/verified-rules/${source.document_id}.pdf#page=${source.page}`;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "Открыть страницу в PDF";
    item.append(link);
  }
  return item;
}

function exampleResult({ key, product, kind, url, pages, page, text }) {
  const names = { osago: "ОСАГО", kasko: "КАСКО", dms: "ДМС" };
  const details = [names[product], kind, key, `стр. ${page} в примере`];
  const label = pages ? `Открыть источник (стр. ${pages})` : "Открыть источник";
  return resultItem(details, text, url, label);
}

function selectRulesMode(examples) {
  if (examples === searchingExamples) return;
  searchingExamples = examples;
  rulesMode.setAttribute("aria-pressed", String(!examples));
  examplesMode.setAttribute("aria-pressed", String(examples));
  examplesInfo.hidden = !examples;
  examplesCounts.textContent = "";
  return searchDocuments("");
}

rulesMode.addEventListener("click", () => selectRulesMode(false));
examplesMode.addEventListener("click", () => selectRulesMode(true));
rulesForm.addEventListener("submit", event => {
  event.preventDefault();
  const query = document.getElementById("rules-query").value.trim();
  if (query && !rulesSubmit.disabled) return searchDocuments(query);
});

async function searchDocuments(query) {
  const request = ++rulesRequest;
  rulesResults.hidden = true;
  rulesResults.replaceChildren();
  rulesSubmit.disabled = Boolean(query);
  showRulesStatus("");
  if (!query && !searchingExamples) return;

  const insuranceType = document.getElementById("rules-type").value || null;
  const params = new URLSearchParams({ q: query });
  if (insuranceType) params.set("insurance_type", insuranceType);
  showRulesStatus(query ? "Ищу в документах…" : "Загружаю сведения о подборке…");
  try {
    const response = searchingExamples
      ? await fetch("/api/search-examples" + (query ? "?" + params : ""))
      : await fetch("/api/search-rules", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query, insurance_type: insuranceType }),
        });
    const result = await response.json();
    if (request !== rulesRequest) return;
    if (!response.ok) {
      showRulesStatus(result.message || "Не удалось выполнить поиск.");
      return;
    }
    if (searchingExamples) {
      const { documents, sources, fragments } = result;
      examplesCounts.textContent = `PDF — ${documents} · Источники — ${sources} · Фрагменты — ${fragments}`;
      if (!documents || !query) {
        showRulesStatus(documents ? "" : "Подборка примеров не подключена.");
        return;
      }
    }
    const items = searchingExamples ? result.results.map(exampleResult) : result.matches.map(ruleResult);
    rulesResults.replaceChildren(...items);
    rulesResults.hidden = !items.length;
    showRulesStatus(items.length ? "" : "Подходящих фрагментов не найдено.");
  } catch {
    if (request === rulesRequest) showRulesStatus("Не удалось подключиться к поиску.");
  } finally {
    if (request === rulesRequest) rulesSubmit.disabled = false;
  }
}
