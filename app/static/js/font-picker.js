/*
 * font-picker.js — Visual font picker for the certificate editor
 * ===============================================================
 * Shows every font's name written in that font (small PNG previews the
 * server renders, ~2 KB each, lazy-loaded), grouped by category, with
 * search, category tabs and full keyboard support.
 *
 * The hidden <select id="fieldFont"> stays the source of truth: picking a
 * font sets its value and fires "change", so editor.js needs no changes
 * beyond calling window.FontPicker.sync(name) when the selection changes.
 */
(function () {
    "use strict";

    var dataEl = document.getElementById("editorData");
    var select = document.getElementById("fieldFont");
    if (!dataEl || !select) return;
    var fonts = JSON.parse(dataEl.textContent).fonts;

    var btn = document.getElementById("fontPickerBtn");
    var btnImg = document.getElementById("fontPickerImg");
    var btnName = document.getElementById("fontPickerName");
    var panel = document.getElementById("fontPickerPanel");
    var search = document.getElementById("fontSearch");
    var tabs = document.getElementById("fontTabs");
    var list = document.getElementById("fontList");

    var byName = {};
    fonts.forEach(function (f) { byName[f.name] = f; });
    var category = "All";
    var activeIndex = -1;

    // ── Category tabs ─────────────────────────────────────────────
    var categories = ["All"];
    fonts.forEach(function (f) {
        if (categories.indexOf(f.category) < 0) categories.push(f.category);
    });
    categories.forEach(function (c) {
        var t = document.createElement("button");
        t.type = "button";
        t.className = "font-tab" + (c === "All" ? " active" : "");
        t.textContent = c;
        t.dataset.category = c;
        t.addEventListener("click", function () {
            category = c;
            Array.prototype.forEach.call(tabs.children, function (x) {
                x.classList.toggle("active", x.dataset.category === c);
            });
            renderList();
            search.focus();
        });
        tabs.appendChild(t);
    });

    // ── List ──────────────────────────────────────────────────────
    function option(f) {
        var li = document.createElement("li");
        li.className = "font-option";
        li.setAttribute("role", "option");
        li.id = "font-opt-" + f.name.replace(/\W+/g, "-");
        li.dataset.font = f.name;
        li.setAttribute("aria-selected", String(select.value === f.name));
        if (select.value === f.name) li.classList.add("selected");

        var img = document.createElement("img");
        img.className = "font-preview";
        img.src = f.preview;
        img.alt = f.name;
        img.loading = "lazy";
        img.decoding = "async";
        li.appendChild(img);

        var meta = document.createElement("span");
        meta.className = "font-meta";
        if (f.bold) meta.appendChild(tag("B", "Has bold"));
        if (f.italic) meta.appendChild(tag("I", "Has italic"));
        li.appendChild(meta);

        li.addEventListener("mousedown", function (e) { e.preventDefault(); });
        li.addEventListener("click", function () { choose(f.name); });
        return li;
    }

    function tag(text, title) {
        var s = document.createElement("span");
        s.className = "font-tag";
        s.textContent = text;
        s.title = title;
        return s;
    }

    function visibleFonts() {
        var q = search.value.trim().toLowerCase();
        return fonts.filter(function (f) {
            return (category === "All" || f.category === category) &&
                (!q || f.name.toLowerCase().indexOf(q) >= 0 || f.category.toLowerCase().indexOf(q) >= 0);
        });
    }

    function renderList() {
        list.innerHTML = "";
        var shown = visibleFonts();
        var lastCat = null;
        shown.forEach(function (f) {
            if (category === "All" && f.category !== lastCat) {
                var h = document.createElement("li");
                h.className = "font-group";
                h.setAttribute("role", "presentation");
                h.textContent = f.category;
                list.appendChild(h);
                lastCat = f.category;
            }
            list.appendChild(option(f));
        });
        if (!shown.length) {
            var empty = document.createElement("li");
            empty.className = "font-empty";
            empty.textContent = "No fonts match “" + search.value + "”.";
            list.appendChild(empty);
        }
        var opts = options();
        activeIndex = Math.max(0, opts.findIndex(function (o) { return o.dataset.font === select.value; }));
        highlight(false);
    }

    function options() {
        return Array.prototype.slice.call(list.querySelectorAll(".font-option"));
    }

    function highlight(scroll) {
        var opts = options();
        opts.forEach(function (o, i) { o.classList.toggle("active", i === activeIndex); });
        var current = opts[activeIndex];
        if (current) {
            search.setAttribute("aria-activedescendant", current.id);
            if (scroll) current.scrollIntoView({ block: "nearest" });
        }
    }

    // ── Open / close / choose ─────────────────────────────────────
    function open() {
        if (btn.disabled) return;
        panel.hidden = false;
        btn.setAttribute("aria-expanded", "true");
        search.value = "";
        renderList();
        var sel = list.querySelector(".font-option.selected");
        if (sel) sel.scrollIntoView({ block: "center" });
        search.focus();
    }

    function close(returnFocus) {
        if (panel.hidden) return;
        panel.hidden = true;
        btn.setAttribute("aria-expanded", "false");
        if (returnFocus) btn.focus();
    }

    function choose(name) {
        select.value = name;
        select.dispatchEvent(new Event("change", { bubbles: true }));
        sync(name);
        close(true);
    }

    function sync(name) {
        var f = byName[name] || fonts[0];
        btnImg.src = f.preview;
        btnImg.alt = f.name;
        btnName.textContent = f.name;
        btn.title = f.name + " (" + f.category + ")";
    }

    btn.addEventListener("click", function () {
        if (panel.hidden) open();
        else close(true);
    });
    btn.addEventListener("keydown", function (e) {
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            open();
        }
    });
    search.addEventListener("input", function () {
        renderList();
        activeIndex = 0;
        highlight(true);
    });
    search.addEventListener("keydown", function (e) {
        var opts = options();
        if (e.key === "ArrowDown") {
            e.preventDefault();
            activeIndex = Math.min(opts.length - 1, activeIndex + 1);
            highlight(true);
        } else if (e.key === "ArrowUp") {
            e.preventDefault();
            activeIndex = Math.max(0, activeIndex - 1);
            highlight(true);
        } else if (e.key === "Enter") {
            e.preventDefault();
            if (opts[activeIndex]) choose(opts[activeIndex].dataset.font);
        } else if (e.key === "Escape") {
            e.preventDefault();
            close(true);
        } else if (e.key === "Tab") {
            close(false);
        }
    });
    document.addEventListener("pointerdown", function (e) {
        if (!panel.hidden && !document.getElementById("fontPicker").contains(e.target)) close(false);
    });

    sync(select.value || "Inter");
    window.FontPicker = { sync: sync };
})();
