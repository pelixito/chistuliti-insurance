"use strict";

(() => {
  const key = "insurance-theme";
  const root = document.documentElement;
  const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
  const themeColor = document.querySelector('meta[name="theme-color"]');
  const originalThemeColor = themeColor?.content;
  let preference = "light";
  let select;
  let toggle;
  let themeLabel;

  function applyTheme() {
    const dark = preference === "dark" || (preference === "system" && systemTheme.matches);
    root.dataset.theme = dark ? "dark" : "light";
    if (themeColor) themeColor.content = dark ? "#13221b" : originalThemeColor;
    if (select) select.value = preference;
    if (toggle) toggle.setAttribute("aria-pressed", String(dark));
    if (themeLabel) themeLabel.textContent = dark ? "Тёмная" : "Светлая";
  }

  function restorePreference() {
    try {
      const saved = localStorage.getItem(key);
      preference = saved === "dark" || saved === "system" ? saved : "light";
    } catch {
      // The current page can use its theme without access to storage.
    }
    applyTheme();
  }

  function setPreference(value) {
    preference = value;
    try {
      localStorage.setItem(key, preference);
    } catch {
      // Keep applying the choice on the current page.
    }
    applyTheme();
  }

  restorePreference();
  window.addEventListener("pageshow", restorePreference);
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) restorePreference();
  });
  systemTheme.addEventListener("change", applyTheme);

  document.addEventListener("DOMContentLoaded", () => {
    select = document.getElementById("theme-preference");
    toggle = document.getElementById("theme-toggle");
    themeLabel = document.getElementById("theme-value");
    select?.addEventListener("change", () => setPreference(select.value));
    toggle?.addEventListener("click", () => setPreference(root.dataset.theme === "dark" ? "light" : "dark"));
    applyTheme();
  });
})();
