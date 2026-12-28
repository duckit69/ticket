// New ticket: while the title is typed, show FAQ questions that match it.
(function () {
  const input = document.querySelector("[data-faq-search]");
  const box = document.getElementById("faq-hint");
  const data = document.getElementById("faq-data");
  if (!input || !box || !data) return;
  const articles = JSON.parse(data.textContent);
  if (!articles.length) return;
  const list = box.querySelector("ul");
  const plain = (text) => text.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  const SMALL = new Set(["les", "des", "une", "est", "pas", "sur", "dans", "pour", "avec", "the", "and"]);

  function update() {
    const words = plain(input.value).split(/[^a-z0-9\u0600-\u06ff]+/).filter((w) => w.length > 2 && !SMALL.has(w));
    const found = words.length
      ? articles
          .map((a) => ({ a, score: words.filter((w) => a.words.includes(w)).length }))
          .filter((x) => x.score > 0)
          .sort((x, y) => y.score - x.score)
          .slice(0, 3)
      : [];
    list.replaceChildren(
      ...found.map(({ a }) => {
        const li = document.createElement("li");
        const link = document.createElement("a");
        link.href = `/faq/${a.id}/`;
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = a.q;
        const team = document.createElement("small");
        team.textContent = a.team;
        li.append(link, team);
        return li;
      })
    );
    box.hidden = found.length === 0;
  }
  let timer;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(update, 150);
  });
  update();
})();
