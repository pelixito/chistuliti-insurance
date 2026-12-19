"use strict";

const roadScene = document.querySelector(".road-scene");
const contentSheet = document.querySelector(".home-content");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
let driveFrame = 0;
let previousDriveProgress;
let exhaustTimeout;

function updateDrive() {
  driveFrame = 0;
  const sceneHeight = roadScene.offsetHeight;
  const sheetTop = contentSheet.getBoundingClientRect().top;
  const overlap = sceneHeight - sheetTop;
  const progress = reducedMotion.matches ? 0 : Math.max(0, Math.min(1, overlap / (sceneHeight * 0.82)));

  if (reducedMotion.matches || sheetTop <= 0 || overlap < 0) {
    stopExhaust();
  } else if (previousDriveProgress !== undefined && progress !== previousDriveProgress) {
    roadScene.classList.add("is-driving");
    clearTimeout(exhaustTimeout);
    exhaustTimeout = setTimeout(stopExhaust, 180);
  }
  previousDriveProgress = progress;
  roadScene.style.setProperty("--drive-progress", progress);

  const hail = Math.max(0, Math.min(1, (progress - 0.18) * 5, (1 - progress) * 4));
  roadScene.style.setProperty("--hail-opacity", hail);
  roadScene.classList.toggle("is-hailing", hail > 0);
}

function stopExhaust() {
  clearTimeout(exhaustTimeout);
  roadScene.classList.remove("is-driving");
}

function scheduleDrive() {
  if (!driveFrame) driveFrame = requestAnimationFrame(updateDrive);
}

window.addEventListener("scroll", scheduleDrive, { passive: true });
window.addEventListener("resize", scheduleDrive);
window.addEventListener("pageshow", scheduleDrive);
reducedMotion.addEventListener("change", scheduleDrive);
scheduleDrive();

const accountActions = document.querySelector(".masthead-actions");
const guestActions = accountActions.cloneNode(true);
let sessionRequest = 0;
async function refreshAccount() {
  const request = ++sessionRequest;
  try {
    const response = await fetch("/api/session", {cache: "no-store"});
    if (!response.ok) return;
    const {login} = await response.json();
    if (request !== sessionRequest) return;
    if (!login) {
      accountActions.replaceChildren(...guestActions.cloneNode(true).children);
      return;
    }
    const link = document.createElement("a");
    link.className = "home-button solid";
    link.href = "workspace.html";
    link.textContent = login;
    link.title = "Открыть личный кабинет";
    accountActions.replaceChildren(link);
  } catch { /* Ссылки остаются доступны при отсутствии связи. */ }
}
window.addEventListener("pageshow", refreshAccount);
window.addEventListener("focus", refreshAccount);
window.addEventListener("storage", event => {
  if (event.key === "insurance-workspace-session") refreshAccount();
});
