/*
 * editor.js — Visual certificate layout editor
 * =============================================
 * Works in template-image pixel coordinates; the canvas shows the
 * template scaled to fit, and every box is positioned at (value × scale).
 *
 * Elements:
 *   field  — text box bound to a spreadsheet column (fields[0] = recipient name)
 *   qr     — square QR code linking to the public certificate page
 *   code   — "Certificate ID: …" line
 *
 * Uses Pointer Events (mouse, touch, pen).  The server re-validates
 * everything; "Preview" asks the server to render a real row with the
 * exact same code that generates the final certificates.
 */
(function () {
    "use strict";

    var dataEl = document.getElementById("editorData");
    if (!dataEl) return;
    var data = JSON.parse(dataEl.textContent);
    var csrfToken = document.querySelector('meta[name="csrf-token"]').content;

    var IMG_W = data.image.width;
    var IMG_H = data.image.height;
    var SNAP_PX = 8; // screen pixels

    var $ = function (id) { return document.getElementById(id); };
    var canvas = $("canvas");
    var img = $("templateImg");
    var guideH = $("guideH");
    var guideV = $("guideV");

    var scale = 1;
    var previewRow = 0;
    var selected = { kind: "field", index: 0 };
    var boxes = { field: [], qr: null, code: null };

    // ── Fonts & palette ───────────────────────────────────────────
    var fontInfo = {};
    data.fonts.forEach(function (f) { fontInfo[f.name] = f; });

    // Preset palette: classic certificate inks plus brights.
    var SWATCHES = [
        "#000000", "#111827", "#374151", "#6b7280", "#ffffff",
        "#1e3a8a", "#1d4ed8", "#0e7490", "#0f766e", "#14532d",
        "#15803d", "#7f1d1d", "#b91c1c", "#9d174d", "#6b21a8",
        "#4c1d95", "#7c5c12", "#b8860b", "#d4af37", "#c0c0c0",
        "#cd7f32", "#92400e", "#ea580c", "#f59e0b", "#e11d48"
    ];

    // ── Layout normalisation ──────────────────────────────────────
    function clampNum(v, lo, hi, fallback) {
        v = Number(v);
        if (!isFinite(v)) v = fallback;
        return Math.min(hi, Math.max(lo, v));
    }

    function defaultField(column) {
        var size = Math.max(16, Math.round(IMG_H / 18));
        var height = Math.round(size * 1.6);
        var width = Math.round(IMG_W * 0.5);
        return {
            column: column, x: Math.round((IMG_W - width) / 2), y: Math.round(IMG_H * 0.6),
            width: width, height: height, font: "Inter", size: size,
            color: "#111827", align: "center", fit: true
        };
    }

    function normalise(raw) {
        raw = raw || {};
        var qrSize = Math.max(60, Math.round(IMG_H / 7));
        var codeSize = Math.max(10, Math.round(IMG_H / 60));
        var fields = (raw.fields && raw.fields.length ? raw.fields : [defaultField(0)]).map(function (f) {
            var d = defaultField(0);
            return {
                column: clampNum(f.column, 0, data.headers.length - 1, 0),
                x: clampNum(f.x, 0, IMG_W, d.x), y: clampNum(f.y, 0, IMG_H, d.y),
                width: clampNum(f.width, 10, IMG_W, d.width), height: clampNum(f.height, 10, IMG_H, d.height),
                font: fontInfo[f.font] ? f.font : "Inter",
                size: clampNum(f.size, 8, 400, d.size),
                color: /^#[0-9a-f]{6}$/i.test(f.color || "") ? f.color : "#111827",
                align: ["left", "center", "right"].indexOf(f.align) >= 0 ? f.align : "center",
                fit: f.fit !== false,
                bold: !!f.bold, italic: !!f.italic, uppercase: !!f.uppercase, shadow: !!f.shadow,
                spacing: clampNum(f.spacing, 0, 200, 0),
                outline: clampNum(f.outline, 0, 30, 0),
                outline_color: /^#[0-9a-f]{6}$/i.test(f.outline_color || "") ? f.outline_color : "#ffffff"
            };
        });
        var qr = raw.qr || {};
        var code = raw.code || {};
        return {
            fields: fields,
            qr: {
                enabled: !!qr.enabled,
                size: clampNum(qr.size, 40, Math.min(IMG_W, IMG_H), qrSize),
                x: clampNum(qr.x, 0, IMG_W, IMG_W - qrSize - 30),
                y: clampNum(qr.y, 0, IMG_H, IMG_H - qrSize - 30)
            },
            code: {
                enabled: code.enabled !== false,
                size: clampNum(code.size, 8, 100, codeSize),
                x: clampNum(code.x, 0, IMG_W, 20),
                y: clampNum(code.y, 0, IMG_H, IMG_H - codeSize - 20),
                color: /^#[0-9a-f]{6}$/i.test(code.color || "") ? code.color : "#646464"
            },
            email_column: (raw.email_column === null || raw.email_column === undefined || raw.email_column === "")
                ? null : clampNum(raw.email_column, 0, data.headers.length - 1, null),
            output_format: raw.output_format === "pdf" ? "pdf" : "png"
        };
    }

    var layout = normalise(data.layout);

    function serialise() {
        var r = Math.round;
        return {
            fields: layout.fields.map(function (f) {
                return {
                    column: f.column, x: r(f.x), y: r(f.y), width: r(f.width), height: r(f.height),
                    font: f.font, size: r(f.size), color: f.color, align: f.align, fit: f.fit,
                    bold: !!(f.bold && fontInfo[f.font].bold), italic: !!(f.italic && fontInfo[f.font].italic),
                    uppercase: f.uppercase, shadow: f.shadow, spacing: r(f.spacing),
                    outline: r(f.outline), outline_color: f.outline_color
                };
            }),
            qr: { enabled: layout.qr.enabled, size: r(layout.qr.size), x: r(layout.qr.x), y: r(layout.qr.y) },
            code: {
                enabled: layout.code.enabled, size: r(layout.code.size), x: r(layout.code.x),
                y: r(layout.code.y), color: layout.code.color
            },
            email_column: layout.email_column,
            output_format: layout.output_format
        };
    }

    // ── Geometry helpers ──────────────────────────────────────────
    function objFor(kind, index) {
        if (kind === "field") return layout.fields[index];
        return layout[kind];
    }

    function dims(kind, obj) {
        if (kind === "field") return { w: obj.width, h: obj.height };
        if (kind === "qr") return { w: obj.size, h: obj.size };
        var el = boxes.code;
        var w = el ? el.offsetWidth / scale : obj.size * 20;
        return { w: w, h: obj.size * 1.3 };
    }

    function clampObj(kind, obj) {
        var d = dims(kind, obj);
        obj.x = Math.min(Math.max(0, obj.x), Math.max(0, IMG_W - d.w));
        obj.y = Math.min(Math.max(0, obj.y), Math.max(0, IMG_H - d.h));
    }

    function sampleText(field) {
        var row = data.sampleRows[previewRow] || [];
        var text = (row[field.column] || "").trim();
        return text || data.headers[field.column] || "Text";
    }

    // ── DOM boxes ─────────────────────────────────────────────────
    function makeBox(kind, index) {
        var el = document.createElement("div");
        el.className = "el-box el-" + kind;
        el.tabIndex = 0;
        el.dataset.kind = kind;
        el.dataset.index = String(index);
        var content = document.createElement("span");
        content.className = "el-content";
        if (kind === "code") {
            el.appendChild(content);
        } else {
            // Clip text inside the box while the handles stay outside it.
            var clip = document.createElement("div");
            clip.className = "el-clip";
            clip.appendChild(content);
            el.appendChild(clip);
        }
        ["nw", "ne", "sw", "se"].forEach(function (corner) {
            var handle = document.createElement("span");
            handle.className = "el-handle el-handle-" + corner;
            handle.dataset.corner = corner;
            handle.setAttribute("aria-hidden", "true");
            el.appendChild(handle);
        });
        attachInteractions(el);
        canvas.appendChild(el);
        return el;
    }

    function rebuildBoxes() {
        Array.prototype.forEach.call(canvas.querySelectorAll(".el-box"), function (el) { el.remove(); });
        boxes.field = layout.fields.map(function (_, i) { return makeBox("field", i); });
        boxes.qr = makeBox("qr", 0);
        boxes.code = makeBox("code", 0);
        contentOf(boxes.qr).textContent = "QR";
        renderCanvas();
    }

    function contentOf(el) {
        return el.querySelector(".el-content");
    }

    function place(el, x, y, w, h) {
        el.style.left = (x * scale) + "px";
        el.style.top = (y * scale) + "px";
        if (w !== null) el.style.width = (w * scale) + "px";
        if (h !== null) el.style.height = (h * scale) + "px";
    }

    function applyShadow(c, f, px) {
        if (!f.shadow) {
            c.style.textShadow = "";
            return;
        }
        var off = Math.max(1, px * 0.05);
        c.style.textShadow = off + "px " + off + "px " + (px * 0.12) + "px rgba(0,0,0,0.43)";
    }

    function renderField(i) {
        var f = layout.fields[i];
        var el = boxes.field[i];
        var c = contentOf(el);
        var info = fontInfo[f.font] || {};
        place(el, f.x, f.y, f.width, f.height);
        c.parentElement.style.justifyContent = { left: "flex-start", center: "center", right: "flex-end" }[f.align];
        c.textContent = sampleText(f);
        c.style.fontFamily = '"' + f.font + '", "Noto Sans", sans-serif';
        c.style.color = f.color;
        c.style.fontWeight = f.bold && info.bold ? "700" : "400";
        c.style.fontStyle = f.italic && info.italic ? "italic" : "normal";
        c.style.textTransform = f.uppercase ? "uppercase" : "none";
        c.style.letterSpacing = (f.spacing * scale) + "px";
        var stroke = f.outline * scale;
        c.style.webkitTextStroke = stroke ? (2 * stroke) + "px " + f.outline_color : "";
        c.style.paddingLeft = c.style.paddingRight = stroke + "px";
        var px = f.size * scale;
        c.style.fontSize = px + "px";
        applyShadow(c, f, px);
        if (f.fit) {
            var guard = 0;
            var maxW = f.width * scale;
            while (c.offsetWidth > maxW && px > 3 && guard < 80) {
                px *= 0.92;
                c.style.fontSize = px + "px";
                applyShadow(c, f, px);
                guard++;
            }
        }
        el.setAttribute("aria-label", "Text field " + (i + 1) + ": " + data.headers[f.column]);
        el.classList.toggle("selected", selected.kind === "field" && selected.index === i);
    }

    function renderCanvas() {
        for (var i = 0; i < layout.fields.length; i++) renderField(i);

        var qr = layout.qr;
        boxes.qr.hidden = !qr.enabled;
        place(boxes.qr, qr.x, qr.y, qr.size, qr.size);
        boxes.qr.setAttribute("aria-label", "QR code");
        boxes.qr.classList.toggle("selected", selected.kind === "qr");

        var code = layout.code;
        boxes.code.hidden = !code.enabled;
        contentOf(boxes.code).textContent = "Certificate ID: 3fa85f64-5717-4562-b3fc-2c963f66afa6";
        contentOf(boxes.code).style.fontSize = (code.size * scale) + "px";
        contentOf(boxes.code).style.color = code.color;
        place(boxes.code, code.x, code.y, null, null);
        boxes.code.setAttribute("aria-label", "Certificate ID text");
        boxes.code.classList.toggle("selected", selected.kind === "code");

        $("layoutInput").value = JSON.stringify(serialise());
    }

    function updateScale() {
        if (!img.naturalWidth) return;
        scale = img.clientWidth / IMG_W;
        renderCanvas();
    }

    // ── Snapping guides ───────────────────────────────────────────
    function snap(kind, obj) {
        var d = dims(kind, obj);
        var tol = SNAP_PX / scale;
        var cx = obj.x + d.w / 2;
        var cy = obj.y + d.h / 2;
        var snappedV = Math.abs(cx - IMG_W / 2) < tol;
        var snappedH = Math.abs(cy - IMG_H / 2) < tol;
        if (snappedV) obj.x = IMG_W / 2 - d.w / 2;
        if (snappedH) obj.y = IMG_H / 2 - d.h / 2;
        guideV.style.left = (IMG_W / 2 * scale) + "px";
        guideH.style.top = (IMG_H / 2 * scale) + "px";
        guideV.classList.toggle("visible", snappedV);
        guideH.classList.toggle("visible", snappedH);
    }

    function hideGuides() {
        guideV.classList.remove("visible");
        guideH.classList.remove("visible");
    }

    // ── Resizing from any of the four corners ─────────────────────
    // The opposite corner stays fixed while the dragged one follows the pointer.
    function resizeFromCorner(kind, obj, start, corner, dx, dy) {
        var west = corner.indexOf("w") >= 0;
        var north = corner.indexOf("n") >= 0;

        if (kind === "field") {
            var left = start.ox, top = start.oy;
            var right = start.ox + start.w, bottom = start.oy + start.h;
            if (west) left = Math.min(Math.max(0, left + dx), right - 10);
            else right = Math.max(Math.min(IMG_W, right + dx), left + 10);
            if (north) top = Math.min(Math.max(0, top + dy), bottom - 10);
            else bottom = Math.max(Math.min(IMG_H, bottom + dy), top + 10);
            obj.x = left;
            obj.y = top;
            obj.width = right - left;
            obj.height = bottom - top;
            return;
        }

        // QR (square) and certificate ID (font size) scale uniformly.
        var growX = west ? -dx : dx;
        var growY = north ? -dy : dy;
        var anchorX = west ? start.ox + start.w : start.ox;
        var anchorY = north ? start.oy + start.h : start.oy;
        var roomX = west ? anchorX : IMG_W - anchorX;
        var roomY = north ? anchorY : IMG_H - anchorY;

        if (kind === "qr") {
            var size = Math.max(40, start.size + Math.max(growX, growY));
            size = Math.min(size, roomX, roomY);
            obj.size = size;
            obj.x = west ? anchorX - size : anchorX;
            obj.y = north ? anchorY - size : anchorY;
        } else if (kind === "code") {
            var factor = Math.max((start.h + growY) / start.h, (start.w + growX) / start.w);
            var newSize = Math.min(100, Math.max(8, start.size * factor));
            var ratio = newSize / start.size;
            var w = start.w * ratio, h = start.h * ratio;
            if (w > roomX || h > roomY) {
                ratio = Math.min(roomX / start.w, roomY / start.h);
                newSize = start.size * ratio;
                w = start.w * ratio;
                h = start.h * ratio;
            }
            obj.size = newSize;
            obj.x = west ? anchorX - w : anchorX;
            obj.y = north ? anchorY - h : anchorY;
            $("codeSize").value = Math.round(newSize);
        }
    }

    // ── Pointer & keyboard interactions ───────────────────────────
    function attachInteractions(el) {
        el.addEventListener("pointerdown", function (e) {
            if (e.button !== 0) return;
            e.preventDefault();
            var kind = el.dataset.kind;
            var index = Number(el.dataset.index);
            select(kind, index);
            el.focus({ preventScroll: true });

            var obj = objFor(kind, index);
            var corner = e.target.dataset.corner || null;
            var d0 = dims(kind, obj);
            var start = {
                x: e.clientX, y: e.clientY, ox: obj.x, oy: obj.y,
                w: d0.w, h: d0.h, size: obj.size
            };
            el.setPointerCapture(e.pointerId);
            el.classList.add("dragging");

            function onMove(ev) {
                var dx = (ev.clientX - start.x) / scale;
                var dy = (ev.clientY - start.y) / scale;
                if (corner) {
                    resizeFromCorner(kind, obj, start, corner, dx, dy);
                } else {
                    obj.x = start.ox + dx;
                    obj.y = start.oy + dy;
                    snap(kind, obj);
                    clampObj(kind, obj);
                }
                renderCanvas();
            }

            function onUp() {
                el.classList.remove("dragging");
                el.removeEventListener("pointermove", onMove);
                el.removeEventListener("pointerup", onUp);
                el.removeEventListener("pointercancel", onUp);
                hideGuides();
                renderCanvas();
                renderSidebar();
            }

            el.addEventListener("pointermove", onMove);
            el.addEventListener("pointerup", onUp);
            el.addEventListener("pointercancel", onUp);
        });

        el.addEventListener("keydown", function (e) {
            var kind = el.dataset.kind;
            var index = Number(el.dataset.index);
            var obj = objFor(kind, index);
            var step = e.shiftKey ? 10 : 1;
            var moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
            if (moves[e.key]) {
                e.preventDefault();
                obj.x += moves[e.key][0];
                obj.y += moves[e.key][1];
                clampObj(kind, obj);
                renderCanvas();
            } else if ((e.key === "Delete" || e.key === "Backspace") && kind === "field") {
                e.preventDefault();
                removeField(index);
            }
        });

        el.addEventListener("focus", function () {
            var kind = el.dataset.kind;
            var index = Number(el.dataset.index);
            if (selected.kind !== kind || selected.index !== index) select(kind, index);
        });
    }

    function select(kind, index) {
        selected = { kind: kind, index: index };
        renderCanvas();
        renderSidebar();
    }

    // ── Sidebar ───────────────────────────────────────────────────
    function fillSelect(sel, options, value) {
        sel.innerHTML = "";
        options.forEach(function (opt) {
            var o = document.createElement("option");
            o.value = String(opt.value);
            o.textContent = opt.label;
            sel.appendChild(o);
        });
        sel.value = String(value);
    }

    var columnOptions = data.headers.map(function (h, i) { return { value: i, label: h }; });

    function renderFieldList() {
        var list = $("fieldList");
        list.innerHTML = "";
        layout.fields.forEach(function (f, i) {
            var b = document.createElement("button");
            b.type = "button";
            b.className = "field-item" + (selected.kind === "field" && selected.index === i ? " active" : "");
            b.setAttribute("role", "option");
            b.setAttribute("aria-selected", String(selected.kind === "field" && selected.index === i));
            b.textContent = (i + 1) + ". " + data.headers[f.column] + (i === 0 ? " (recipient name)" : "");
            b.addEventListener("click", function () { select("field", i); });
            list.appendChild(b);
        });
        $("addField").disabled = layout.fields.length >= data.maxFields;
    }

    function renderSidebar() {
        renderFieldList();
        var isField = selected.kind === "field" && layout.fields[selected.index];
        $("fieldProps").hidden = !isField;
        $("noFieldHint").hidden = !!isField;
        if (isField) {
            var f = layout.fields[selected.index];
            $("fieldPropsTitle").textContent = "Field " + (selected.index + 1) + (selected.index === 0 ? " (recipient name)" : "");
            fillSelect($("fieldColumn"), columnOptions, f.column);
            $("fieldFont").value = f.font;
            if (window.FontPicker) window.FontPicker.sync(f.font);
            $("fieldSize").value = Math.round(f.size);
            $("fieldSizeRange").value = Math.round(f.size);
            $("fieldColor").value = f.color;
            $("fieldFit").checked = f.fit;
            var info = fontInfo[f.font] || {};
            Array.prototype.forEach.call(document.querySelectorAll(".style-btn"), function (b) {
                var style = b.dataset.style;
                var available = style === "bold" ? !!info.bold : style === "italic" ? !!info.italic : true;
                b.disabled = !available;
                var on = available && !!f[style];
                b.classList.toggle("active", on);
                b.setAttribute("aria-pressed", String(on));
            });
            $("styleHint").hidden = !!(info.bold && info.italic);
            $("styleHint").textContent = !info.bold && !info.italic
                ? "This font has no bold or italic version."
                : !info.bold ? "This font has no bold version." : "This font has no italic version.";
            $("fieldSpacing").value = Math.round(f.spacing);
            $("fieldSpacingRange").value = Math.round(f.spacing);
            $("fieldOutline").value = Math.round(f.outline);
            $("fieldOutlineRange").value = Math.round(f.outline);
            $("fieldOutlineColor").value = f.outline_color;
            $("outlineColorGroup").hidden = !f.outline;
            markSwatches("fieldColor", f.color);
            markSwatches("fieldOutlineColor", f.outline_color);
            Array.prototype.forEach.call(document.querySelectorAll(".align-btn"), function (b) {
                b.classList.toggle("active", b.dataset.align === f.align);
                b.setAttribute("aria-pressed", String(b.dataset.align === f.align));
            });
            $("removeField").disabled = layout.fields.length <= 1;
        }
        $("qrEnabled").checked = layout.qr.enabled;
        $("codeEnabled").checked = layout.code.enabled;
        $("codeOptions").hidden = !layout.code.enabled;
        $("codeSize").value = Math.round(layout.code.size);
        $("codeColor").value = layout.code.color;
        $("outputFormat").value = layout.output_format;
        $("emailColumn").value = layout.email_column === null ? "" : String(layout.email_column);
    }

    function currentField() {
        return selected.kind === "field" ? layout.fields[selected.index] : null;
    }

    function bindFieldInput(id, event, apply) {
        $(id).addEventListener(event, function (e) {
            var f = currentField();
            if (!f) return;
            apply(f, e.target);
            renderCanvas();
            if (id === "fieldColumn") renderFieldList();
        });
    }

    // Fonts grouped by category.  Options are not styled in their own font:
    // that would make the browser download every font file at once.
    (function fillFonts() {
        var sel = $("fieldFont");
        var groups = {};
        data.fonts.forEach(function (f) {
            if (!groups[f.category]) {
                groups[f.category] = document.createElement("optgroup");
                groups[f.category].label = f.category;
                sel.appendChild(groups[f.category]);
            }
            var o = document.createElement("option");
            o.value = f.name;
            var extras = [f.bold ? "B" : "", f.italic ? "I" : ""].filter(Boolean).join("/");
            o.textContent = f.name + (extras ? "  (" + extras + ")" : "");
            groups[f.category].appendChild(o);
        });
        sel.value = "Inter";
    })();

    function buildSwatches(container) {
        var target = $(container.dataset.swatches);
        SWATCHES.forEach(function (hex) {
            var b = document.createElement("button");
            b.type = "button";
            b.className = "swatch";
            b.style.backgroundColor = hex;
            b.title = hex;
            b.setAttribute("aria-label", "Colour " + hex);
            b.dataset.color = hex;
            b.addEventListener("click", function () {
                target.value = hex;
                target.dispatchEvent(new Event("input", { bubbles: true }));
            });
            container.appendChild(b);
        });
    }
    Array.prototype.forEach.call(document.querySelectorAll("[data-swatches]"), buildSwatches);

    // Eyedropper (Chrome/Edge): sample a colour straight from the design.
    if (window.EyeDropper) {
        Array.prototype.forEach.call(document.querySelectorAll("[data-eyedropper]"), function (btn) {
            btn.hidden = false;
            btn.addEventListener("click", function () {
                new window.EyeDropper().open().then(function (result) {
                    var target = $(btn.dataset.eyedropper);
                    target.value = result.sRGBHex;
                    target.dispatchEvent(new Event("input", { bubbles: true }));
                }).catch(function () { /* cancelled */ });
            });
        });
    }

    function markSwatches(id, value) {
        var container = document.querySelector('[data-swatches="' + id + '"]');
        if (!container) return;
        Array.prototype.forEach.call(container.children, function (b) {
            b.classList.toggle("active", b.dataset.color.toLowerCase() === String(value).toLowerCase());
        });
    }
    fillSelect($("emailColumn"), [{ value: "", label: "None, don't email" }].concat(columnOptions), "");
    // Guess the email column from header names.
    if (layout.email_column === null && !data.hasSavedLayout) {
        data.headers.forEach(function (h, i) {
            if (layout.email_column === null && /e-?mail/i.test(h)) layout.email_column = i;
        });
    }

    bindFieldInput("fieldColumn", "change", function (f, t) { f.column = Number(t.value); });
    bindFieldInput("fieldFont", "change", function (f, t) {
        f.font = t.value;
        renderSidebar();  // bold/italic availability depends on the font
    });
    bindFieldInput("fieldSize", "input", function (f, t) {
        f.size = clampNum(t.value, 8, 400, f.size);
        $("fieldSizeRange").value = f.size;
    });
    bindFieldInput("fieldSizeRange", "input", function (f, t) {
        f.size = Number(t.value);
        $("fieldSize").value = f.size;
    });
    bindFieldInput("fieldColor", "input", function (f, t) {
        f.color = t.value;
        markSwatches("fieldColor", t.value);
    });
    bindFieldInput("fieldFit", "change", function (f, t) { f.fit = t.checked; });
    bindFieldInput("fieldSpacing", "input", function (f, t) {
        f.spacing = clampNum(t.value, 0, 200, 0);
        $("fieldSpacingRange").value = f.spacing;
    });
    bindFieldInput("fieldSpacingRange", "input", function (f, t) {
        f.spacing = Number(t.value);
        $("fieldSpacing").value = f.spacing;
    });
    bindFieldInput("fieldOutline", "input", function (f, t) {
        f.outline = clampNum(t.value, 0, 30, 0);
        $("fieldOutlineRange").value = f.outline;
        $("outlineColorGroup").hidden = !f.outline;
    });
    bindFieldInput("fieldOutlineRange", "input", function (f, t) {
        f.outline = Number(t.value);
        $("fieldOutline").value = f.outline;
        $("outlineColorGroup").hidden = !f.outline;
    });
    bindFieldInput("fieldOutlineColor", "input", function (f, t) {
        f.outline_color = t.value;
        markSwatches("fieldOutlineColor", t.value);
    });

    Array.prototype.forEach.call(document.querySelectorAll(".style-btn"), function (b) {
        b.addEventListener("click", function () {
            var f = currentField();
            if (!f || b.disabled) return;
            f[b.dataset.style] = !f[b.dataset.style];
            renderCanvas();
            renderSidebar();
        });
    });

    Array.prototype.forEach.call(document.querySelectorAll(".align-btn"), function (b) {
        b.addEventListener("click", function () {
            var f = currentField();
            if (!f) return;
            f.align = b.dataset.align;
            renderCanvas();
            renderSidebar();
        });
    });

    function addField() {
        if (layout.fields.length >= data.maxFields) return;
        var base = currentField() || layout.fields[layout.fields.length - 1];
        var used = layout.fields.map(function (f) { return f.column; });
        var column = 0;
        for (var c = 0; c < data.headers.length; c++) {
            if (used.indexOf(c) < 0 && c !== layout.email_column) { column = c; break; }
        }
        var f = JSON.parse(JSON.stringify(base));
        f.column = column;
        f.size = Math.max(8, Math.round(base.size * 0.6));
        f.height = Math.max(10, Math.round(f.size * 1.6));
        f.y = Math.min(IMG_H - f.height, base.y + base.height + 10);
        layout.fields.push(f);
        rebuildBoxes();
        select("field", layout.fields.length - 1);
    }

    function removeField(index) {
        if (layout.fields.length <= 1) return;
        layout.fields.splice(index, 1);
        rebuildBoxes();
        select("field", Math.max(0, index - 1));
    }

    $("addField").addEventListener("click", addField);
    $("removeField").addEventListener("click", function () {
        if (selected.kind === "field") removeField(selected.index);
    });
    $("qrEnabled").addEventListener("change", function (e) {
        layout.qr.enabled = e.target.checked;
        clampObj("qr", layout.qr);
        renderCanvas();
    });
    $("codeEnabled").addEventListener("change", function (e) {
        layout.code.enabled = e.target.checked;
        $("codeOptions").hidden = !e.target.checked;
        renderCanvas();
    });
    $("codeSize").addEventListener("input", function (e) {
        layout.code.size = clampNum(e.target.value, 8, 100, layout.code.size);
        renderCanvas();
    });
    $("codeColor").addEventListener("input", function (e) {
        layout.code.color = e.target.value;
        renderCanvas();
    });
    $("outputFormat").addEventListener("change", function (e) {
        layout.output_format = e.target.value;
        renderCanvas();
    });
    $("emailColumn").addEventListener("change", function (e) {
        layout.email_column = e.target.value === "" ? null : Number(e.target.value);
        renderCanvas();
    });

    // ── Preview rows ──────────────────────────────────────────────
    var rowSelect = $("previewRow");
    fillSelect(rowSelect, data.sampleRows.map(function (row, i) {
        var name = (row[layout.fields[0].column] || "").trim() || "(empty)";
        return { value: i, label: "Row " + (i + 1) + ": " + name };
    }), 0);
    rowSelect.addEventListener("change", function () {
        previewRow = Number(rowSelect.value);
        renderCanvas();
        if (!$("previewPanel").hidden) requestPreview();
    });

    // ── Server-rendered preview ───────────────────────────────────
    var lastPreviewUrl = null;

    function requestPreview() {
        var btn = $("previewBtn");
        btn.disabled = true;
        btn.textContent = "Rendering…";
        var warnings = $("previewWarnings");
        fetch(data.previewUrl, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
            body: JSON.stringify({ layout: serialise(), row: previewRow })
        }).then(function (resp) {
            if (!resp.ok) {
                return resp.json().catch(function () { return {}; }).then(function (d) {
                    throw new Error(d.error || "Preview failed (" + resp.status + ").");
                });
            }
            var list = [];
            try { list = JSON.parse(resp.headers.get("X-Render-Warnings") || "[]"); } catch (e) { list = []; }
            return resp.blob().then(function (blob) { return { blob: blob, warnings: list }; });
        }).then(function (result) {
            if (lastPreviewUrl) URL.revokeObjectURL(lastPreviewUrl);
            lastPreviewUrl = URL.createObjectURL(result.blob);
            $("previewImg").src = lastPreviewUrl;
            warnings.innerHTML = "";
            result.warnings.forEach(function (w) {
                var li = document.createElement("li");
                li.textContent = w;
                warnings.appendChild(li);
            });
            $("previewPanel").hidden = false;
            $("previewPanel").scrollIntoView({ behavior: "smooth", block: "nearest" });
        }).catch(function (err) {
            warnings.innerHTML = "";
            var li = document.createElement("li");
            li.textContent = err.message;
            warnings.appendChild(li);
            $("previewPanel").hidden = false;
        }).finally(function () {
            btn.disabled = false;
            btn.textContent = "Preview exact output";
        });
    }

    $("previewBtn").addEventListener("click", requestPreview);
    $("closePreview").addEventListener("click", function () { $("previewPanel").hidden = true; });

    // ── Submit ────────────────────────────────────────────────────
    $("generateBtn").textContent = "Generate " + data.rowCount + " certificate" + (data.rowCount === 1 ? "" : "s");
    $("configForm").addEventListener("submit", function () {
        $("layoutInput").value = JSON.stringify(serialise());
        $("generateBtn").disabled = true;
        $("generateBtn").textContent = "Starting…";
    });

    // ── Init ──────────────────────────────────────────────────────
    rebuildBoxes();
    renderSidebar();
    if (img.complete && img.naturalWidth) updateScale();
    img.addEventListener("load", updateScale);
    window.addEventListener("resize", updateScale);
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(updateScale);
})();
