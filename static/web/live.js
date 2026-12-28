// Live updates for every page of the app.
//
// Every few seconds the page asks /live/ "anything new?" (a tiny JSON answer). When a
// ticket changed somewhere, the parts of the page marked data-live (the board, a list,
// the ticket being read...) are fetched again and swapped in place, without reloading.
// The bell and the menu counter follow the unread notifications, and a new
// notification pops up for a few seconds.
//
// Never in the way: nothing is swapped while the person is typing or has typed
// something into a part; then a small "Updated – refresh" bar is shown instead.
// Paused while the tab is hidden; checks at once when it comes back.
(function () {
  "use strict";
  var body = document.body;
  var url = body.dataset.liveUrl;
  if (!url) return;

  var EVERY_MS = 4000;
  var seenEvent = parseInt(body.dataset.liveEvent, 10) || 0;
  var seenNote = parseInt(body.dataset.liveNote, 10) || 0;
  var waiting = false; // a refresh is due but the person is busy
  var timer = null;

  function typing() {
    var el = document.activeElement;
    return !!el && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) && !el.closest("[data-live-free]");
  }

  function typedIn(region) {
    var fields = region.querySelectorAll("textarea, input:not([type=hidden]):not([type=checkbox]):not([type=radio]), select");
    for (var i = 0; i < fields.length; i++) {
      var f = fields[i];
      if (f.tagName === "SELECT") {
        if (f.selectedIndex > 0 && !f.options[f.selectedIndex].defaultSelected) return true;
      } else if (f.value !== f.defaultValue || (f.files && f.files.length)) {
        return true;
      }
    }
    var open = region.querySelector("details[open]:not([data-open-default])");
    return !!open;
  }

  function counts(unread) {
    document.querySelectorAll("[data-unread]").forEach(function (el) {
      el.textContent = unread;
      el.hidden = unread === 0;
    });
  }

  function toast(note) {
    var box = document.getElementById("toasts");
    if (!box) return;
    var link = document.createElement("a");
    link.className = "toast";
    link.href = note.url;
    link.setAttribute("role", "status");
    link.innerHTML = box.dataset.icon || "";
    var text = document.createElement("span");
    text.textContent = note.text;
    link.appendChild(text);
    box.appendChild(link);
    setTimeout(function () { link.classList.add("gone"); }, 7000);
    setTimeout(function () { link.remove(); }, 7600);
  }

  function showStaleBar() {
    var bar = document.getElementById("live-bar");
    if (bar) bar.hidden = false;
  }

  function refreshParts() {
    var regions = document.querySelectorAll("[data-live]");
    if (!regions.length) return;
    if (typing()) { waiting = true; return; }
    waiting = false;
    fetch(window.location.href, { credentials: "same-origin", cache: "no-store", headers: { "X-Live": "1" } })
      .then(function (r) { return r.ok && !r.redirected ? r.text() : null; })
      .then(function (html) {
        if (!html) return;
        var fresh = new DOMParser().parseFromString(html, "text/html");
        var skipped = false;
        regions.forEach(function (region) {
          var next = region.id && fresh.getElementById(region.id);
          if (!next) return;
          if (region.dataset.live === "careful" && typedIn(region)) { skipped = true; return; }
          if (region.innerHTML !== next.innerHTML) region.replaceWith(next);
        });
        if (skipped) showStaleBar();
        document.dispatchEvent(new CustomEvent("live:updated"));
      })
      .catch(function () { /* offline for a moment: keep what is shown */ });
  }

  function check() {
    if (document.hidden) return;
    fetch(url, { credentials: "same-origin", cache: "no-store" })
      .then(function (r) {
        if (r.redirected) { window.location.reload(); throw new Error("signed out"); }
        if (!r.ok) throw new Error(r.status);
        return r.json();
      })
      .then(function (data) {
        counts(data.unread);
        if (data.note && data.note.id > seenNote) {
          seenNote = data.note.id;
          toast(data.note);
        }
        if (data.event > seenEvent) {
          seenEvent = data.event;
          refreshParts();
        } else if (waiting) {
          refreshParts();
        }
      })
      .catch(function () { /* keep trying quietly */ });
  }

  function start() {
    if (!timer) timer = setInterval(check, EVERY_MS);
  }
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) check();
  });
  document.addEventListener("focusout", function () {
    if (waiting) setTimeout(refreshParts, 300);
  });
  start();
})();
