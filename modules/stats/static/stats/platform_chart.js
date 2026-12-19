(function () {
  "use strict";

  var DATA_ID = "platform-scores";
  var CANVAS_ID = "platform-chart";

  function cssVar(el, name, fallback) {
    var value = getComputedStyle(el).getPropertyValue(name).trim();
    return value || fallback;
  }

  function init() {
    var canvas = document.getElementById(CANVAS_ID);
    var dataEl = document.getElementById(DATA_ID);
    if (!canvas || !dataEl || typeof Chart === "undefined") {
      return;
    }
    // Idempotent: nothing to do if a chart is already bound to this canvas.
    if (Chart.getChart(canvas)) {
      return;
    }

    var rows = JSON.parse(dataEl.textContent);
    var bar = cssVar(canvas, "--chart-bar", "#22d3ee");
    var grid = cssVar(canvas, "--chart-grid", "rgba(148, 163, 184, 0.25)");
    var text = cssVar(canvas, "--chart-text", "#cbd5e1");
    var font = cssVar(canvas, "--chart-font", "sans-serif");
    var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    new Chart(canvas, {
      type: "bar",
      data: {
        labels: rows.map(function (r) { return r.platform; }),
        datasets: [{
          // Translated by the page (data-dataset-label), French when missing.
          label: canvas.dataset.datasetLabel || "Note moyenne",
          data: rows.map(function (r) { return r.average; }),
          backgroundColor: bar,
          borderColor: bar,
          borderWidth: 1
        }]
      },
      options: {
        // Numbers in the page language (7,4 in French, 7.4 in English).
        locale: document.documentElement.lang || "fr",
        responsive: true,
        animation: reduced ? false : undefined,
        font: { family: font },
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: text, font: { family: font } }, grid: { color: grid } },
          y: {
            min: 0,
            max: 10,
            ticks: { color: text, font: { family: font }, stepSize: 1 },
            grid: { color: grid }
          }
        }
      }
    });
  }

  document.addEventListener("DOMContentLoaded", init);
  document.addEventListener("htmx:afterSettle", init);
  if (document.readyState !== "loading") {
    init();
  }
})();
