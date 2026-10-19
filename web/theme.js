// Apply the saved theme before first paint (no flash). Default: dark.
(function () {
  try {
    var t = localStorage.getItem("pw-theme");
    if (t) document.documentElement.setAttribute("data-theme", t);
  } catch (e) {
    /* storage blocked: default theme */
  }
})();
