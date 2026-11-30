// Small progressive enhancements. Every page works without JavaScript.
(function () {
  "use strict";

  // Toasts: dismiss on click, fade out after a few seconds.
  document.querySelectorAll(".toast").forEach(function (toast, i) {
    var close = function () {
      toast.classList.add("toast-out");
      setTimeout(function () { toast.remove(); }, 300);
    };
    toast.querySelector(".toast-close").addEventListener("click", close);
    setTimeout(close, 5000 + i * 400);
  });

  // Show/hide toggle on password inputs.
  document.querySelectorAll('input[type="password"]').forEach(function (input) {
    var wrap = document.createElement("div");
    wrap.className = "pw-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    var btn = document.createElement("button");
    btn.type = "button"; btn.className = "pw-toggle"; btn.textContent = "Show";
    btn.setAttribute("aria-label", "Show password");
    btn.addEventListener("click", function () {
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.textContent = show ? "Hide" : "Show";
      btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
    });
    wrap.appendChild(btn);
  });

  // Buttons show a spinner while their form submits.
  document.querySelectorAll("form").forEach(function (form) {
    form.addEventListener("submit", function () {
      var btn = form.querySelector("button[type=submit][data-loading]");
      if (btn) {
        btn.classList.add("is-loading");
        btn.setAttribute("aria-busy", "true");
        btn.textContent = btn.dataset.loading;
      }
    });
  });

  // Reveal-on-scroll for elements marked .reveal.
  var revealables = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window && revealables.length) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
      });
    }, { threshold: 0.12 });
    revealables.forEach(function (el) { io.observe(el); });
  } else {
    revealables.forEach(function (el) { el.classList.add("in"); });
  }

  // Results: show a skeleton while the matching runs, then swap in the results.
  var slot = document.querySelector("[data-results-url]");
  if (slot) {
    var started = Date.now();
    var steps = slot.querySelectorAll(".match-steps li");
    var stepIndex = 0;
    var ticker = setInterval(function () {
      if (stepIndex < steps.length) { steps[stepIndex].classList.add("done"); stepIndex++; }
    }, 260);
    fetch(slot.dataset.resultsUrl, { headers: { "X-Requested-With": "fetch" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (html) {
        // Keep the skeleton up long enough to read the steps (~1s), no longer.
        var wait = Math.max(0, 1100 - (Date.now() - started));
        setTimeout(function () {
          clearInterval(ticker);
          slot.innerHTML = html;
          slot.classList.add("loaded");
          slot.querySelectorAll(".fit-bar span").forEach(function (bar) {
            var w = bar.dataset.width; bar.style.width = "0";
            requestAnimationFrame(function () { requestAnimationFrame(function () { bar.style.width = w + "%"; }); });
          });
        }, wait);
      })
      .catch(function () {
        clearInterval(ticker);
        slot.innerHTML = '<div class="alert alert-error">Could not load matches. <a href="' +
          slot.dataset.resultsUrl + '">Open them directly</a>.</div>';
      });
  }
})();
