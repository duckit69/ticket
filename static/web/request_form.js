// New ticket: show the request form of the chosen process (e.g. the new workers
// for a Cegid account) and let "rows" fields grow line by line.
// Hidden forms are disabled, so only the chosen one is sent and checked.
(function () {
  "use strict";
  var form = document.querySelector(".new-form");
  if (!form) return;
  var title = form.querySelector('input[name="title"]');
  var titleStar = form.querySelector(".title-required");

  function chosenType() {
    var radio = form.querySelector('input[name="type"]:checked');
    return radio ? radio.value : "general";
  }

  function show() {
    var type = chosenType();
    form.querySelectorAll(".request-form").forEach(function (block) {
      var on = block.dataset.type === type;
      block.hidden = !on;
      block.querySelectorAll("input, select, textarea, button").forEach(function (el) {
        el.disabled = !on;
      });
    });
    // a process is named after itself when no title is given
    var general = type === "general";
    title.required = general;
    if (titleStar) titleStar.hidden = !general;
  }

  function renumber(fieldset) {
    var lines = fieldset.querySelectorAll("tbody tr");
    var max = parseInt(fieldset.dataset.max, 10) || 20;
    fieldset.querySelector(".add-row").disabled = lines.length >= max;
    lines.forEach(function (line) {
      line.querySelector(".remove-row").disabled = lines.length === 1;
    });
  }

  form.querySelectorAll(".rows-field").forEach(function (fieldset) {
    var body = fieldset.querySelector("tbody");
    var model = fieldset.querySelector(".row-template");
    fieldset.querySelector(".add-row").addEventListener("click", function () {
      body.appendChild(model.content.cloneNode(true));
      renumber(fieldset);
      var inputs = body.lastElementChild.querySelectorAll("input, select");
      if (inputs.length) inputs[0].focus();
    });
    body.addEventListener("click", function (event) {
      var button = event.target.closest(".remove-row");
      if (!button || body.children.length === 1) return;
      button.closest("tr").remove();
      renumber(fieldset);
    });
    renumber(fieldset);
  });

  form.querySelectorAll('input[name="type"]').forEach(function (radio) {
    radio.addEventListener("change", show);
  });
  show();
})();
