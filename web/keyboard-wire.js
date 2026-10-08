"use strict";

(function exposeSuperKeyWire(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.OmarchySuperKeyWire = api;
})(typeof window === "undefined" ? globalThis : window, function createSuperKeyWire() {
  const STORAGE_KEY = "omarchy_super_key";
  const SUPER_L = 65515;
  const FUNCTION_KEYSYMS = Object.freeze({ F8: 65477, F9: 65478, Off: null });
  const records = new WeakMap();


  function normalizePreference(value) {
    return Object.prototype.hasOwnProperty.call(FUNCTION_KEYSYMS, value) ? value : "F8";
  }

  class SuperKeyState {
    constructor(preference) {
      this.preference = normalizePreference(preference);
      this.actualSuperHeld = false;
      this.mappedKey = null;
      this.suppressedKeys = new Set();
    }

    setPreference(preference, send) {
      const next = normalizePreference(preference);
      if (next === this.preference) return;
      this.releaseMapped(send);
      this.preference = next;
    }

    releaseMapped(send) {
      if (this.mappedKey === null) return;
      this.suppressedKeys.add(this.mappedKey);
      this.mappedKey = null;
      if (!this.actualSuperHeld) send("ku," + SUPER_L);
    }

    reset() {
      this.actualSuperHeld = false;
      this.mappedKey = null;
      this.suppressedKeys.clear();
    }

    translate(message) {
      if (typeof message !== "string") return message;
      if (message === "kr") {
        this.reset();
        return message;
      }
      if (!message.startsWith("kd,") && !message.startsWith("ku,") && !message.startsWith("kh,")) return message;

      const parts = message.split(",");
      const type = parts[0];
      if ((type === "kd" || type === "ku") && parts.length === 2) {
        const keysym = Number(parts[1]);
        if (!Number.isInteger(keysym)) return message;
        return type === "kd" ? this.keyDown(keysym, message) : this.keyUp(keysym, message);
      }
      if (type === "kh" && parts.length > 1) return this.heartbeat(parts, message);
      return message;
    }

    keyDown(keysym, message) {
      if (keysym === SUPER_L) {
        if (this.actualSuperHeld) return null;
        this.actualSuperHeld = true;
        return this.mappedKey === null ? message : null;
      }
      if (this.suppressedKeys.has(keysym)) return null;
      if (keysym !== FUNCTION_KEYSYMS[this.preference]) return message;
      if (this.mappedKey === keysym) return null;
      this.mappedKey = keysym;
      return this.actualSuperHeld ? null : "kd," + SUPER_L;
    }

    keyUp(keysym, message) {
      if (keysym === SUPER_L) {
        if (!this.actualSuperHeld) return this.mappedKey === null ? message : null;
        this.actualSuperHeld = false;
        return this.mappedKey === null ? message : null;
      }
      if (this.suppressedKeys.delete(keysym)) return null;
      if (keysym !== this.mappedKey) return message;
      this.mappedKey = null;
      return this.actualSuperHeld ? null : "ku," + SUPER_L;
    }

    heartbeat(parts, message) {
      const selected = FUNCTION_KEYSYMS[this.preference];
      const held = [];
      let hasSuper = false;
      for (let index = 1; index < parts.length; index += 1) {
        const keysym = Number(parts[index]);
        if (!Number.isInteger(keysym)) return message;
        if (this.suppressedKeys.has(keysym)) continue;
        const mapped = keysym === selected && this.mappedKey === keysym;
        if (keysym === SUPER_L || mapped) {
          if (hasSuper) continue;
          held.push(SUPER_L);
          hasSuper = true;
        } else {
          held.push(keysym);
        }
      }
      return held.length === 0 ? null : "kh," + held.join(",");
    }
  }

  function attachedInput(windowObject) {
    const input = windowObject.webrtcInput;
    if (!input || typeof input.send !== "function" || typeof input.isInputAttached !== "function") return null;
    try {
      return input.isInputAttached() ? input : null;
    } catch (_) {
      return null;
    }
  }

  function install(windowObject, preference) {
    const input = attachedInput(windowObject);
    if (!input) return null;
    const existing = records.get(input);
    if (existing && input.send === existing.wrapper) {
      existing.state.setPreference(preference, existing.original);
      return existing;
    }

    const original = input.send.bind(input);
    const state = new SuperKeyState(preference);
    const record = { input, original, state, wrapper: null };
    record.wrapper = function sendWithSuperKey(message) {
      const translated = state.translate(message);
      if (translated !== null) return original(translated);
      return undefined;
    };
    records.set(input, record);
    input.send = record.wrapper;
    return record;
  }

  return {
    STORAGE_KEY, SUPER_L, FUNCTION_KEYSYMS, normalizePreference, SuperKeyState,
    attachedInput, install, recordFor: (input) => records.get(input) || null,
  };
});
