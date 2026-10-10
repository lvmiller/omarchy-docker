"use strict";
const phase = document.getElementById("phase");
const message = document.getElementById("message");
const desktop = document.getElementById("desktop");
const phases = Object.freeze({
  download: "Preparing installer",
  install: "Installing Omarchy",
  configure: "Configuring guest",
  ready: "Desktop ready",
  failed: "Action required",
});
const stages = Object.freeze({
  "iso-download": "Downloading installer",
  "iso-verification": "Verifying installer",
  "os-install": "Installing operating system",
  "system-packages": "Installing system packages",
  "remoting-packages": "Installing remoting packages",
  "session-config": "Configuring graphical session",
  reboot: "Restarting guest",
  "session-readiness": "Checking session readiness",
  ready: "Desktop ready",
});
async function refresh() {
  let ready = false;
  try {
    const response = await fetch("/status.json", {cache: "no-store", credentials: "same-origin"});
    if (!response.ok) throw new Error("Status unavailable; refresh to authenticate or use the recovery console.");
    const state = await response.json();
    const phaseLabel = phases[state.phase];
    const stageLabel = stages[state.stage];
    if (!phaseLabel || (state.stage !== undefined && !stageLabel)) throw new Error("Status unavailable; use the recovery console.");
    ready = state.phase === "ready";
    phase.textContent = phaseLabel;
    message.textContent = stageLabel || (typeof state.message === "string" ? state.message : "Checking the guest session.");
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
