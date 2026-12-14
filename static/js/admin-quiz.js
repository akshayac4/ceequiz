/* ceequiz admin: copy-link buttons and the live participant counts. */
(function () {
  "use strict";

  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-copy]");
    if (!btn) return;
    e.preventDefault();
    var original = btn.innerHTML;
    navigator.clipboard.writeText(btn.getAttribute("data-copy")).then(function () {
      btn.innerHTML = '<i class="fas fa-check me-1"></i>Copied';
      setTimeout(function () { btn.innerHTML = original; }, 1500);
    });
  });

  function refresh(box) {
    fetch(box.getAttribute("data-monitor-url"), { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) return;
        ["joined", "in_progress", "submitted"].forEach(function (key) {
          var el = box.querySelector('[data-stat="' + key + '"]');
          if (el && key in data) el.textContent = data[key];
        });
      })
      .catch(function () { /* keep the last numbers on a network blip */ });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var boxes = document.querySelectorAll("[data-monitor-url]");
    if (!boxes.length) return;
    setInterval(function () { boxes.forEach(refresh); }, 10000);
  });
})();
