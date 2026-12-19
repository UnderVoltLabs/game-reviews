// Game page video: loops on its screen without a player, tries the sound first and falls back
// to muted playback when the browser blocks it. Without this script the native controls stay.
(() => {
  "use strict";

  const STORAGE_KEY = "undervolt-video-sound";
  // Game trailers are mastered loud: the page plays them well below full volume, faded in.
  const VOLUME = 0.25;
  const FADE_MS = 1500;
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  // Read the visitor's saved sound choice: "on", "off" or null.
  function savedSound() {
    try {
      return window.localStorage.getItem(STORAGE_KEY);
    } catch {
      return null;
    }
  }

  // Save the visitor's sound choice; private browsing may refuse it, which is harmless.
  function saveSound(value) {
    try {
      window.localStorage.setItem(STORAGE_KEY, value);
    } catch {
      // Nothing to do: the choice simply is not remembered.
    }
  }

  // Wire one video screen: its sound and play/pause buttons, and the first playback.
  function setup(figure) {
    const video = figure.querySelector("video");
    const controls = figure.querySelector(".game-screen-controls");
    const soundButton = figure.querySelector("[data-video-sound]");
    const toggleButton = figure.querySelector("[data-video-toggle]");
    if (!video || !controls || !soundButton || !toggleButton) {
      return;
    }

    // Set by the Pause button, so a playback attempt still in flight never overrides it.
    let pausedByVisitor = false;

    video.removeAttribute("controls");
    controls.hidden = false;
    // The saved choice decides the sound until the visitor changes it; silence only if asked.
    video.muted = savedSound() === "off";

    // Turn the sound on from silence up to VOLUME over FADE_MS, never with a blast.
    let fadeFrame = 0;
    const unmuteGently = () => {
      window.cancelAnimationFrame(fadeFrame);
      video.volume = 0;
      video.muted = false;
      const started = performance.now();
      const step = (now) => {
        const progress = Math.min((now - started) / FADE_MS, 1);
        video.volume = VOLUME * progress;
        if (progress < 1) {
          fadeFrame = window.requestAnimationFrame(step);
        }
      };
      fadeFrame = window.requestAnimationFrame(step);
    };

    // Keep the button labels in step with the video state.
    // The fade fires volumechange on every frame, so only write a label when it changes.
    const setLabel = (button, label) => {
      if (button.textContent !== label) {
        button.textContent = label;
      }
    };
    const render = () => {
      // Labels come translated from the page (data-label-*), French when missing.
      const sound = soundButton.dataset;
      const toggle = toggleButton.dataset;
      setLabel(
        soundButton,
        video.muted ? sound.labelUnmute || "Activer le son" : sound.labelMute || "Couper le son",
      );
      setLabel(
        toggleButton,
        video.paused ? toggle.labelPlay || "Lecture" : toggle.labelPause || "Pause",
      );
    };

    // A broken or unsupported file: give the native controls back and drop the custom ones.
    const giveUp = () => {
      controls.hidden = true;
      video.setAttribute("controls", "");
    };
    video.addEventListener("error", giveUp);
    for (const source of video.querySelectorAll("source")) {
      source.addEventListener("error", giveUp);
    }
    // The file may already have failed before this deferred script ran.
    if (video.error) {
      giveUp();
      return;
    }

    // When the browser blocked the sound, the first click or key press (Escape excepted) turns
    // it on, unless the visitor chose silence. A click or key press is a real user gesture, so
    // the browser lets the video keep playing; a touch pointerdown is not, and would pause it.
    const unmuteOnFirstInteraction = () => {
      const unmute = (event) => {
        if (event.type === "keydown" && event.key === "Escape") {
          return;
        }
        document.removeEventListener("click", unmute, true);
        document.removeEventListener("keydown", unmute, true);
        if (controls.contains(event.target) || savedSound() === "off" || video.paused) {
          return;
        }
        unmuteGently();
      };
      document.addEventListener("click", unmute, true);
      document.addEventListener("keydown", unmute, true);
    };

    // Start playback, with the sound when allowed; only an autoplay refusal falls back to muted.
    const start = async (withSound) => {
      pausedByVisitor = false;
      // Start silent: the sound fades in once the browser accepted playback with sound.
      video.volume = 0;
      video.muted = !withSound;
      try {
        await video.play();
        if (withSound) {
          unmuteGently();
        }
      } catch (error) {
        // No playable source (a source error may have fired before this script ran).
        if (error.name === "NotSupportedError") {
          giveUp();
          return;
        }
        if (!withSound || error.name !== "NotAllowedError" || pausedByVisitor) {
          render();
          return;
        }
        video.muted = true;
        try {
          await video.play();
          unmuteOnFirstInteraction();
        } catch {
          // Refused even muted, or paused meanwhile: the poster stays and "Lecture" is offered.
        }
      }
      render();
    };

    soundButton.addEventListener("click", async () => {
      const turnOn = video.muted;
      saveSound(turnOn ? "on" : "off");
      if (!turnOn) {
        window.cancelAnimationFrame(fadeFrame);
        video.muted = true;
      } else if (video.paused && !pausedByVisitor && !reduceMotion.matches) {
        await start(true);
      } else {
        unmuteGently();
      }
      render();
    });

    toggleButton.addEventListener("click", async () => {
      if (video.paused) {
        // A click is a user gesture: the browser allows the sound unless the visitor muted it.
        await start(!video.muted);
      } else {
        pausedByVisitor = true;
        video.pause();
      }
      render();
    });

    for (const name of ["play", "pause", "volumechange"]) {
      video.addEventListener(name, render);
    }

    render();
    // No autoplay for visitors who asked for less motion: the poster stays until "Lecture".
    if (!reduceMotion.matches) {
      start(!video.muted);
    }
  }

  for (const figure of document.querySelectorAll("[data-game-video]")) {
    setup(figure);
  }
})();
