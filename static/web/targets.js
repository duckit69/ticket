// New ticket: the order in which departments are clicked is the order of the route.
// Chosen chips show 1, 2, 3...; on submit the choices are sent in that order.
// Without JavaScript the form still works: the order is then the order on the page.
(function () {
  "use strict";
  var form = document.querySelector(".new-form");
  if (!form) return;
  var fieldset = form.querySelector(".targets");
  var boxes = Array.prototype.slice.call(
    fieldset.querySelectorAll('input[type="checkbox"][name="targets"]')
  );
  var saved = JSON.parse(document.getElementById("chosen-targets").textContent || "[]");
  var order = saved.filter(function (value) {
    return boxes.some(function (box) { return box.checked && box.value === value; });
  });
  boxes.forEach(function (box) {
    if (box.checked && order.indexOf(box.value) < 0) order.push(box.value);
  });

  function oneAfterAnother() {
    var mode = form.querySelector('input[name="parallel"]:checked');
    return !mode || mode.value === "0";
  }

  function paint() {
    var numbered = oneAfterAnother() && order.length > 1;
    boxes.forEach(function (box) {
      var position = order.indexOf(box.value);
      box.parentNode.querySelector(".order").textContent =
        numbered && position >= 0 ? String(position + 1) : "";
    });
  }

  boxes.forEach(function (box) {
    box.addEventListener("change", function () {
      order = order.filter(function (value) { return value !== box.value; });
      if (box.checked) order.push(box.value);
      paint();
    });
  });
  form.querySelectorAll('input[name="parallel"]').forEach(function (radio) {
    radio.addEventListener("change", paint);
  });

  form.addEventListener("submit", function () {
    var before = fieldset.querySelector(".person-pick");  // people come after the teams
    boxes.forEach(function (box) { box.name = ""; });
    order.forEach(function (value) {
      var hidden = document.createElement("input");
      hidden.type = "hidden";
      hidden.name = "targets";
      hidden.value = value;
      fieldset.insertBefore(hidden, before);
    });
  });

  paint();
})();
