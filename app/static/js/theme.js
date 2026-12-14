(function () {
  var STORAGE_KEY = "magazyn_theme";

  function getCurrentTheme() {
    var attr = document.documentElement.getAttribute("data-theme");
    return attr === "light" ? "light" : "dark";
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem(STORAGE_KEY, theme);
    } catch (e) {}
    updateToggleButton(theme);
  }

  function updateToggleButton(theme) {
    var btn = document.getElementById("mp-theme-toggle");
    if (!btn) return;
    if (theme === "dark") {
      btn.innerHTML = '<i class="fa fa-sun-o"></i><span>Jasny</span>';
      btn.setAttribute("title", "Przełącz na motyw jasny");
    } else {
      btn.innerHTML = '<i class="fa fa-moon-o"></i><span>Ciemny</span>';
      btn.setAttribute("title", "Przełącz na motyw ciemny");
    }
  }

  function injectToggleButton() {
    if (document.getElementById("mp-theme-toggle")) return;

    var navbarRight = document.querySelector(".navbar .navbar-right");
    if (!navbarRight) {
      navbarRight = document.querySelector(".navbar .navbar-nav");
    }
    if (!navbarRight) return;

    var li = document.createElement("li");
    li.className = "mp-theme-toggle-li";

    var btn = document.createElement("button");
    btn.type = "button";
    btn.id = "mp-theme-toggle";
    btn.className = "mp-theme-toggle-btn";
    btn.addEventListener("click", function () {
      var next = getCurrentTheme() === "dark" ? "light" : "dark";
      applyTheme(next);
    });

    li.appendChild(btn);
    navbarRight.insertBefore(li, navbarRight.firstChild);
    updateToggleButton(getCurrentTheme());
  }

  /* ------------------------------------------------------------------------
     Notyfikacje push (toast) dla zablokowanych zakładek i przycisków
     ------------------------------------------------------------------------ */
  function getToastContainer() {
    var container = document.getElementById("mp-toast-container");
    if (!container) {
      container = document.createElement("div");
      container.id = "mp-toast-container";
      container.setAttribute("role", "region");
      container.setAttribute("aria-live", "polite");
      container.setAttribute("aria-label", "Powiadomienia");
      document.body.appendChild(container);
    }
    return container;
  }

  function dismissToast(toast) {
    if (!toast || toast.dataset.dismissed === "1") return;
    toast.dataset.dismissed = "1";
    toast.classList.remove("mp-toast-visible");
    toast.classList.add("mp-toast-hiding");
    setTimeout(function () {
      if (toast.parentNode) {
        toast.parentNode.removeChild(toast);
      }
    }, 240);
  }

  function showAccessDeniedToast(label) {
    var container = getToastContainer();

    // Ogranicz stos do maksymalnie 3 widocznych powiadomień jednocześnie
    while (container.children.length >= 3) {
      dismissToast(container.firstElementChild);
      if (container.firstElementChild) {
        container.removeChild(container.firstElementChild);
      }
    }

    var toast = document.createElement("div");
    toast.className = "mp-toast";
    toast.setAttribute("role", "alert");

    var iconWrap = document.createElement("div");
    iconWrap.className = "mp-toast-icon";
    iconWrap.innerHTML = '<i class="fa fa-lock" aria-hidden="true"></i>';

    var body = document.createElement("div");
    body.className = "mp-toast-body";

    var title = document.createElement("div");
    title.className = "mp-toast-title";
    title.textContent = "Brak dostępu";

    var msg = document.createElement("div");
    msg.className = "mp-toast-msg";
    msg.textContent = label
      ? "Nie masz uprawnień do: „" + label + "”."
      : "Twoje konto nie posiada uprawnień do tej funkcji.";

    body.appendChild(title);
    body.appendChild(msg);

    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "mp-toast-close";
    closeBtn.setAttribute("aria-label", "Zamknij powiadomienie");
    closeBtn.innerHTML = "&times;";
    closeBtn.addEventListener("click", function () {
      dismissToast(toast);
    });

    var progress = document.createElement("div");
    progress.className = "mp-toast-progress";

    toast.appendChild(iconWrap);
    toast.appendChild(body);
    toast.appendChild(closeBtn);
    toast.appendChild(progress);
    container.appendChild(toast);

    requestAnimationFrame(function () {
      toast.classList.add("mp-toast-visible");
    });

    setTimeout(function () {
      dismissToast(toast);
    }, 4000);
  }

  window.mpShowAccessDeniedToast = showAccessDeniedToast;

  function triggerLockedFeedback(el, event) {
    event.preventDefault();
    event.stopPropagation();

    el.classList.remove("mp-locked-shake");
    void el.offsetWidth;
    el.classList.add("mp-locked-shake");

    var label = el.getAttribute("data-locked-label") || (el.textContent || "").trim();
    showAccessDeniedToast(label);
  }

  function bindLockedHandlers() {
    document.addEventListener("click", function (event) {
      var target = event.target && event.target.closest
        ? event.target.closest(".mp-locked-item")
        : null;
      if (!target) return;
      triggerLockedFeedback(target, event);
    });

    document.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" && event.key !== " ") return;
      var target = event.target && event.target.closest
        ? event.target.closest(".mp-locked-item")
        : null;
      if (!target) return;
      triggerLockedFeedback(target, event);
    });
  }

  function init() {
    injectToggleButton();
    bindLockedHandlers();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
