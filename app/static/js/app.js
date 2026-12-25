/*
 * app.js — Small progressive enhancements used on every page.
 * Kept out of templates so the Content-Security-Policy can forbid
 * inline scripts entirely.
 *
 *   [data-dismiss]          close button inside a flash message
 *   form[data-confirm]      ask for confirmation before submitting
 *   form[data-prompt-reason] also ask for an optional reason (revocation)
 *   form[data-busy-on-submit] disable the submit button while uploading
 *   [data-copy]             copy the attribute value to the clipboard
 *   [data-nav-toggle]       mobile navigation menu
 */
(function () {
    "use strict";

    document.addEventListener("click", function (e) {
        var dismiss = e.target.closest("[data-dismiss]");
        if (dismiss) {
            dismiss.parentElement.remove();
            return;
        }
        var copy = e.target.closest("[data-copy]");
        if (copy) {
            var text = copy.getAttribute("data-copy");
            var original = copy.textContent;
            var done = function () {
                copy.textContent = "Copied!";
                setTimeout(function () { copy.textContent = original; }, 1500);
            };
            if (navigator.clipboard) {
                navigator.clipboard.writeText(text).then(done, function () { window.prompt("Copy this link:", text); });
            } else {
                window.prompt("Copy this link:", text);
            }
            return;
        }
        var toggle = e.target.closest("[data-nav-toggle]");
        if (toggle) {
            var links = document.querySelector("[data-nav-links]");
            var open = links.classList.toggle("open");
            toggle.setAttribute("aria-expanded", String(open));
        }
    });

    document.addEventListener("submit", function (e) {
        var form = e.target;
        var message = form.getAttribute("data-confirm");
        if (message && !window.confirm(message)) {
            e.preventDefault();
            return;
        }
        if (form.hasAttribute("data-prompt-reason")) {
            var reason = window.prompt("Reason (optional, shown on the verification page):", "");
            if (reason === null) {
                e.preventDefault();
                return;
            }
            var input = form.querySelector('input[name="reason"]');
            if (input) input.value = reason.slice(0, 300);
        }
        if (form.hasAttribute("data-busy-on-submit")) {
            var btn = form.querySelector('[type="submit"]');
            if (btn) {
                btn.disabled = true;
                btn.textContent = "Uploading…";
            }
        }
    });
})();
