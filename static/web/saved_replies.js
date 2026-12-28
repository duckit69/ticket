// Ticket page: pick a saved reply to insert it in the nearest comment box.
document.addEventListener("change", (event) => {
  const select = event.target.closest("select[data-saved-reply]");
  if (!select || !select.value) return;
  const form = select.closest("form");
  const box = form && form.querySelector("textarea");
  if (box) {
    const text = select.value
      .replaceAll("{requester}", select.dataset.requester || "")
      .replaceAll("{ticket}", select.dataset.ticket || "");
    const start = box.selectionStart ?? box.value.length;
    const before = box.value.slice(0, start);
    const after = box.value.slice(box.selectionEnd ?? start);
    const gap = before && !before.endsWith("\n") ? "\n" : "";
    box.value = before + gap + text + after;
    box.focus();
    const end = (before + gap + text).length;
    box.setSelectionRange(end, end);
    box.dispatchEvent(new Event("input", { bubbles: true }));
  }
  select.value = "";
});
