// Article: reading progress, copy buttons
(function () {
  const bar = document.getElementById("reading-progress");
  const article = document.getElementById("article");
  if (bar && article) {
    const update = () => {
      const length = article.offsetTop + article.offsetHeight - window.innerHeight;
      bar.style.transform = `scaleX(${length > 0 ? Math.min(window.scrollY / length, 1) : 1})`;
    };
    window.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update);
    update();
  }

  async function copy(button, text) {
    const label = button.textContent;
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = "Copied";
    } catch {
      button.textContent = "Copy failed";
    }
    setTimeout(() => (button.textContent = label), 2000);
  }
  document.querySelectorAll(".copy-code").forEach((button) => {
    const code = button.closest(".code-block").querySelector("code");
    button.addEventListener("click", () => copy(button, code.textContent));
  });
  const link = document.getElementById("copy-url");
  if (link) link.addEventListener("click", () => copy(link, link.dataset.url));
})();

// Archive: search, filters, pagination. Without JavaScript every article is listed.
(function () {
  const form = document.getElementById("blog-filters");
  if (!form) return;
  const cards = [...document.querySelectorAll("#blog-list .blog-card")];
  const count = document.getElementById("blog-count");
  const pager = document.getElementById("pagination");
  const size = Number(form.dataset.pageSize);
  const query = new URLSearchParams(location.search);
  for (const name of ["q", "category", "tag"]) {
    form.elements[name].value = query.get(name) || "";
    if (form.elements[name].selectedIndex === -1) form.elements[name].value = "";
  }
  let page = Number(query.get("page")) || 1;

  function render() {
    const words = form.elements.q.value.toLowerCase().split(/\s+/).filter(Boolean);
    const category = form.elements.category.value;
    const tag = form.elements.tag.value;
    const matches = cards.filter(
      (card) =>
        words.every((word) => card.dataset.search.includes(word)) &&
        (!category || card.dataset.category === category) &&
        (!tag || card.dataset.tags.split("|").includes(tag))
    );
    const pages = Math.max(1, Math.ceil(matches.length / size));
    page = Math.min(Math.max(1, page), pages);
    const visible = new Set(matches.slice((page - 1) * size, page * size));
    cards.forEach((card) => (card.hidden = !visible.has(card)));
    count.textContent = matches.length ? `${matches.length} article${matches.length === 1 ? "" : "s"}` : "No articles match these filters";

    pager.hidden = pages === 1;
    pager.replaceChildren(
      ...Array.from({ length: pages }, (_, i) => {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = i + 1;
        button.setAttribute("aria-label", `Page ${i + 1}`);
        if (i + 1 === page) button.setAttribute("aria-current", "page");
        button.addEventListener("click", () => {
          page = i + 1;
          render();
          form.scrollIntoView({ block: "center" });
        });
        return button;
      })
    );

    const state = new URLSearchParams();
    for (const name of ["q", "category", "tag"]) if (form.elements[name].value) state.set(name, form.elements[name].value);
    if (page > 1) state.set("page", page);
    history.replaceState(null, "", state.size ? `?${state}` : location.pathname);
  }
  form.addEventListener("input", () => {
    page = 1;
    render();
  });
  form.addEventListener("submit", (event) => event.preventDefault());
  render();
})();
