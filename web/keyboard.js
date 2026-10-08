"use strict";

(function bootstrapSuperKeyControl(windowObject, documentObject) {
  const wire = windowObject.OmarchySuperKeyWire;
  if (!wire) return;

  let preference = "F8";
  let storageNotice = "";

  try {
    const stored = windowObject.localStorage.getItem(wire.STORAGE_KEY);
    if (stored !== null && wire.normalizePreference(stored) === stored) preference = stored;
    else if (stored !== null) storageNotice = "The stored Super key setting was invalid; using F8.";
  } catch (_) {
    storageNotice = "Browser storage is unavailable; using F8 for this session.";
  }

  function nativeControl(target) {
    for (let node = target; node && node !== documentObject; node = node.parentNode) {
      if (node.classList && node.classList.contains("allow-native-input")) return true;
    }
    return false;
  }

  function currentRecord() {
    const input = wire.attachedInput(windowObject);
    if (!input) return null;
    const record = wire.recordFor(input);
    return record && input.send === record.wrapper ? record : null;
  }

  function releaseForNativeControl() {
    const record = currentRecord();
    if (record) record.state.releaseMapped(record.original);
  }

  function updateAttachedPreference() {
    const record = currentRecord();
    if (record) record.state.setPreference(preference, record.original);
  }

  function persist(nextPreference) {
    try {
      windowObject.localStorage.setItem(wire.STORAGE_KEY, nextPreference);
      return "Super key setting saved for this browser.";
    } catch (_) {
      return "Browser storage is unavailable; using " + nextPreference + " for this session.";
    }
  }

  function captureRemoteKey(event) {
    if (nativeControl(event.target)) {
      // Selkies ignores keyups over its native controls. Release keys that
      // began in the stream so using this selector cannot leave one held.
      const record = currentRecord();
      if (event.type === "keyup" && record && Object.prototype.hasOwnProperty.call(record.input._keyDownList, event.code)) {
        record.input._sendKeyEvent(record.input._keyDownList[event.code], event.code, false);
      }
      return;
    }
    wire.install(windowObject, preference);
  }

  // This listener is registered before Selkies' window-capture keyboard listeners.
  windowObject.addEventListener("keydown", captureRemoteKey, true);
  windowObject.addEventListener("keyup", captureRemoteKey, true);
  documentObject.addEventListener("focusin", function onFocusIn(event) {
    if (nativeControl(event.target)) releaseForNativeControl();
  }, true);

  function mount() {
    if (documentObject.getElementById("omarchy-super-key")) return;

    const root = documentObject.createElement("section");
    root.id = "omarchy-super-key";
    root.className = "omarchy-super-key allow-native-input";
    root.setAttribute("aria-label", "Remote desktop Super key");

    const toggle = documentObject.createElement("button");
    toggle.type = "button";
    toggle.className = "allow-native-input omarchy-super-key-toggle";
    toggle.setAttribute("aria-expanded", "false");
    toggle.textContent = "Super key";

    const content = documentObject.createElement("div");
    content.id = "omarchy-super-key-options";
    content.className = "omarchy-super-key-options";
    content.hidden = true;
    toggle.setAttribute("aria-controls", content.id);

    const label = documentObject.createElement("label");
    label.htmlFor = "omarchy-super-key-select";
    label.textContent = "Send Super with";
    const select = documentObject.createElement("select");
    select.id = label.htmlFor;
    select.className = "allow-native-input";
    select.setAttribute("aria-describedby", "omarchy-super-key-help omarchy-super-key-status");
    for (const optionValue of ["F8", "F9", "Off"]) {
      const option = documentObject.createElement("option");
      option.value = optionValue;
      option.textContent = optionValue;
      select.appendChild(option);
    }
    select.value = preference;

    const help = documentObject.createElement("p");
    help.id = "omarchy-super-key-help";
    function describePreference() {
      toggle.textContent = "Super key: " + preference;
      help.textContent = (preference === "Off"
        ? "F8 and F9 keep their normal functions. "
        : "Hold " + preference + " instead of Windows/Command, then press the usual Omarchy shortcut key. ") +
        "The physical Windows/Command key can still trigger the host OS. Laptops may require Fn.";
    }
    describePreference();

    const status = documentObject.createElement("p");
    status.id = "omarchy-super-key-status";
    status.className = "omarchy-super-key-status";
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    status.textContent = storageNotice;

    content.append(label, select, help, status);
    root.append(toggle, content);
    documentObject.body.appendChild(root);

    toggle.addEventListener("click", function toggleOptions() {
      const open = content.hidden;
      content.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
      if (open) select.focus();
    });
    select.addEventListener("change", function selectPreference() {
      preference = wire.normalizePreference(select.value);
      select.value = preference;
      updateAttachedPreference();
      describePreference();
      status.textContent = persist(preference);
    });
  }

  if (documentObject.readyState === "loading") documentObject.addEventListener("DOMContentLoaded", mount, { once: true });
  else mount();
})(window, document);
