"use strict";

function citationContext(pageText, quote, radius = 160) {
  const normalize = text => text.replace(/\u00ad/g, "").replace(/\s+/gu, " ").trim();
  const page = normalize(pageText);
  const target = normalize(quote);
  const index = page.indexOf(target);
  if (index < 0 || !target) return null;
  const end = index + target.length;
  const before = index > radius ? "…" + page.slice(index - radius, index) : page.slice(0, index);
  const after = page.length > end + radius ? page.slice(end, end + radius) + "…" : page.slice(end);
  return { before, match: page.slice(index, end), after };
}

async function showCitationText(view, file, filename, page, quote) {
  if (!Number.isInteger(page) || page < 1 || typeof quote !== "string") return;
  const context = create("section");
  context.style.cssText = "background:var(--surface-tint);padding:12px 16px;margin-bottom:10px;border-radius:10px";
  const heading = create("strong", "Цитата · стр. " + page);
  const excerpt = create("div", quote);
  excerpt.style.cssText = "margin-top:5px;max-height:18dvh;overflow:auto;line-height:1.5;overflow-wrap:anywhere";
  excerpt.tabIndex = 0;
  excerpt.setAttribute("aria-live", "polite");
  context.append(heading, excerpt);
  view.before(context);
  view.style.height = "min(46dvh, 510px)";
  try {
    const pdf = await encodePdf(file);
    if (!context.isConnected) return;
    const result = await api("/api/page-text", { filename, page, pdf_base64: pdf });
    if (!context.isConnected) return;
    const found = citationContext(result.text, quote);
    const toggle = create("button", "Вся страница", "citation-source");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    toggle.addEventListener("click", () => {
      const expanded = toggle.getAttribute("aria-expanded") !== "true";
      toggle.setAttribute("aria-expanded", String(expanded));
      toggle.textContent = expanded ? "К цитате" : "Вся страница";
      if (!found) {
        excerpt.textContent = expanded ? result.text : quote;
        excerpt.scrollTop = 0;
        return;
      }
      const part = expanded ? citationContext(result.text, quote, Infinity) : found;
      excerpt.replaceChildren(part.before, highlight, part.after);
      excerpt.scrollTop += highlight.getBoundingClientRect().top - excerpt.getBoundingClientRect().top - 24;
    });
    if (!found || found.before.startsWith("…") || found.after.endsWith("…")) heading.after(toggle);
    if (!found) {
      heading.textContent += " · точное совпадение не найдено";
      return;
    }
    const highlight = create("mark", found.match);
    highlight.style.cssText = "background:#ffe797;color:#2b271c;border-radius:3px";
    heading.textContent = "Фрагмент страницы " + page;
    excerpt.replaceChildren(found.before, highlight, found.after);
    excerpt.scrollTop = highlight.getBoundingClientRect().top - excerpt.getBoundingClientRect().top - 24;
  } catch {
    heading.textContent += " · контекст недоступен";
  }
}
