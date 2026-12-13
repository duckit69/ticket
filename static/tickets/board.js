// TV board: keep the clock running and swap in fresh content every 30 s
// without reloading the page (no white flash on the TV).
(function () {
  "use strict";

  var body = document.body;
  var lang = body.dataset.lang || "fr";
  var locale = { fr: "fr-DZ", ar: "ar-DZ", en: "en-GB" }[lang] || "fr-DZ";
  var refreshMs = (parseInt(body.dataset.refresh, 10) || 30) * 1000;
  var clock = document.getElementById("clock");
  var date = document.getElementById("date");
  var stale = document.getElementById("stale");

  function tick() {
    var now = new Date();
    clock.textContent = now.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    date.textContent = now.toLocaleDateString(locale, { weekday: "long", day: "numeric", month: "long" });
  }

  function refresh() {
    fetch(window.location.href, { credentials: "same-origin", cache: "no-store" })
      .then(function (response) {
        if (!response.ok) throw new Error(response.status);
        return response.text();
      })
      .then(function (html) {
        var fresh = new DOMParser().parseFromString(html, "text/html").getElementById("board");
        if (!fresh) {
          window.location.reload(); // session expired: show the login page
          return;
        }
        document.getElementById("board").replaceWith(fresh);
        stale.hidden = true;
      })
      .catch(function () {
        stale.hidden = false;
      });
  }

  tick();
  setInterval(tick, 15000);
  setInterval(refresh, refreshMs);
})();
