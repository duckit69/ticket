// Show the names of the files chosen in a file input, so people see what they attached.
(function () {
  "use strict";
  document.querySelectorAll("input[data-file-list]").forEach(function (input) {
    var list = input.closest(".file-input").querySelector(".chosen");
    input.addEventListener("change", function () {
      list.textContent = "";
      Array.prototype.forEach.call(input.files, function (file) {
        var item = document.createElement("li");
        item.textContent = file.name;
        list.appendChild(item);
      });
    });
  });
})();
