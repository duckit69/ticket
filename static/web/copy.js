// "Copy" buttons: copy the text of the element named in data-copy, then say so.
(function () {
  "use strict";
  document.querySelectorAll("[data-copy]").forEach(function (button) {
    var label = button.lastChild;
    var original = label.textContent;
    button.addEventListener("click", function () {
      var text = document.querySelector(button.dataset.copy).textContent.trim();
      if (!navigator.clipboard) return;
      navigator.clipboard.writeText(text).then(function () {
        label.textContent = button.dataset.copied || "✓";
        setTimeout(function () { label.textContent = original; }, 2000);
      });
    });
  });
})();
