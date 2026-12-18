// Game page video: loops on its screen without a player, tries the sound first and falls back
// to muted playback when the browser blocks it. Without this script the native controls stay.
(() => {
  "use strict";

  const STORAGE_KEY = "undervolt-video-sound";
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

    // Keep the button labels in step with the video state.
    const render = () => {
      soundButton.textContent = video.muted ? "Activer le son" : "Couper le son";
      toggleButton.textContent = video.paused ? "Lecture" : "Pause";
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
        video.muted = false;
      };
      document.addEventListener("click", unmute, true);
      document.addEventListener("keydown", unmute, true);
    };

    // Start playback, with the sound when allowed; only an autoplay refusal falls back to muted.
    const start = async (withSound) => {
      pausedByVisitor = false;
      video.muted = !withSound;
      try {
        await video.play();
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
      video.muted = !video.muted;
      saveSound(video.muted ? "off" : "on");
      if (video.paused && !video.muted && !pausedByVisitor && !reduceMotion.matches) {
        await start(true);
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
