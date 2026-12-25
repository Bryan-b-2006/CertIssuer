/*
 * progress.js — Poll batch status while the background worker runs.
 */
(function () {
    "use strict";

    var card = document.getElementById("progressCard");
    if (!card) return;
    var url = card.getAttribute("data-status-url");
    var bar = document.getElementById("progressBar");
    var doneCount = document.getElementById("doneCount");
    var totalCount = document.getElementById("totalCount");
    var title = document.getElementById("mainTitle");
    var sub = document.getElementById("subTitle");
    var spinner = document.getElementById("spinner");
    var doneActions = document.getElementById("doneActions");
    var failedActions = document.getElementById("failedActions");
    var failures = 0;

    function show(state) {
        bar.max = Math.max(1, state.total);
        bar.value = state.done;
        doneCount.textContent = state.done;
        totalCount.textContent = state.total;

        if (state.status === "done") {
            card.classList.add("done");
            spinner.hidden = true;
            title.textContent = "All done!";
            sub.textContent = state.done + " certificate" + (state.done === 1 ? "" : "s") + " generated.";
            doneActions.hidden = false;
            setTimeout(function () { window.location.href = state.viewUrl; }, 1200);
            return false;
        }
        if (state.status === "failed") {
            card.classList.add("error");
            spinner.hidden = true;
            title.textContent = "Generation failed";
            sub.textContent = state.error || "Something went wrong.";
            failedActions.hidden = false;
            return false;
        }
        title.textContent = state.status === "queued" ? "Waiting for a worker…" : "Generating certificates…";
        return true;
    }

    function poll() {
        fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } })
            .then(function (r) {
                if (!r.ok) throw new Error(String(r.status));
                return r.json();
            })
            .then(function (state) {
                failures = 0;
                if (show(state)) setTimeout(poll, 1500);
            })
            .catch(function () {
                failures += 1;
                sub.textContent = "Connection lost — retrying…";
                setTimeout(poll, Math.min(15000, 1500 * Math.pow(2, failures)));
            });
    }

    if (card.getAttribute("data-status") !== "failed") poll();
    else spinner.hidden = true;
})();
