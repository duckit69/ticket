// Process editor: steps (who does what, in order) and forms (questions).
// The page sends everything as JSON in two hidden inputs; the server checks it.
(function () {
  const form = document.getElementById("workflow-form");
  if (!form) return;
  const initial = JSON.parse(document.getElementById("wf-initial").textContent);
  const text = JSON.parse(document.getElementById("wf-text").textContent);
  const stepsList = document.getElementById("wf-steps");
  const routeLine = document.getElementById("wf-route");
  const stepTemplate = document.getElementById("wf-step-template");
  const fieldTemplate = document.getElementById("wf-field-template");

  // --- fields ---------------------------------------------------------------

  function fieldBuilder(container, fields, { columns = false } = {}) {
    container.replaceChildren();
    const list = document.createElement("div");
    list.className = "fb-list";
    container.append(list);
    const add = document.createElement("button");
    add.type = "button";
    add.className = "button ghost small";
    add.textContent = "+ " + (columns ? text.addColumn : text.addQuestion);
    add.addEventListener("click", () => {
      list.append(fieldRow({ label: "", type: "text", required: false }, columns));
      list.lastElementChild.querySelector(".fb-label").focus();
      changed();
    });
    container.append(add);
    (fields || []).forEach((f) => list.append(fieldRow(f, columns)));
  }

  function fieldRow(field, isColumn) {
    const row = fieldTemplate.content.firstElementChild.cloneNode(true);
    row.dataset.name = field.name || "";
    const type = row.querySelector(".fb-type");
    if (isColumn) type.querySelector('option[value="rows"]').remove();
    row.querySelector(".fb-label").value = field.label || "";
    type.value = field.type || "text";
    row.querySelector(".fb-required").checked = !!field.required;
    row.querySelector(".fb-choices").value = (field.choices || []).join(", ");
    const columns = row.querySelector(".fb-columns");
    fieldBuilder(columns.querySelector(".field-builder"), field.columns || [], { columns: true });
    const show = () => {
      row.querySelector(".fb-choices").hidden = type.value !== "choice";
      columns.hidden = type.value !== "rows";
    };
    type.addEventListener("change", show);
    show();
    return row;
  }

  function readFields(container) {
    const list = container.querySelector(":scope > .fb-list");
    return [...list.children].map((row) => {
      const field = {
        name: row.dataset.name,
        label: row.querySelector(".fb-label").value.trim(),
        type: row.querySelector(".fb-type").value,
        required: row.querySelector(".fb-required").checked,
      };
      if (field.type === "choice") {
        field.choices = row.querySelector(".fb-choices").value.split(",").map((c) => c.trim()).filter(Boolean);
      }
      if (field.type === "rows") {
        field.columns = readFields(row.querySelector(".fb-columns .field-builder"));
      }
      return field;
    }).filter((f) => f.label);
  }

  // --- steps ----------------------------------------------------------------

  function stepItem(step) {
    const item = stepTemplate.content.firstElementChild.cloneNode(true);
    item.querySelector(".wf-name").value = step.name || "";
    const target = item.querySelector(".wf-target");
    if (step.target && !target.querySelector(`option[value="${CSS.escape(step.target)}"]`)) {
      target.add(new Option(step.target.replace("team:", ""), step.target));
    }
    target.value = step.target || "";
    item.querySelector(".wf-with-previous").checked = !!step.with_previous;
    item.querySelector(".wf-skippable").checked = !!step.skippable;
    fieldBuilder(item.querySelector(".field-builder"), step.fields || []);
    return item;
  }

  function readSteps() {
    return [...stepsList.children].map((item) => ({
      name: item.querySelector(".wf-name").value.trim(),
      target: item.querySelector(".wf-target").value,
      with_previous: item.querySelector(".wf-with-previous").checked,
      skippable: item.querySelector(".wf-skippable").checked,
      fields: readFields(item.querySelector(".field-builder")),
    }));
  }

  // --- what the page shows ---------------------------------------------------

  function changed() {
    const steps = readSteps();
    [...stepsList.children].forEach((item, index) => {
      const parallel = item.querySelector(".wf-with-previous");
      item.querySelector(".wf-parallel").hidden = index === 0;
      if (index === 0) parallel.checked = false;
      item.classList.toggle("parallel", parallel.checked);
      const count = steps[index].fields.length;
      item.querySelector(".wf-fields-label").textContent = count
        ? text.fields.replace("%(n)s", count)
        : text.noFields;
    });
    let number = 0;
    [...stepsList.children].forEach((item, index) => {
      if (!steps[index].with_previous) number += 1;
      item.querySelector(".wf-number").textContent = number;
    });
    // the route line: sender, then each position (parallel steps joined with +)
    const stops = [];
    steps.forEach((step) => {
      const label = step.target === "store"
        ? text.store
        : step.target
          ? form.querySelector(`.wf-target option[value="${CSS.escape(step.target)}"]`).textContent
          : text.choose;
      if (step.with_previous && stops.length) stops[stops.length - 1].push(label);
      else stops.push([label]);
    });
    routeLine.replaceChildren(
      stopItem(text.sender, "✓", "done"),
      ...stops.map((labels, i) => stopItem(labels.join(" + "), String(i + 1), i === 0 ? "current" : "pending"))
    );
  }

  function stopItem(name, mark, state) {
    const li = document.createElement("li");
    li.className = `stop ${state}`;
    const dot = document.createElement("span");
    dot.className = "stop-dot";
    dot.textContent = mark;
    const label = document.createElement("span");
    label.className = "stop-name";
    label.textContent = name;
    li.append(dot, label);
    return li;
  }

  // moving and removing steps or questions
  form.addEventListener("click", (event) => {
    const move = event.target.closest("[data-move]");
    const remove = event.target.closest("[data-remove]");
    const button = move || remove;
    if (!button) return;
    const row = button.closest(".fb-row") || button.closest(".wf-step");
    if (remove) {
      if (row.classList.contains("wf-step") && stepsList.children.length === 1) return;
      row.remove();
    } else if (move.dataset.move === "-1" && row.previousElementSibling) {
      row.previousElementSibling.before(row);
    } else if (move.dataset.move === "1" && row.nextElementSibling) {
      row.nextElementSibling.after(row);
    }
    changed();
  });
  form.addEventListener("input", changed);
  form.addEventListener("change", changed);

  document.getElementById("wf-add-step").addEventListener("click", () => {
    stepsList.append(stepItem({ fields: [] }));
    changed();
    stepsList.lastElementChild.querySelector(".wf-target").focus();
  });

  form.addEventListener("submit", () => {
    document.getElementById("wf-steps-json").value = JSON.stringify(readSteps());
    document.getElementById("wf-request-json").value = JSON.stringify(
      readFields(document.getElementById("wf-request"))
    );
  });

  // start
  (initial.steps.length ? initial.steps : [{}]).forEach((step) => stepsList.append(stepItem(step)));
  fieldBuilder(document.getElementById("wf-request"), initial.request_fields);
  changed();
})();
