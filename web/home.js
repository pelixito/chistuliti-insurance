"use strict";

const notice = document.getElementById("auth-notice");
const title = document.getElementById("notice-title");
const description = document.getElementById("notice-description");

for (const button of document.querySelectorAll("[data-account]")) {
  button.addEventListener("click", () => {
    const registration = button.dataset.account === "register";
    title.textContent = registration ? "Регистрация" : "Вход в аккаунт";
    description.textContent = registration
      ? "Регистрация пока в разработке. Уже сейчас можно открыть сервис как гость."
      : "Вход пока в разработке. Уже сейчас можно открыть сервис как гость.";
    notice.showModal();
  });
}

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

const calculator = document.getElementById("franchise-calculator");
const repairCost = document.getElementById("repair-cost");
const deductibleCost = document.getElementById("deductible-cost");
const franchiseError = document.getElementById("franchise-error");
const coveredAmount = document.getElementById("covered-amount");
const ownAmount = document.getElementById("own-amount");
const rubles = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
});

function readKopecks(input) {
  const value = input.value.replace(/\s/g, "");
  const match = /^(\d+)(?:[,.](\d{0,2}))?$/.exec(value);
  const kopecks = match ? Number(match[1] + (match[2] ?? "").padEnd(2, "0")) : NaN;
  input.setAttribute("aria-invalid", String(value !== "" && !Number.isSafeInteger(kopecks)));
  return Number.isSafeInteger(kopecks) ? kopecks : null;
}

function updateFranchise() {
  const cost = readKopecks(repairCost);
  const deductible = readKopecks(deductibleCost);
  const valid = cost !== null && deductible !== null;
  const outOfPocket = valid ? Math.min(deductible, cost) : 0;
  const coverage = valid ? cost - outOfPocket : 0;
  const share = amount => cost > 0 ? (amount / cost) * 100 + "%" : "0%";

  const invalidInput = calculator.querySelector('[aria-invalid="true"]');
  franchiseError.textContent = invalidInput ? "Введите сумму цифрами, до двух знаков после запятой." : "";
  coveredAmount.textContent = valid ? rubles.format(coverage / 100) : "—";
  ownAmount.textContent = valid ? rubles.format(outOfPocket / 100) : "—";
  calculator.style.setProperty("--covered-share", share(coverage));
  calculator.style.setProperty("--own-share", share(outOfPocket));
}

repairCost.addEventListener("input", updateFranchise);
deductibleCost.addEventListener("input", updateFranchise);
window.addEventListener("pageshow", updateFranchise);
updateFranchise();
