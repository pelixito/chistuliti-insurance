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
