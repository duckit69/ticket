// Refresh one part of the page every N seconds without reloading it.
// <script src="refresh.js" data-target="kanban" data-seconds="60"></script>
// Pauses while the tab is hidden, and while the person is typing in a form.
(function () {
  "use strict";
  var script = document.currentScript;
  var targetId = script.dataset.target;
  var seconds = parseInt(script.dataset.seconds, 10) || 60;

  function busy() {
    var el = document.activeElement;
    return el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT");
  }

  function refresh() {
    if (document.hidden || busy()) return;
    fetch(window.location.href, { credentials: "same-origin", cache: "no-store" })
      .then(function (response) { return response.ok ? response.text() : null; })
      .then(function (html) {
        if (!html) return;
        var fresh = new DOMParser().parseFromString(html, "text/html").getElementById(targetId);
        if (fresh) document.getElementById(targetId).replaceWith(fresh);
      })
      .catch(function () { /* offline: keep what is shown */ });
  }

  setInterval(refresh, seconds * 1000);
})();
