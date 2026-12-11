// fprime-sizer guide: theme toggle and the mobile menu. The pages work without it.
(function () {
  "use strict";
  const root = document.documentElement;
  const saved = localStorage.getItem("fprime-sizer-theme");
  if (saved) root.dataset.theme = saved;

  document.addEventListener("DOMContentLoaded", function () {
    const theme = document.getElementById("theme-btn");
    if (theme) theme.addEventListener("click", function () {
      const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
      root.dataset.theme = dark ? "light" : "dark";
      localStorage.setItem("fprime-sizer-theme", root.dataset.theme);
    });
    const menu = document.getElementById("menu-btn");
    if (menu) menu.addEventListener("click", function () {
      const open = document.body.classList.toggle("nav-open");
      menu.setAttribute("aria-expanded", open ? "true" : "false");
    });
    document.querySelectorAll(".sidebar a").forEach(function (a) {
      a.addEventListener("click", function () { document.body.classList.remove("nav-open"); });
    });
  });
})();
