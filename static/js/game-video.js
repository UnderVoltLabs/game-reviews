// Game page video: loops on its screen without a player, tries the sound first and falls back
// to muted playback when the browser blocks it. Without this script the native controls stay.
(() => {
  "use strict";

  const STORAGE_KEY = "undervolt-video-sound";
  // Game trailers are mastered loud: the page plays them well below full volume, faded in.
  const VOLUME = 0.25;
  const FADE_MS = 1500;
  // The fade starts from a quiet but real volume, never 0: Chrome treats volume 0 as muted, lets
  // it autoplay, then pauses the video as soon as the volume rises without a user gesture.
  const FADE_FROM = 0.02;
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

    // Raise an audible video from FADE_FROM up to VOLUME over FADE_MS, never with a blast.
    let fadeFrame = 0;
    const fadeIn = () => {
      window.cancelAnimationFrame(fadeFrame);
      const started = performance.now();
      const step = (now) => {
        // rAF timestamps can sit slightly before `started`: clamp to [0, 1].
        const progress = Math.max(0, Math.min((now - started) / FADE_MS, 1));
        video.volume = FADE_FROM + (VOLUME - FADE_FROM) * progress;
        if (progress < 1) {
          fadeFrame = window.requestAnimationFrame(step);
        }
      };
      fadeFrame = window.requestAnimationFrame(step);
    };

    // Turn the sound on after a user gesture (a click or a key press), then fade it in.
    const unmuteGently = () => {
      video.volume = FADE_FROM;
      video.muted = false;
      fadeIn();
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
        const skip = controls.contains(event.target) || savedSound() === "off";
        if (skip || video.paused || !video.muted) {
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
      // Audible from the first sample (quietly), so the browser accepts or refuses the sound
      // now, instead of pausing the video later when the fade raises the volume.
      window.cancelAnimationFrame(fadeFrame);
      video.volume = withSound ? FADE_FROM : VOLUME;
      video.muted = !withSound;
      try {
        await video.play();
        if (withSound) {
          fadeIn();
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
        // A click is a user gesture: sound on, unless the visitor chose silence.
        await start(savedSound() !== "off");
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
