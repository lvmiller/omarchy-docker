"use strict";
const phase = document.getElementById("phase");
const message = document.getElementById("message");
const desktop = document.getElementById("desktop");
async function refresh() {
  let ready = false;
  try {
    const response = await fetch("/status.json", {cache: "no-store", credentials: "same-origin"});
    if (!response.ok) throw new Error("Status unavailable; refresh to authenticate or use the recovery console.");
    const state = await response.json();
    ready = state.phase === "ready";
    phase.textContent = state.phase;
    message.textContent = state.message;
  } catch (error) {
    phase.textContent = "Unavailable";
    message.textContent = error.message;
  }
  desktop.setAttribute("aria-disabled", String(!ready));
  desktop.tabIndex = ready ? 0 : -1;
  if (ready) desktop.href = "/desktop/";
  else desktop.removeAttribute("href");
  setTimeout(refresh, 3000);
}
refresh();
