// Site-wide "Effets" switch (WCAG 2.2.2): pauses every ambient animation that starts on its own.
// Loaded in <head> without defer, so the saved choice applies before the first paint.
// The CSS stops the animations under :root[data-effects="off"]; this script only sets the
// attribute, remembers the choice and drives the footer button (hidden without JavaScript).
(function () {
  "use strict";

  const STORAGE_KEY = "undervolt-effects";
  const root = document.documentElement;

  function saved() {
    try {
      return window.localStorage.getItem(STORAGE_KEY);
    } catch {
      return null;
    }
  }

  function save(value) {
    try {
      window.localStorage.setItem(STORAGE_KEY, value);
    } catch {
      // Private mode or storage disabled: the choice holds for this page only.
    }
  }

  function isOn() {
    return root.dataset.effects !== "off";
  }

  function apply(on) {
    if (on) {
      delete root.dataset.effects;
    } else {
      root.dataset.effects = "off";
    }
  }

  function switches() {
    return document.querySelectorAll("[data-effects-switch]");
  }

  function sync(button) {
    const on = isOn();
    button.setAttribute("aria-pressed", on ? "true" : "false");
    const state = button.querySelector("[data-effects-state]");
    if (state) {
      state.textContent = on ? button.dataset.labelOn : button.dataset.labelOff;
    }
  }

  function syncAll() {
    switches().forEach(sync);
  }

  function reload() {
    apply(saved() !== "off");
    syncAll();
  }

  apply(saved() !== "off");

  function init() {
    switches().forEach(function (button) {
      button.addEventListener("click", function () {
        const on = !isOn();
        apply(on);
        save(on ? "on" : "off");
        syncAll();
      });
      sync(button);
      button.hidden = false;
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }

  // Another tab changed the choice, or the page came back from the back/forward cache.
  window.addEventListener("storage", function (event) {
    if (event.key === STORAGE_KEY) {
      reload();
    }
  });
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) {
      reload();
    }
  });
})();
