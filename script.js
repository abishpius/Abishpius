// Navigation menu, active section, theme, contact form and the hidden code.
(function () {
  const root = document.documentElement;
  const menu = document.getElementById("nav-menu");
  const burger = document.getElementById("hamburger");
  const setMenu = (open) => {
    menu.classList.toggle("active", open);
    burger.classList.toggle("active", open);
    burger.setAttribute("aria-expanded", open);
  };
  burger.addEventListener("click", () => setMenu(!menu.classList.contains("active")));
  menu.addEventListener("click", (event) => event.target.closest("a") && setMenu(false));
  document.addEventListener("keydown", (event) => event.key === "Escape" && setMenu(false));

  // Mark the section being read. Only the home page has links to its own sections.
  const links = new Map([...menu.querySelectorAll('a[href^="#"]')].map((link) => [link.hash.slice(1), link]));
  if (links.size) {
    const watcher = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) links.get(entry.target.id)?.classList.toggle("active", entry.isIntersecting);
      },
      { rootMargin: "-40% 0px -59% 0px" }
    );
    document.querySelectorAll("section[id]").forEach((section) => watcher.observe(section));
  }

  const toggle = document.getElementById("theme-toggle");
  const icon = toggle.querySelector("i");
  const showIcon = () => (icon.className = root.dataset.theme === "dark" ? "fas fa-sun" : "fas fa-moon");
  toggle.addEventListener("click", () => {
    root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
    localStorage.setItem("theme", root.dataset.theme);
    showIcon();
  });
  showIcon();

  // The form has no server; it hands the message to the visitor's email app.
  const form = document.querySelector(".contact-form form");
  if (form) {
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const { name, email, subject, message } = Object.fromEntries(new FormData(form));
      const body = `Name: ${name}\nEmail: ${email}\n\nMessage:\n${message}`;
      window.location.href = `mailto:abishpius@gmail.com?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
      const button = form.querySelector("button");
      const label = button.textContent;
      button.textContent = "Opening your email app";
      setTimeout(() => (button.textContent = label), 4000);
    });
  }

  document.getElementById("year").textContent = new Date().getFullYear();

  // Easter egg: Konami code
  const code = "ArrowUp ArrowUp ArrowDown ArrowDown ArrowLeft ArrowRight ArrowLeft ArrowRight KeyB KeyA";
  let keys = [];
  document.addEventListener("keydown", (event) => {
    keys = [...keys, event.code].slice(-10);
    if (keys.join(" ") !== code) return;
    document.body.animate([{ filter: "hue-rotate(0deg)" }, { filter: "hue-rotate(360deg)" }], { duration: 2000, iterations: 3 });
  });
})();
