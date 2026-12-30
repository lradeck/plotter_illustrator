var cs = new CSInterface();
var nodeRequire = window.nodeRequire;
var PYTHON = "C:/Users/Leon/AppData/Local/Programs/Python/Python38/python.exe";
var PLOTTER_PY = "C:/Users/Leon/Downloads/doublecut/plotter/send_job.py";
var COLORS_FILE = "C:/Users/Leon/Downloads/doublecut/colors.json";
var CONFIG_FILE = "C:/Users/Leon/Downloads/doublecut/configurations.json";
var CONNECTION_FILE = "C:/Users/Leon/Downloads/doublecut/connection.json";
var LOG_FILE = "C:/Users/Leon/Downloads/doublecut/panel.log";
var MATERIALS_FILE = "C:/Users/Leon/Downloads/doublecut/materials.yaml";
var HISTORY_FILE = "C:/Users/Leon/Downloads/doublecut/history.json";
var NOTES_FILE = "C:/Users/Leon/Downloads/doublecut/notes.json";
var SQUARE_FIELDS = [
    "force-min", "force-max", "force-step",
    "speed-min", "speed-max", "speed-step",
    "pass-min", "pass-max", "pass-step",
    "y-axis", "travel", "pen", "pen-speed", "square-offset", "overcut", "steg",
    "square-size", "gap-min", "gap-max", "gap-step"
];
var EDITOR_PAIRS = [
    ["cfg-force", "force"],
    ["cfg-speed", "speed"],
    ["cfg-travel-set", "travel-set"],
    ["cfg-passes", "passes"],
    ["cfg-depth", "depth"],
    ["cfg-offset", "offset"],
    ["cfg-holder", "holder"],
    ["cfg-mode", "mode"]
];
var ANGLE_OFFSET = { "30": "0.25", "45": "0.30", "60": "0.40" };

var busy = false;
var fieldsDirty = false;
var plotJobs = [];
var historyOpen = "";
var library = [];
var configs = [];
var colors = [];
var selected = -1;
var statusEl = document.getElementById("status");
var listEl = document.getElementById("colors");

function setStatus(text) {
    statusEl.textContent = text;
    if (text) logLine("status " + text);
}

function logLine(message) {
    try {
        if (!nodeRequire) return;
        var fs = nodeRequire("fs");
        var stamp = new Date();
        var line = stamp.getFullYear() + "-" + pad(stamp.getMonth() + 1) + "-" + pad(stamp.getDate())
            + " " + pad(stamp.getHours()) + ":" + pad(stamp.getMinutes()) + ":" + pad(stamp.getSeconds())
            + " panel " + message + "\n";
        fs.appendFileSync(LOG_FILE, line);
        var size = fs.statSync(LOG_FILE).size;
        if (size > 180000) {
            var text = fs.readFileSync(LOG_FILE, "utf8");
            text = text.slice(-120000);
            var cut = text.indexOf("\n");
            if (cut >= 0) text = text.slice(cut + 1);
            fs.writeFileSync(LOG_FILE, text);
        }
    } catch (eLog) {}
}

function pad(n) {
    return (n < 10 ? "0" : "") + n;
}

function jsString(text) {
    return "\"" + String(text).replace(/\\/g, "/").replace(/"/g, "\\\"") + "\"";
}

function unwrap(value) {
    var msg = String(value == null ? "" : value);
    if (msg.charAt(0) === "\"" && msg.charAt(msg.length - 1) === "\"") {
        msg = msg.substring(1, msg.length - 1);
    }
    return msg;
}

function stayChecked(id) {
    var el = document.getElementById(id);
    return !!(el && el.getAttribute("aria-pressed") === "true");
}

function setStayChecked(id, on) {
    var el = document.getElementById(id);
    if (!el) return;
    var yes = !!on;
    el.setAttribute("aria-pressed", yes ? "true" : "false");
    el.textContent = yes ? "Ja" : "Nein";
    el.className = yes ? "toggle on" : "toggle";
}

function numberValue(id, fallback) {
    var n = parseFloat(String(document.getElementById(id).value).replace(",", "."));
    return isNaN(n) ? fallback : n;
}

function intField(id) {
    var n = parseInt(document.getElementById(id).value, 10);
    return isNaN(n) ? null : n;
}

var feedRunning = false;

function setFeedAbort(live) {
    var abort = document.getElementById("feed-abort");
    if (!abort) return;
    if (live) {
        abort.disabled = false;
        abort.removeAttribute("disabled");
    } else {
        abort.disabled = true;
    }
}

function setBusy(value) {
    busy = value;
    var buttons = document.querySelectorAll("button");
    var i;
    for (i = 0; i < buttons.length; i++) {
        if (buttons[i].id === "feed-abort" || buttons[i].id === "busy-abort") continue;
        buttons[i].disabled = value;
    }
    setFeedAbort(value && feedRunning);
    if (!value) hideProgress();
}

var progressTimer = null;

function progressFile() {
    return "C:/Users/Leon/Downloads/doublecut/progress.txt";
}

function writeProgress(fraction, label) {
    var fs = nodeRequire("fs");
    try {
        fs.writeFileSync(progressFile(), String(fraction) + "\n" + (label || ""));
    } catch (eProg) {}
    readProgress();
}

function showProgress(title) {
    var screen = document.getElementById("busy-screen");
    var bar = document.getElementById("busy-bar");
    if (!screen || !bar) return;
    document.getElementById("busy-title").textContent = title || "Arbeitet";
    document.getElementById("busy-detail").textContent = "Startet...";
    document.getElementById("busy-pct").textContent = "";
    bar.style.width = "";
    bar.className = "busy-bar unknown";
    screen.className = "busy-screen open";
    writeProgress(0, "Startet...");
    if (progressTimer) clearInterval(progressTimer);
    progressTimer = setInterval(readProgress, 180);
}

function readProgress() {
    var fs = nodeRequire("fs");
    var text, lines, frac, bar, pct;
    bar = document.getElementById("busy-bar");
    if (!bar) return;
    try {
        text = fs.readFileSync(progressFile(), "utf8");
    } catch (eRead) {
        return;
    }
    lines = String(text).split(/\r?\n/);
    frac = parseFloat(lines[0]);
    if (!isNaN(frac) && frac > 0) {
        if (frac > 1) frac = 1;
        pct = Math.round(frac * 100);
        bar.className = "busy-bar";
        bar.style.width = pct + "%";
        document.getElementById("busy-pct").textContent = pct + "%";
    }
    if (lines.length > 1 && lines[1]) document.getElementById("busy-detail").textContent = lines[1];
}

function hideProgress() {
    if (progressTimer) clearInterval(progressTimer);
    progressTimer = null;
    var screen = document.getElementById("busy-screen");
    if (screen) screen.className = "busy-screen";
}

function runTracked(title, call, handle) {
    setBusy(true);
    showProgress(title);
    evalHost(call, function (msg) {
        handle(msg);
        writeProgress(1, "Fertig");
        refreshColors(function () { setBusy(false); });
    });
}

function runPython(args, done) {
    var execFile = nodeRequire("child_process").execFile;
    logLine("python " + args.slice(1, 6).join(" "));
    execFile(PYTHON, args, { windowsHide: true }, function (err, stdout, stderr) {
        if (err) {
            logLine("python ERR " + String(stderr || err.message || "Python-Fehler").slice(0, 500));
            done(String(stderr || err.message || "Python-Fehler"));
        } else {
            logLine("python ok");
            done(null, stdout || "");
        }
    });
}

var evalQueue = [];
var evalRunning = false;

function evalHost(call, done) {
    evalQueue.push({ call: call, done: done });
    pumpEval();
}

function pumpEval() {
    var item;
    if (evalRunning || !evalQueue.length) return;
    evalRunning = true;
    item = evalQueue.shift();
    cs.evalScript(item.call, function (result) {
        var msg = unwrap(result);
        if (item.call.indexOf("sweepEmptyLayers") !== 0 || (msg.indexOf("ok 0") !== 0 && msg !== "nodoc")) {
            logLine("eval " + item.call.slice(0, 220) + " -> " + String(msg).slice(0, 300));
        }
        evalRunning = false;
        item.done(msg);
        pumpEval();
    });
}

function tempPath(name) {
    var os = nodeRequire("os");
    var path = nodeRequire("path");
    return path.join(os.tmpdir(), name);
}

function rgbKey(rgb) {
    return Math.round(rgb[0]) + "," + Math.round(rgb[1]) + "," + Math.round(rgb[2]);
}

function loadLibrary() {
    var fs = nodeRequire("fs");
    if (!fs.existsSync(COLORS_FILE)) return [];
    try {
        var data = JSON.parse(fs.readFileSync(COLORS_FILE, "utf8"));
        return Array.isArray(data) ? data : [];
    } catch (e) {
        return [];
    }
}

function saveLibrary() {
    var fs = nodeRequire("fs");
    fs.writeFileSync(COLORS_FILE, JSON.stringify(library));
}

function loadConfigs() {
    var fs = nodeRequire("fs");
    if (!fs.existsSync(CONFIG_FILE)) return [];
    try {
        var data = JSON.parse(fs.readFileSync(CONFIG_FILE, "utf8"));
        if (!Array.isArray(data)) return [];
        var kept = [];
        var i;
        for (i = 0; i < data.length; i++) {
            if (data[i] && data[i].name && data[i].values) kept.push(data[i]);
        }
        return kept;
    } catch (e) {
        logLine("configs ERR " + (e && e.message ? e.message : e));
        return [];
    }
}

function writeConfigs() {
    var fs = nodeRequire("fs");
    fs.writeFileSync(CONFIG_FILE, JSON.stringify(configs, null, 2));
}

function configName() {
    return document.getElementById("config-name").value.replace(/^\s+|\s+$/g, "");
}

function findConfig(name) {
    var i;
    for (i = 0; i < configs.length; i++) {
        if (configs[i].name === name) return i;
    }
    return -1;
}

function selectedConfigName() {
    return document.getElementById("config-list").value;
}

function colorMaterialName() {
    var el = document.getElementById("color-config");
    return el ? el.value : "";
}

function showCurrentMaterial() {
    var nameEl = document.getElementById("material-current");
    if (nameEl) nameEl.textContent = colorMaterialName();
}

function defaultOriginAnchor(name) {
    return String(name || "").replace(/^\s+|\s+$/g, "").toLowerCase() === "feed" ? "bottom-left" : "top-left";
}

function applyOriginDefault() {
    var el = document.getElementById("origin-anchor");
    if (el) el.value = defaultOriginAnchor(colorMaterialName());
}

function jobAnchor() {
    var el = document.getElementById("origin-anchor");
    return el && el.value === "bottom-left" ? "bottom-left" : "top-left";
}

function onMaterialChoice() {
    showCurrentMaterial();
    applyOriginDefault();
}

var configCreating = false;

function materialFromEditor() {
    var mode = document.getElementById("cfg-mode").value;
    var laps = readLaps("cfg-").map(function (lap) {
        var rounded = roundLap(lap);
        return {
            force: String(rounded.force),
            speed: String(rounded.speed),
            travel: String(rounded.travel),
            holder: rounded.holder,
            offset: String(rounded.offset)
        };
    });
    var first = laps[0];
    return {
        holder: document.getElementById("cfg-holder").value,
        force: first.force,
        speed: first.speed,
        "travel-set": first.travel,
        passes: String(laps.length),
        laps: laps,
        depth: document.getElementById("cfg-depth").value,
        offset: offsetText("cfg-offset"),
        angle: document.getElementById("cfg-angle").value,
        mode: mode,
        stay: stayChecked("cfg-stay") ? "1" : "0"
    };
}

function offsetText(id) {
    var text = String(document.getElementById(id).value).replace(",", ".").replace(/^\s+|\s+$/g, "");
    if (text === "" || isNaN(parseFloat(text))) return "0.35";
    return text;
}

function passCount(id) {
    var n = parseInt(document.getElementById(id).value, 10);
    if (isNaN(n) || n < 1) return 1;
    if (n > 12) return 12;
    return n;
}

function passFieldId(prefix, kind, index) {
    var base = kind === "travel"
        ? (index === 1 ? "travel-set" : "travel-" + index)
        : (index === 1 ? kind : kind + "-" + index);
    return (prefix || "") + base;
}

function readLaps(prefix) {
    var count = passCount(prefix ? prefix + "passes" : "passes");
    var laps = [];
    var i, forceEl, speedEl, travelEl, holderEl, offsetEl, prev;
    for (i = 1; i <= count; i++) {
        forceEl = document.getElementById(passFieldId(prefix, "force", i));
        speedEl = document.getElementById(passFieldId(prefix, "speed", i));
        travelEl = document.getElementById(passFieldId(prefix, "travel", i));
        holderEl = document.getElementById(passFieldId(prefix, "holder", i));
        offsetEl = document.getElementById(passFieldId(prefix, "offset", i));
        prev = laps.length ? laps[laps.length - 1] : { force: "20", speed: "20", travel: "20", holder: "left", offset: "0.35" };
        if (!forceEl || !speedEl || !travelEl) {
            laps.push({ force: prev.force, speed: prev.speed, travel: prev.travel, holder: prev.holder, offset: prev.offset });
        } else {
            laps.push({
                force: String(forceEl.value).replace(",", "."),
                speed: String(speedEl.value).replace(",", "."),
                travel: String(travelEl.value).replace(",", "."),
                holder: holderEl ? (holderEl.value === "right" ? "right" : "left") : prev.holder,
                offset: offsetEl ? String(offsetEl.value).replace(",", ".") : prev.offset
            });
        }
    }
    return laps;
}

function angleIdForOffset(offsetId) {
    if (offsetId === "cfg-offset") return "cfg-angle";
    if (offsetId.indexOf("cfg-offset-") === 0) return "cfg-angle-" + offsetId.substring("cfg-offset-".length);
    if (offsetId.indexOf("offset-") === 0) return "angle-" + offsetId.substring("offset-".length);
    return "angle";
}

function offsetIdForAngle(angleId) {
    if (angleId === "cfg-angle") return "cfg-offset";
    if (angleId.indexOf("cfg-angle-") === 0) return "cfg-offset-" + angleId.substring("cfg-angle-".length);
    if (angleId.indexOf("angle-") === 0) return "offset-" + angleId.substring("angle-".length);
    return "offset";
}

function bindPassInput(input, kind) {
    if (kind === "holder") {
        input.addEventListener("change", function () {
            scheduleColorApply();
            markDirty();
        });
        return;
    }
    if (kind === "angle") {
        input.addEventListener("change", function () {
            applyAngle(input.id, offsetIdForAngle(input.id));
            scheduleColorApply();
            markDirty();
        });
        return;
    }
    if (kind === "offset") {
        input.addEventListener("input", scheduleColorApply);
        input.addEventListener("blur", function () {
            var n = parseFloat(String(input.value).replace(",", "."));
            if (!isNaN(n)) input.value = String(Math.round(n * 1000) / 1000);
            syncAngleFrom(input.id, angleIdForOffset(input.id));
            flushColorApply();
        });
        return;
    }
    input.addEventListener("input", scheduleColorApply);
    input.addEventListener("blur", function () {
        var note = kind === "speed" ? fractionNote(input.id, "Speed") : (kind === "travel" ? fractionNote(input.id, "Travel speed") : "");
        var n = numberValue(input.id, NaN);
        if (!isNaN(n)) input.value = String(Math.round(n));
        flushColorApply();
        if (note) setStatus(note);
    });
}

function passSelect(id, options, value) {
    var select = document.createElement("select");
    var i, option;
    select.id = id;
    select.className = "pass-field";
    for (i = 0; i < options.length; i++) {
        option = document.createElement("option");
        option.value = options[i][0];
        option.textContent = options[i][1];
        select.appendChild(option);
    }
    select.value = value;
    return select;
}

function passCard(prefix, index, lap) {
    var card = document.createElement("div");
    var title = document.createElement("div");
    var kinds = [["force", "Force"], ["speed", "Speed"], ["travel", "Travel speed"]];
    var i, label, input, kind, fallback, holder, offsetWrap, angle;
    card.className = "pass-card";
    title.className = "pass-title";
    title.textContent = "Pass " + index;
    card.appendChild(title);
    fallback = lap || { force: "20", speed: "20", travel: "20", holder: "left", offset: "0.35" };
    label = document.createElement("label");
    holder = passSelect(passFieldId(prefix, "holder", index), [["left", "Left"], ["right", "Right"]], fallback.holder === "right" ? "right" : "left");
    label.setAttribute("for", holder.id);
    label.textContent = "Holder";
    card.appendChild(label);
    card.appendChild(holder);
    if (!prefix) bindPassInput(holder, "holder");
    label = document.createElement("label");
    label.textContent = "Offset";
    offsetWrap = document.createElement("div");
    offsetWrap.className = "pair";
    angle = passSelect(passFieldId(prefix, "angle", index), [["", "°"], ["30", "30°"], ["45", "45°"], ["60", "60°"]], "");
    angle.className = "angle pass-field";
    input = document.createElement("input");
    input.id = passFieldId(prefix, "offset", index);
    input.className = "pass-field";
    input.value = fallback.offset != null ? fallback.offset : "0.35";
    label.setAttribute("for", input.id);
    offsetWrap.appendChild(angle);
    offsetWrap.appendChild(input);
    card.appendChild(label);
    card.appendChild(offsetWrap);
    angle.addEventListener("change", function () {
        applyAngle(angle.id, input.id);
        if (!prefix) {
            scheduleColorApply();
            markDirty();
        }
    });
    if (!prefix) bindPassInput(input, "offset");
    angle.value = angleForOffset(input.value);
    for (i = 0; i < kinds.length; i++) {
        kind = kinds[i][0];
        label = document.createElement("label");
        input = document.createElement("input");
        input.id = passFieldId(prefix, kind, index);
        input.className = "pass-field";
        input.value = fallback[kind] != null ? fallback[kind] : "";
        label.setAttribute("for", input.id);
        label.textContent = kinds[i][1];
        if (!prefix) bindPassInput(input, kind);
        card.appendChild(label);
        card.appendChild(input);
    }
    return card;
}

function renderPassRows(prefix) {
    var box = document.getElementById(prefix ? prefix + "pass-rows" : "pass-rows");
    if (!box) return;
    var count = passCount(prefix ? prefix + "passes" : "passes");
    var kept = readLaps(prefix);
    var i;
    box.innerHTML = "";
    for (i = 2; i <= count; i++) box.appendChild(passCard(prefix, i, kept[i - 1] || kept[kept.length - 1]));
}

function applyLaps(list, prefix) {
    var passesId = prefix ? prefix + "passes" : "passes";
    var i, lap;
    if (!list || !list.length) {
        renderPassRows(prefix);
        return;
    }
    document.getElementById(passesId).value = String(list.length);
    document.getElementById(passFieldId(prefix, "force", 1)).value = list[0].force;
    document.getElementById(passFieldId(prefix, "speed", 1)).value = list[0].speed;
    document.getElementById(passFieldId(prefix, "travel", 1)).value = list[0].travel;
    if (document.getElementById(passFieldId(prefix, "holder", 1)) && list[0].holder) {
        document.getElementById(passFieldId(prefix, "holder", 1)).value = list[0].holder === "right" ? "right" : "left";
    }
    if (document.getElementById(passFieldId(prefix, "offset", 1)) && list[0].offset != null) {
        document.getElementById(passFieldId(prefix, "offset", 1)).value = list[0].offset;
        syncAngleFrom(passFieldId(prefix, "offset", 1), passFieldId(prefix, "angle", 1));
    }
    renderPassRows(prefix);
    for (i = 1; i < list.length; i++) {
        lap = list[i];
        if (document.getElementById(passFieldId(prefix, "force", i + 1))) {
            document.getElementById(passFieldId(prefix, "force", i + 1)).value = lap.force;
            document.getElementById(passFieldId(prefix, "speed", i + 1)).value = lap.speed;
            document.getElementById(passFieldId(prefix, "travel", i + 1)).value = lap.travel;
            if (document.getElementById(passFieldId(prefix, "holder", i + 1))) {
                document.getElementById(passFieldId(prefix, "holder", i + 1)).value = lap.holder === "right" ? "right" : "left";
            }
            if (document.getElementById(passFieldId(prefix, "offset", i + 1))) {
                document.getElementById(passFieldId(prefix, "offset", i + 1)).value = lap.offset != null ? lap.offset : "";
                syncAngleFrom(passFieldId(prefix, "offset", i + 1), passFieldId(prefix, "angle", i + 1));
            }
        }
    }
}

function roundLap(lap) {
    var force = Math.round(parseFloat(lap.force));
    var speed = Math.round(parseFloat(lap.speed));
    var travel = Math.round(parseFloat(lap.travel));
    var offset = parseFloat(String(lap.offset == null ? "" : lap.offset).replace(",", "."));
    return {
        force: isNaN(force) ? 20 : force,
        speed: isNaN(speed) ? 20 : speed,
        travel: isNaN(travel) ? 20 : travel,
        holder: lap.holder === "right" ? "right" : "left",
        offset: isNaN(offset) ? 0.35 : Math.round(offset * 1000) / 1000
    };
}

function lapsFromColor(color) {
    var count = Math.round(color.passes);
    var laps = [];
    var i, source;
    if (isNaN(count) || count < 1) count = 1;
    if (color.laps && color.laps.length) source = color.laps;
    else source = null;
    for (i = 0; i < count; i++) {
        if (source) {
            var item = source[Math.min(i, source.length - 1)] || {};
            laps.push({
                force: item.force,
                speed: item.speed,
                travel: item.travel,
                holder: item.holder === "right" || item.holder === "left" ? item.holder : color.holder,
                offset: item.offset != null && item.offset !== "" ? item.offset : color.offset
            });
        } else {
            laps.push({
                force: color.forces && color.forces.length > i && color.forces[i] != null ? color.forces[i] : color.force,
                speed: color.speeds && color.speeds.length > i && color.speeds[i] != null ? color.speeds[i] : color.speed,
                travel: color.travels && color.travels.length > i && color.travels[i] != null ? color.travels[i] : color.travel,
                holder: color.holders && color.holders.length > i && color.holders[i] ? color.holders[i] : color.holder,
                offset: color.offsets && color.offsets.length > i && color.offsets[i] != null ? color.offsets[i] : color.offset
            });
        }
    }
    return laps;
}

function lapSpec(laps) {
    return lapRuns(laps).map(function (run) {
        return run.force + ":" + run.speed + ":" + run.travel + ":" + (run.holder === "right" ? "right" : "left") + ":" + formatOffset(run.offset) + " x" + run.count;
    }).join(", ");
}

function parseLapSpec(text) {
    var parts = String(text).split(",");
    var laps = [];
    var i, match, count, k;
    for (i = 0; i < parts.length; i++) {
        match = parts[i].match(/(\d+(?:[.,]\d+)?)\s*:\s*(\d+(?:[.,]\d+)?)\s*:\s*(\d+(?:[.,]\d+)?)(?::(left|right)\s*:\s*(\d+(?:[.,]\d+)?))?(?:\s*x\s*(\d+))?/i);
        if (!match) continue;
        count = match[6] ? parseInt(match[6], 10) : 1;
        if (isNaN(count) || count < 1) count = 1;
        for (k = 0; k < count; k++) {
            laps.push({
                force: match[1],
                speed: match[2],
                travel: match[3],
                holder: match[4] ? String(match[4]).toLowerCase() : "",
                offset: match[5] != null ? match[5] : ""
            });
        }
    }
    return laps;
}

function lapRuns(laps) {
    var runs = [];
    var i, last, lap;
    for (i = 0; i < laps.length; i++) {
        lap = roundLap(laps[i]);
        last = runs[runs.length - 1];
        if (last && last.force === lap.force && last.speed === lap.speed && last.travel === lap.travel && last.holder === lap.holder && last.offset === lap.offset) last.count += 1;
        else runs.push({ force: lap.force, speed: lap.speed, travel: lap.travel, holder: lap.holder, offset: lap.offset, count: 1 });
    }
    return runs;
}

function markDirty() {
    fieldsDirty = true;
}

function applyAngle(angleId, offsetId) {
    var picked = document.getElementById(angleId).value;
    if (ANGLE_OFFSET[picked]) document.getElementById(offsetId).value = ANGLE_OFFSET[picked];
}

function angleForOffset(value) {
    var n = parseFloat(String(value == null ? "" : value).replace(",", "."));
    if (isNaN(n)) return "";
    if (Math.abs(n - 0.25) < 0.0001) return "30";
    if (Math.abs(n - 0.30) < 0.0001) return "45";
    if (Math.abs(n - 0.40) < 0.0001) return "60";
    return "";
}

function syncAngleFrom(offsetId, angleId) {
    var offsetEl = document.getElementById(offsetId);
    var angleEl = document.getElementById(angleId);
    if (!offsetEl || !angleEl) return;
    angleEl.value = angleForOffset(offsetEl.value);
}

function copyEditor(toWorking) {
    var i, from, to;
    for (i = 0; i < EDITOR_PAIRS.length; i++) {
        from = document.getElementById(toWorking ? EDITOR_PAIRS[i][0] : EDITOR_PAIRS[i][1]);
        to = document.getElementById(toWorking ? EDITOR_PAIRS[i][1] : EDITOR_PAIRS[i][0]);
        if (from && to) to.value = from.value;
    }
    syncAngleFrom("offset", "angle");
    syncAngleFrom("cfg-offset", "cfg-angle");
    setStayChecked(toWorking ? "stay" : "cfg-stay", stayChecked(toWorking ? "cfg-stay" : "stay"));
    applyLaps(readLaps(toWorking ? "cfg-" : ""), toWorking ? "" : "cfg-");
}

function applySquareConfig(values) {
    var i, id;
    for (i = 0; i < SQUARE_FIELDS.length; i++) {
        id = SQUARE_FIELDS[i];
        if (values[id] != null) document.getElementById(id).value = values[id];
    }
    syncAngleFrom("square-offset", "square-angle");
    if (values["square-dashed"] != null) {
        document.getElementById("square-dashed").checked = values["square-dashed"] === true || values["square-dashed"] === "1" || values["square-dashed"] === "true";
    }
    syncSquareDash();
}

function fillConfigSelect(list, selectedName) {
    if (!list) return;
    var current = selectedName == null ? list.value : selectedName;
    if (selectedName !== "" && findConfig(current) < 0 && configs.length) current = configs[0].name;
    var parent = list.parentNode;
    var replacement = list.cloneNode(false);
    if (parent) {
        parent.replaceChild(replacement, list);
        list = replacement;
    }
    while (list.options.length) list.remove(0);
    if (!configs.length) {
        list.add(new Option("keine", ""));
        list.selectedIndex = 0;
        list.title = "";
    } else {
        var i, picked = -1;
        if (current === "" && list.id === "config-list") list.add(new Option("neu", ""));
        for (i = 0; i < configs.length; i++) {
            list.add(new Option(configs[i].name, configs[i].name));
            if (configs[i].name === current) picked = list.options.length - 1;
        }
        if (picked < 0) picked = 0;
        list.selectedIndex = picked;
        list.title = list.options[picked] ? list.options[picked].text : "";
    }
    if (list.id === "config-list") {
        list.addEventListener("change", function () {
            var name = selectedConfigName();
            configCreating = false;
            if (name) loadEditorConfig();
        });
    }
    if (list.id === "color-config") {
        onMaterialChoice();
        list.addEventListener("change", onMaterialChoice);
    }
}

function renderConfigs(selectedName) {
    fillConfigSelect(document.getElementById("config-list"), selectedName);
    fillConfigSelect(document.getElementById("color-config"), selectedName);
    fillConfigSelect(document.getElementById("square-config"), selectedName);
}

function firstValue(values, keys) {
    var i;
    for (i = 0; i < keys.length; i++) {
        if (values[keys[i]] != null && values[keys[i]] !== "") return values[keys[i]];
    }
    return null;
}

function fillColorFields(values, prefix) {
    var force = firstValue(values, ["force", "forceStraight", "force-straight", "force_straight", "force-min"]);
    var speed = firstValue(values, ["speed", "speedStraight", "speed-straight", "speed_straight", "speed-min"]);
    var travel = firstValue(values, ["travel-set", "travel"]);
    var passes = firstValue(values, ["passes", "pass-min"]);
    var mode = firstValue(values, ["mode"]);
    var holder = firstValue(values, ["holder"]);
    var depth = firstValue(values, ["depth"]);
    var offset = firstValue(values, ["offset"]);
    var modeId = prefix ? prefix + "mode" : "mode";
    var holderId = prefix ? prefix + "holder" : "holder";
    var depthId = prefix ? prefix + "depth" : "depth";
    var offsetId = prefix ? prefix + "offset" : "offset";
    var angleId = prefix ? "cfg-angle" : "angle";
    var laps = values.laps;
    var i, count;
    document.getElementById(depthId).value = depth != null ? depth : 0;
    document.getElementById(offsetId).value = offset != null ? offset : 0.35;
    setStayChecked(prefix ? "cfg-stay" : "stay", !(values.stay === false || values.stay === "0" || values.stay === 0));
    if (values.angle === "30" || values.angle === "45" || values.angle === "60" || values.angle === 30 || values.angle === 45 || values.angle === 60) {
        document.getElementById(angleId).value = String(values.angle);
    } else {
        syncAngleFrom(offsetId, angleId);
    }
    if (!laps || !laps.length) {
        count = parseInt(passes, 10);
        if (isNaN(count) || count < 1) count = 1;
        laps = [];
        for (i = 0; i < count; i++) {
            laps.push({
                force: force != null ? force : 20,
                speed: speed != null ? speed : 20,
                travel: travel != null ? travel : 20
            });
        }
    }
    for (i = 0; i < laps.length; i++) {
        if (laps[i].holder !== "left" && laps[i].holder !== "right") laps[i].holder = holder === "right" ? "right" : "left";
        if (laps[i].offset == null || laps[i].offset === "") laps[i].offset = offset != null ? offset : 0.35;
    }
    applyLaps(laps, prefix);
    document.getElementById(modeId).value = mode === "pen" || mode === "fold" ? mode : "cut";
    document.getElementById(holderId).value = holder === "right" ? "right" : "left";
}

function loadColorConfig() {
    if (!document.getElementById("color-config").value && configs.length) {
        document.getElementById("color-config").value = configs[0].name;
    }
    var name = document.getElementById("color-config").value;
    var index = findConfig(name);
    if (index < 0) {
        setStatus("Erst eine Einstellung aus der Liste waehlen.");
        return;
    }
    showCurrentMaterial();
    applyOriginDefault();
    fillColorFields(configs[index].values, "");
    if (selected >= 0 && colors[selected]) {
        fieldsDirty = true;
        applySelectedColor(function (msg) {
            if (msg === "nodoc") setStatus("Kein Dokument offen.");
            else if (msg && msg.indexOf("ok") === 0) setStatus(name + " geladen.");
            else if (msg) setStatus(msg);
        });
    }
    logLine("load color " + name + " F" + document.getElementById("force").value + " S" + document.getElementById("speed").value);
}

function loadEditorConfig() {
    if (!selectedConfigName() && configs.length) {
        document.getElementById("config-list").value = configs[0].name;
    }
    var name = selectedConfigName();
    var index = findConfig(name);
    if (index < 0) {
        setStatus("Erst eine Einstellung aus der Liste waehlen.");
        return;
    }
    fillColorFields(configs[index].values, "cfg-");
    document.getElementById("config-name").value = name;
    logLine("load material " + name + " F" + document.getElementById("cfg-force").value + " S" + document.getElementById("cfg-speed").value + " x" + document.getElementById("cfg-passes").value + " D" + document.getElementById("cfg-depth").value);
}

function newConfig() {
    configCreating = true;
    document.getElementById("config-name").value = "";
    fillConfigSelect(document.getElementById("config-list"), "");
    document.getElementById("config-name").focus();
    setStatus("Neue Materialeinstellung. Namen eingeben und Speichern.");
}

function saveConfig() {
    var name = configName();
    if (!name && !configCreating) name = selectedConfigName();
    if (!name) {
        setStatus("Konfiguration braucht einen Namen.");
        return;
    }
    var index = findConfig(name);
    var values = {};
    var key;
    var prior = index >= 0 ? configs[index].values : {};
    var material = materialFromEditor();
    for (key in prior) {
        if (prior.hasOwnProperty(key)) values[key] = prior[key];
    }
    for (key in material) {
        if (material.hasOwnProperty(key)) values[key] = material[key];
    }
    var entry = { name: name, values: values };
    if (index >= 0) configs[index] = entry;
    else configs.push(entry);
    writeConfigs();
    configCreating = false;
    document.getElementById("config-name").value = name;
    renderConfigs(name);
    setStatus(index >= 0 ? "Konfiguration aktualisiert: " + name : "Konfiguration gespeichert: " + name);
}

function yamlScalar(value) {
    var text = value == null ? "" : String(value);
    if (text === "" || /[:#&*!|>%@`'"\n]/.test(text) || text !== text.replace(/^\s+|\s+$/g, "")) {
        return "\"" + text.replace(/\\/g, "\\\\").replace(/"/g, "\\\"") + "\"";
    }
    return text;
}

function unquoteYaml(value) {
    var text = String(value == null ? "" : value).replace(/^\s+|\s+$/g, "");
    if (text.charAt(0) === "\"" && text.charAt(text.length - 1) === "\"") {
        return text.substring(1, text.length - 1).replace(/\\"/g, "\"").replace(/\\\\/g, "\\");
    }
    return text;
}

function parseMaterialsYaml(text) {
    var lines = String(text).split(/\r?\n/);
    var items = [];
    var current = null;
    var i, line, nameMatch, fieldMatch;
    for (i = 0; i < lines.length; i++) {
        line = lines[i];
        if (!line || /^\s*#/.test(line) || /^\s*materials:\s*$/.test(line)) continue;
        nameMatch = line.match(/^\s*-\s+name:\s*(.*)$/);
        if (nameMatch) {
            current = { name: unquoteYaml(nameMatch[1]) };
            items.push(current);
            continue;
        }
        fieldMatch = line.match(/^\s+([A-Za-z0-9_]+):\s*(.*)$/);
        if (current && fieldMatch) current[fieldMatch[1]] = unquoteYaml(fieldMatch[2]);
    }
    var kept = [];
    for (i = 0; i < items.length; i++) {
        if (items[i].name) kept.push(items[i]);
    }
    return kept;
}

function exportMaterials() {
    var fs = nodeRequire("fs");
    var lines = ["materials:"];
    var i, values, travel, depth;
    if (!configs.length) {
        setStatus("Keine Material-Einstellung zum Exportieren.");
        return;
    }
    for (i = 0; i < configs.length; i++) {
        values = configs[i].values || {};
        travel = values["travel-set"] != null ? values["travel-set"] : values.travel;
        depth = values.depth != null ? values.depth : 0;
        lines.push("- name: " + yamlScalar(configs[i].name));
        lines.push("  holder: " + yamlScalar(values.holder || "left"));
        lines.push("  force: " + yamlScalar(values.force));
        lines.push("  speed: " + yamlScalar(values.speed));
        lines.push("  travel_speed: " + yamlScalar(travel));
        lines.push("  passes: " + yamlScalar(values.passes));
        if (values.laps && values.laps.length) lines.push("  laps: " + yamlScalar(lapSpec(values.laps)));
        lines.push("  cut_depth: " + yamlScalar(depth));
        lines.push("  offset: " + yamlScalar(values.offset != null ? values.offset : 0.35));
        lines.push("  mode: " + yamlScalar(values.mode || "cut"));
        lines.push("  stay: " + yamlScalar(values.stay != null ? values.stay : "1"));
    }
    fs.writeFileSync(MATERIALS_FILE, lines.join("\n") + "\n");
    logLine("export " + configs.length + " materials");
    setStatus("Material exportiert.");
}

function importMaterials() {
    var fs = nodeRequire("fs");
    var text, items, i, item, index, prior, values, key;
    if (!fs.existsSync(MATERIALS_FILE)) {
        setStatus("materials.yaml fehlt.");
        return;
    }
    text = fs.readFileSync(MATERIALS_FILE, "utf8");
    items = parseMaterialsYaml(text);
    if (!items.length) {
        setStatus("Die YAML-Datei enthaelt kein Material.");
        return;
    }
    for (i = 0; i < items.length; i++) {
        item = items[i];
        index = findConfig(item.name);
        prior = index >= 0 ? configs[index].values : {};
        values = {};
        for (key in prior) {
            if (prior.hasOwnProperty(key)) values[key] = prior[key];
        }
        if (item.holder === "right" || item.holder === "left") values.holder = item.holder;
        if (item.force != null) values.force = item.force;
        else if (item.force_straight != null) values.force = item.force_straight;
        if (item.speed != null) values.speed = item.speed;
        else if (item.speed_straight != null) values.speed = item.speed_straight;
        if (item.travel_speed != null) values["travel-set"] = item.travel_speed;
        if (item.passes != null) values.passes = item.passes;
        if (item.laps) values.laps = parseLapSpec(item.laps);
        if (item.angle === "30" || item.angle === "45" || item.angle === "60") values.angle = item.angle;
        if (item.cut_depth != null) values.depth = item.cut_depth;
        if (item.offset != null) values.offset = item.offset;
        if (item.mode === "pen" || item.mode === "fold" || item.mode === "cut") values.mode = item.mode;
        if (item.stay != null) values.stay = item.stay;
        if (index >= 0) configs[index] = { name: item.name, values: values };
        else configs.push({ name: item.name, values: values });
    }
    writeConfigs();
    renderConfigs(items[0].name);
    loadEditorConfig();
    logLine("import " + items.length + " materials");
    setStatus("Material gelesen.");
}

function loadConfig() {
    var name = document.getElementById("square-config").value;
    var index = findConfig(name);
    if (index < 0) {
        setStatus("Erst eine Einstellung aus der Liste waehlen.");
        return;
    }
    applySquareConfig(configs[index].values);
}

function renameConfig() {
    var name = selectedConfigName();
    var index = findConfig(name);
    var next = configName();
    if (index < 0) {
        setStatus("Erst eine Konfiguration aus der Liste waehlen.");
        return;
    }
    if (!next) {
        setStatus("Neuer Name fehlt.");
        return;
    }
    if (next !== name && findConfig(next) >= 0) {
        setStatus("Der Name ist schon vergeben: " + next);
        return;
    }
    configs[index].name = next;
    writeConfigs();
    renderConfigs(next);
    setStatus("Konfiguration heisst jetzt: " + next);
}

function deleteConfig() {
    var name = selectedConfigName();
    var index = findConfig(name);
    if (index < 0) {
        setStatus("Erst eine Konfiguration aus der Liste waehlen.");
        return;
    }
    if (!window.confirm("Konfiguration \"" + name + "\" loeschen?")) return;
    configs.splice(index, 1);
    writeConfigs();
    if (configName() === name) document.getElementById("config-name").value = "";
    renderConfigs(configs.length ? configs[0].name : "");
    if (configs.length) loadEditorConfig();
    setStatus("Konfiguration geloescht: " + name);
}

function defaultColor(rgb) {
    return {
        rgb: rgb,
        holder: "left",
        force: 20,
        speed: 20,
        travel: 20,
        passes: 1,
        depth: 0,
        offset: 0.35,
        mode: "cut",
        stay: true,
        forces: null,
        speeds: null,
        travels: null,
        laps: null
    };
}

function entryRgb(entry) {
    if (entry && entry.rgb && entry.rgb.length === 3) return entry.rgb;
    return entry;
}

function mergeFound(found) {
    var known = {};
    var i, added = 0, rgb, key, color;
    for (i = 0; i < library.length; i++) known[rgbKey(library[i].rgb)] = library[i];
    colors = [];
    for (i = 0; i < found.length; i++) {
        rgb = entryRgb(found[i]);
        if (!rgb || rgb.length !== 3) continue;
        key = rgbKey(rgb);
        if (!known[key]) {
            known[key] = defaultColor(rgb);
            library.push(known[key]);
            added++;
        }
        color = known[key];
        if (color.depth == null) color.depth = 0;
        if (color.offset == null || color.offset === "") color.offset = 0.35;
        if (found[i] && found[i].complete && found[i].offset != null && !isNaN(found[i].offset)) {
            color.offset = found[i].offset;
        }
        if (found[i] && found[i].complete) {
            color.force = found[i].force;
            color.speed = found[i].speed;
            color.travel = found[i].travel;
            color.passes = found[i].passes;
            color.holder = found[i].holder === "right" ? "right" : "left";
            color.mode = found[i].mode === "pen" || found[i].mode === "fold" ? found[i].mode : "cut";
            if (typeof found[i].depth === "number") color.depth = found[i].depth;
            if (found[i].forces) color.forces = found[i].forces;
            if (found[i].speeds) color.speeds = found[i].speeds;
            if (found[i].travels) color.travels = found[i].travels;
            if (found[i].holders) color.holders = found[i].holders;
            if (found[i].offsets) color.offsets = found[i].offsets;
            color.laps = null;
            if (found[i].stay === true || found[i].stay === false) color.stay = found[i].stay;
        }
        colors.push(color);
    }
    if (selected >= colors.length) selected = colors.length - 1;
    return added;
}

function caption(color) {
    return qualifiedLayerName(color);
}

function readFields(forceWrite) {
    if (!forceWrite && !fieldsDirty) return;
    if (selected < 0 || !colors[selected]) return;
    var color = colors[selected];
    var laps = readLaps("").map(roundLap);
    laps[0].force = Math.round(numberValue("force", laps[0].force));
    color.passes = laps.length;
    color.laps = laps;
    color.force = laps[0].force;
    color.speed = laps[0].speed;
    color.travel = laps[0].travel;
    color.forces = laps.map(function (lap) { return lap.force; });
    color.speeds = laps.map(function (lap) { return lap.speed; });
    color.travels = laps.map(function (lap) { return lap.travel; });
    color.holders = laps.map(function (lap) { return lap.holder; });
    color.offsets = laps.map(function (lap) { return lap.offset; });
    color.angle = document.getElementById("angle").value;
    color.depth = numberValue("depth", color.depth);
    color.offset = offsetText("offset");
    color.mode = document.getElementById("mode").value;
    color.holder = document.getElementById("holder").value;
    color.stay = stayChecked("stay");
    fieldsDirty = false;
    logLine("fields F" + color.force + " S" + color.speed + " D" + color.depth);
}

function showFields(color) {
    applyLaps(lapsFromColor(color), "");
    document.getElementById("depth").value = color.depth == null ? 0 : color.depth;
    document.getElementById("offset").value = color.offset == null ? 0.35 : color.offset;
    if (color.angle === "30" || color.angle === "45" || color.angle === "60") document.getElementById("angle").value = color.angle;
    else syncAngleFrom("offset", "angle");
    document.getElementById("holder").value = color.holder === "right" ? "right" : "left";
    document.getElementById("mode").value = color.mode === "pen" || color.mode === "fold" ? color.mode : "cut";
    setStayChecked("stay", color.stay !== false);
    fieldsDirty = false;
}

function renderList() {
    var keep = selected >= 0 && colors[selected] ? rgbKey(colors[selected].rgb) : "";
    listEl.innerHTML = "";
    var i;
    selected = -1;
    for (i = 0; i < colors.length; i++) {
        if (rgbKey(colors[i].rgb) === keep) selected = i;
        var item = document.createElement("li");
        var chip = document.createElement("i");
        chip.className = "chip";
        chip.style.background = "rgb(" + colors[i].rgb.join(",") + ")";
        var label = document.createElement("span");
        label.textContent = caption(colors[i]);
        item.appendChild(chip);
        item.appendChild(label);
        item.setAttribute("data-index", String(i));
        item.addEventListener("click", onPick);
        listEl.appendChild(item);
    }
    if (selected < 0 && colors.length) selected = 0;
    if (selected >= 0) {
        listEl.children[selected].className = "selected";
        showFields(colors[selected]);
    }
}

function qualifiedLayerName(color) {
    var laps = lapsFromColor(color);
    var runs = lapRuns(laps);
    var side = color.holder === "right" ? "Right" : "Left";
    var varied = false;
    var i, first, lap, body;
    if (laps.length) {
        first = roundLap(laps[0]);
        side = first.holder === "right" ? "Right" : "Left";
        for (i = 1; i < laps.length; i++) {
            lap = roundLap(laps[i]);
            if (lap.holder !== first.holder || lap.offset !== first.offset) varied = true;
        }
    }
    if (varied) {
        body = runs.map(function (run) {
            return (run.holder === "right" ? "Right" : "Left") + " F" + run.force + " S" + run.speed + " T" + run.travel + " O" + formatOffset(run.offset) + " x" + run.count;
        }).join(" ");
    } else {
        body = runs.map(function (run) {
            return "F" + run.force + " S" + run.speed + " T" + run.travel + " x" + run.count;
        }).join(" ") + " O" + formatOffset(color.offset);
    }
    body += " D" + formatOffset(color.depth) + " Z" + (color.stay === false ? "0" : "1");
    if (color.mode === "pen") return varied ? "Stift " + body : side + " Stift " + body;
    if (color.mode === "fold") return varied ? "Falz " + body : side + " Falz " + body;
    return varied ? body : side + " " + body;
}

function formatOffset(value) {
    var n = parseFloat(String(value == null ? "" : value).replace(",", "."));
    if (isNaN(n)) n = 0.35;
    var text = String(Math.round(n * 1000) / 1000);
    if (text.indexOf(".") < 0) text += ".0";
    return text;
}

function onPick(event) {
    var next = parseInt(event.currentTarget.getAttribute("data-index"), 10);
    if (next === selected) return;
    commitColorSettings(function () {
        selected = next;
        renderList();
    });
}

function refreshColors(done) {
    var outPath = tempPath("plotter_colors.json");
    evalHost("scanColors(" + jsString(outPath) + ")", function (msg) {
        if (msg === "nodoc") {
            if (done) done(0, "nodoc");
            return;
        }
        if (msg.indexOf("ok") !== 0) {
            if (done) done(0, msg);
            return;
        }
        var fs = nodeRequire("fs");
        var found = JSON.parse(fs.readFileSync(outPath, "utf8"));
        var added = mergeFound(found);
        saveLibrary();
        renderList();
        if (done) done(added, null);
    });
}

function rangeArgs(label, prefix) {
    var min = intField(prefix + "-min");
    var max = intField(prefix + "-max");
    var step = intField(prefix + "-step");
    if (min === null || max === null || step === null || step === 0) {
        setStatus(label + ": von, bis und Schritt angeben. Schritt darf nicht 0 sein.");
        return null;
    }
    return [
        "--" + prefix + "-min", String(min),
        "--" + prefix + "-max", String(max),
        "--" + prefix + "-step", String(step)
    ];
}

function cardArgs() {
    var force = rangeArgs("Force", "force");
    var speed = rangeArgs("Speed", "speed");
    var passes = rangeArgs("Passes", "pass");
    if (!force || !speed || !passes) return null;
    var yAxis = document.getElementById("y-axis").value === "speed" ? "speed" : "force";
    var result = ["--force-card", "--pen-force", String(numberValue("pen", 20)), "--pen-speed", String(numberValue("pen-speed", 20))]
        .concat(force)
        .concat(speed)
        .concat(passes)
        .concat([
            "--travel", String(numberValue("travel", 20)),
            "--offset", offsetText("square-offset"),
            "--overcut", String(numberValue("overcut", 0)),
            "--steg", String(numberValue("steg", 0.5)),
            "--square-mm", String(numberValue("square-size", 10)),
            "--y-axis", yAxis,
            "--pen-holder", document.getElementById("pen-holder").value === "left" ? "left" : "right"
        ]);
    if (!document.getElementById("axis-titles").checked) result.push("--no-titles");
    if (document.getElementById("square-dashed").checked) {
        var gapMin = numberValue("gap-min", 0.1);
        var gapMax = numberValue("gap-max", 1);
        if (gapMin > gapMax) {
            var swap = gapMin;
            gapMin = gapMax;
            gapMax = swap;
        }
        var gapStep = Math.abs(numberValue("gap-step", 0.1));
        if (gapStep === 0) gapStep = 0.1;
        result.push("--dashed", "--gap-min", String(gapMin), "--gap-max", String(gapMax), "--gap-step", String(gapStep));
    }
    if (document.getElementById("square-recipe-on").checked) {
        var laps = readLaps("sq-").map(roundLap);
        var encoded = [];
        var n;
        for (n = 0; n < laps.length; n++) {
            encoded.push([laps[n].force, laps[n].speed, laps[n].travel, laps[n].holder, laps[n].offset].join(","));
        }
        result.push("--recipe", encoded.join(";"));
    }
    return result;
}

function syncSquareDash() {
    var box = document.getElementById("square-dashed");
    var gap = document.getElementById("square-gap");
    var recipeOn = document.getElementById("square-recipe-on");
    var recipe = document.getElementById("square-recipe");
    if (!box || !gap) return;
    var dashed = box.checked;
    var own = recipeOn && recipeOn.checked;
    var locked = ["force-max", "force-step", "speed-max", "speed-step", "pass-min", "pass-max", "pass-step", "y-axis"];
    var i, field;
    gap.className = dashed ? "range" : "range hidden";
    if (recipe) recipe.className = own ? "square-recipe" : "square-recipe hidden";
    for (i = 0; i < locked.length; i++) {
        field = document.getElementById(locked[i]);
        if (field) field.disabled = dashed || own;
    }
    field = document.getElementById("force-min");
    if (field) field.disabled = own;
    field = document.getElementById("speed-min");
    if (field) field.disabled = own;
    if (own) renderPassRows("sq-");
}

var squarePassesSeeded = false;

function seedSquarePasses() {
    renderPassRows("sq-");
    if (squarePassesSeeded) return;
    squarePassesSeeded = true;
    var force2 = document.getElementById("sq-force-2");
    var speed2 = document.getElementById("sq-speed-2");
    var holder3 = document.getElementById("sq-holder-3");
    var force3 = document.getElementById("sq-force-3");
    var speed3 = document.getElementById("sq-speed-3");
    if (force2) force2.value = "8";
    if (speed2) speed2.value = "1";
    if (holder3) holder3.value = "right";
    if (force3) force3.value = "13";
    if (speed3) speed3.value = "1";
}

function startSquares() {
    if (busy) return;
    var args = cardArgs();
    if (!args) return;
    setBusy(true);
    showProgress("Quadrate");
    writeProgress(0.12, "Berechne Karte");
    setStatus("Zeichne Quadrate...");
    var jsonPath = tempPath("krafttest.json");
    runPython([PLOTTER_PY].concat(args).concat(["--json-out", jsonPath]), function (err) {
        if (err) {
            setBusy(false);
            setStatus(err);
            return;
        }
        writeProgress(0.45, "Zeichne Quadrate");
        evalHost("drawCard(" + jsString(jsonPath) + ")", function (msg) {
            setBusy(false);
            if (msg !== "ok") {
                setStatus(msg);
                return;
            }
            closeSheet("square-sheet");
            setStatus("");
            refreshColors(function () {});
        });
    });
}

function wholeCount(id, fallback) {
    var n = parseInt(String(document.getElementById(id).value).replace(",", "."), 10);
    if (isNaN(n) || n < 1) n = fallback;
    return n;
}

function jobCopies() {
    return wholeCount("job-count", 1);
}

var copyTimer = null;
var copyTick = null;
var copyAbort = false;
var copyContinue = null;

function clearCopyWait() {
    if (copyTimer) {
        clearTimeout(copyTimer);
        copyTimer = null;
    }
    if (copyTick) {
        clearInterval(copyTick);
        copyTick = null;
    }
}

function showBusyAbort(on) {
    var button = document.getElementById("busy-abort");
    if (!button) return;
    button.className = on ? "" : "hidden";
    if (on) {
        button.disabled = false;
        button.removeAttribute("disabled");
    }
}

function jobPauseMs() {
    var n = parseInt(String(document.getElementById("job-pause").value).replace(",", "."), 10);
    if (isNaN(n) || n < 0) n = 10000;
    return n;
}

function copyGapMs(jobPath) {
    var fs = nodeRequire("fs");
    var job = null;
    var seconds = 0;
    try {
        job = JSON.parse(fs.readFileSync(jobPath, "utf8"));
    } catch (eJob) {}
    seconds = jobSeconds({ job: job });
    if (!(seconds > 0)) seconds = 0;
    return Math.round(seconds * 1000) + jobPauseMs();
}

function abortCopies() {
    copyAbort = true;
    if (!copyTimer && !copyTick) return;
    clearCopyWait();
    if (copyContinue) copyContinue();
}

function sendCopies(sendArgs, copies, jobPath, done) {
    var index = 0;
    var gap = copies > 1 ? copyGapMs(jobPath) : 0;
    var settled = false;
    copyAbort = false;
    showBusyAbort(copies > 1);
    function finish(err) {
        if (settled) return;
        settled = true;
        clearCopyWait();
        copyContinue = null;
        showBusyAbort(false);
        done(err, index);
    }
    function next() {
        if (copyAbort) {
            finish(null);
            return;
        }
        writeProgress(0.86 + 0.14 * (index / copies), "Sende Kopie " + (index + 1) + " von " + copies);
        runPython(sendArgs, function (err) {
            var left;
            if (settled) return;
            if (err) {
                finish(err);
                return;
            }
            index += 1;
            if (index >= copies || copyAbort) {
                finish(null);
                return;
            }
            left = gap;
            writeProgress(0.86 + 0.14 * (index / copies), "Kopie " + index + " von " + copies + " laeuft. Naechster Bogen in " + Math.ceil(left / 1000) + "s");
            copyTick = setInterval(function () {
                left -= 1000;
                if (left < 0) left = 0;
                writeProgress(0.86 + 0.14 * (index / copies), "Kopie " + index + " von " + copies + " laeuft. Naechster Bogen in " + Math.ceil(left / 1000) + "s");
            }, 1000);
            copyTimer = setTimeout(function () {
                clearCopyWait();
                next();
            }, gap);
        });
    }
    copyContinue = next;
    next();
}

function sendJob() {
    var jobPath = tempPath("plotter_job.json");
    var marked = document.getElementById("marked").checked;
    var call = "collectJob(" + jsString(jobPath) + ",0.35," + turnMm() + "," + (marked ? "true" : "false") + "," + jsString(COLORS_FILE) + ",false," + jsString(jobAnchor()) + ")";
    writeProgress(0.2, "Sammle Pfade");
    evalHost(call, function (msg) {
        if (msg === "nodoc") {
            setBusy(false);
            setStatus("Kein Dokument offen.");
            return;
        }
        if (msg.indexOf("ok ") !== 0) {
            setBusy(false);
            setStatus(msg);
            return;
        }
        var parts = msg.split(" ");
        var count = parseInt(parts[1], 10);
        var skipped = parseInt(parts[2], 10);
        if (!count) {
            setBusy(false);
            setStatus(marked
                ? "Nichts zu senden. Keine markierte Ebene mit Force, Speed, Travel speed und Passes."
                : "Nichts zu senden. " + skipped + " Pfade ohne vollstaendigen Ebenennamen.");
            return;
        }
        var host = document.getElementById("host").value.replace(/^\s+|\s+$/g, "");
        var port = document.getElementById("port").value.replace(/^\s+|\s+$/g, "");
        var copies = jobCopies();
        var sendArgs = [PLOTTER_PY, jobPath, "--host", host, "--port", port];
        sendCopies(sendArgs, copies, jobPath, function (err, sent) {
            setBusy(false);
            if (err) setStatus(err);
            else if (sent < copies) setStatus("Gestoppt nach " + sent + " von " + copies + " Kopien.");
            else {
                rememberJob(jobPath, host, port, count);
                setStatus("Gesendet: " + copies + (copies === 1 ? " Kopie, " : " Kopien, ") + count + " Pfade, " + skipped + " ausgelassen. " + host);
            }
        });
    });
}

function plot() {
    if (busy) return;
    setStatus("Sende...");
    commitColorSettings(function (msg) {
        if (msg === "nodoc") {
            setStatus("Kein Dokument offen.");
            return;
        }
        if (msg && msg.indexOf("ok") !== 0 && msg !== "Keine Strichfarbe gewaehlt.") {
            setStatus(msg);
            return;
        }
        readFields();
        saveLibrary();
        setBusy(true);
        showProgress("Plot");
        writeProgress(0.08, "Farben lesen");
        refreshColors(function (added, err) {
        if (err === "nodoc") {
            setBusy(false);
            setStatus("Kein Dokument offen.");
            return;
        }
        if (err) {
            setBusy(false);
            setStatus(err);
            return;
        }
        if (added > 0) {
            setBusy(false);
            setStatus("Neue Strichfarbe. Force, Speed und Travel speed einstellen, dann nochmal Plot.");
            return;
        }
        sendJob();
    });
    });
}

document.getElementById("config-edit-load").addEventListener("click", loadEditorConfig);
document.getElementById("config-new").addEventListener("click", newConfig);
document.getElementById("config-save").addEventListener("click", saveConfig);
document.getElementById("config-export").addEventListener("click", exportMaterials);
document.getElementById("config-import").addEventListener("click", importMaterials);
document.getElementById("config-load").addEventListener("click", loadConfig);
document.getElementById("config-rename").addEventListener("click", renameConfig);
document.getElementById("config-delete").addEventListener("click", deleteConfig);
function openSheet(id) {
    document.getElementById(id).className = "sheet open";
}

function closeSheet(id) {
    document.getElementById(id).className = "sheet";
}

function loadConnection() {
    var fs = nodeRequire("fs");
    var data, id;
    if (!fs.existsSync(CONNECTION_FILE)) return;
    try {
        data = JSON.parse(fs.readFileSync(CONNECTION_FILE, "utf8"));
    } catch (e) {
        return;
    }
    if (!data) return;
    for (id in data) {
        if (!data.hasOwnProperty(id) || data[id] == null) continue;
        if (id === "stay" || id === "cfg-stay" || id === "align") {
            setStayChecked(id, data[id] === "1" || data[id] === true);
        } else if (id === "marked" || id === "axis-titles" || id === "connect-loops") {
            var box = document.getElementById(id);
            if (box) box.checked = data[id] === "1" || data[id] === true;
        } else if (id === "job-count") {
            continue;
        } else if (document.getElementById(id)) {
            document.getElementById(id).value = data[id];
        }
    }
    document.getElementById("job-count").value = "1";
}

function turnMm() {
    return stayChecked("align") ? 1 : 0;
}

function readConnectionFile() {
    var fs = nodeRequire("fs");
    if (!fs.existsSync(CONNECTION_FILE)) return {};
    try {
        var data = JSON.parse(fs.readFileSync(CONNECTION_FILE, "utf8"));
        return data && typeof data === "object" ? data : {};
    } catch (eConn) {
        return {};
    }
}

function writeConnection() {
    var fs = nodeRequire("fs");
    var data = readConnectionFile();
    data.host = document.getElementById("host").value;
    data.port = document.getElementById("port").value;
    data.marked = document.getElementById("marked").checked ? "1" : "0";
    data.align = stayChecked("align") ? "1" : "0";
    fs.writeFileSync(CONNECTION_FILE, JSON.stringify(data, null, 2));
}

function saveProcessSettings() {
    var fs = nodeRequire("fs");
    var data = readConnectionFile();
    var ids = ["process-overcut", "process-overlap", "process-offset", "process-steep", "process-clear"];
    var i;
    for (i = 0; i < ids.length; i++) data[ids[i]] = document.getElementById(ids[i]).value;
    fs.writeFileSync(CONNECTION_FILE, JSON.stringify(data, null, 2));
}

function saveConnection() {
    writeConnection();
    setStatus("Verbindung gespeichert.");
    closeSheet("settings-sheet");
}

function loadHistory() {
    var fs = nodeRequire("fs");
    try {
        if (!fs.existsSync(HISTORY_FILE)) {
            logLine("history missing " + HISTORY_FILE);
            return [];
        }
        var data = JSON.parse(fs.readFileSync(HISTORY_FILE, "utf8"));
        var jobs = Array.isArray(data) ? data : [];
        logLine("history loaded " + jobs.length);
        return jobs;
    } catch (eHist) {
        logLine("history load ERR " + (eHist && eHist.message ? eHist.message : eHist));
        return [];
    }
}

function saveHistory() {
    var fs = nodeRequire("fs");
    fs.writeFileSync(HISTORY_FILE, JSON.stringify(plotJobs, null, 2));
}

function loadNotes() {
    var fs = nodeRequire("fs");
    var box = document.getElementById("notes-text");
    if (!box) return;
    if (!fs.existsSync(NOTES_FILE)) {
        box.value = "";
        return;
    }
    try {
        var data = JSON.parse(fs.readFileSync(NOTES_FILE, "utf8"));
        box.value = data && typeof data.text === "string" ? data.text : "";
    } catch (eNotes) {
        logLine("notes load ERR " + (eNotes && eNotes.message ? eNotes.message : eNotes));
        box.value = "";
    }
}

function saveNotes() {
    var fs = nodeRequire("fs");
    var box = document.getElementById("notes-text");
    fs.writeFileSync(NOTES_FILE, JSON.stringify({ text: box ? box.value : "" }, null, 2));
}

function rememberJob(jobPath, host, port, count) {
    try {
        var fs = nodeRequire("fs");
        var job = JSON.parse(fs.readFileSync(jobPath, "utf8"));
        if (!Array.isArray(plotJobs)) plotJobs = [];
        plotJobs.unshift({
            id: String(Date.now()),
            at: new Date().toISOString(),
            note: "",
            host: host,
            port: String(port),
            count: count,
            duration_s: jobSeconds({ job: job }),
            job: job
        });
        if (plotJobs.length > 40) plotJobs = plotJobs.slice(0, 40);
        saveHistory();
        renderHistory();
        logLine("history saved " + plotJobs[0].id + " paths " + count);
    } catch (eRemember) {
        logLine("history ERR " + eRemember.message);
    }
}

function historyWhen(at) {
    var date = new Date(at);
    if (isNaN(date.getTime())) return "";
    return pad(date.getDate()) + "." + pad(date.getMonth() + 1) + "." + date.getFullYear() + " " + pad(date.getHours()) + ":" + pad(date.getMinutes());
}

function strokeLength(path) {
    var pts = path.points_mm || [];
    var total = 0;
    var i, dx, dy;
    for (i = 1; i < pts.length; i++) {
        dx = pts[i][0] - pts[i - 1][0];
        dy = pts[i][1] - pts[i - 1][1];
        total += Math.sqrt(dx * dx + dy * dy);
    }
    if (path.closed && pts.length > 1) {
        dx = pts[0][0] - pts[pts.length - 1][0];
        dy = pts[0][1] - pts[pts.length - 1][1];
        total += Math.sqrt(dx * dx + dy * dy);
    }
    return total;
}

function jobSeconds(entry) {
    var paths = entry.job && entry.job.paths ? entry.job.paths.slice() : [];
    var seconds = 0;
    var last = null;
    var i, path, passes, speed, travel, len, start, dx, dy;
    paths.sort(function (a, b) { return (a.order || 0) - (b.order || 0); });
    for (i = 0; i < paths.length; i++) {
        path = paths[i];
        if (!path.points_mm || path.points_mm.length < 2) continue;
        len = strokeLength(path);
        passes = parseInt(path.passes, 10);
        if (isNaN(passes) || passes < 1) passes = 1;
        speed = parseFloat(path.cut_speed);
        if (speed > 0) seconds += (len * passes) / speed;
        start = path.points_mm[0];
        travel = parseFloat(path.travel_speed);
        if (last && travel > 0) {
            dx = start[0] - last[0];
            dy = start[1] - last[1];
            seconds += Math.sqrt(dx * dx + dy * dy) / travel;
        }
        last = path.closed ? path.points_mm[0] : path.points_mm[path.points_mm.length - 1];
    }
    return seconds > 0 ? seconds : null;
}

function historyDuration(entry) {
    var seconds = entry.duration_s != null ? entry.duration_s : jobSeconds(entry);
    var total, h, m, s;
    if (!(seconds > 0)) return "";
    total = Math.round(seconds);
    s = total % 60;
    m = Math.floor(total / 60) % 60;
    h = Math.floor(total / 3600);
    if (h > 0) return "ca. " + h + ":" + pad(m) + ":" + pad(s);
    if (total >= 60) return "ca. " + Math.floor(total / 60) + ":" + pad(s);
    return "ca. " + total + " s";
}

function renderHistory() {
    var list = document.getElementById("history");
    var i, item, entry;
    if (!Array.isArray(plotJobs)) plotJobs = [];
    var label = document.getElementById("history-label");
    if (label) label.textContent = "Verlauf (" + plotJobs.length + ")";
    while (list.firstChild) list.removeChild(list.firstChild);
    if (!plotJobs.length) {
        item = document.createElement("li");
        item.textContent = "Noch kein Job gesendet.";
        list.appendChild(item);
        return;
    }
    for (i = 0; i < plotJobs.length; i++) {
        entry = plotJobs[i];
        item = document.createElement("li");
        item.textContent = historyWhen(entry.at) + "  " + (entry.count || 0) + " Pfade" + (historyDuration(entry) ? "  " + historyDuration(entry) : "") + (entry.note ? "  " + entry.note : "");
        item.setAttribute("data-id", entry.id);
        if (entry.id === historyOpen) item.className = "selected";
        item.addEventListener("click", openHistory);
        list.appendChild(item);
    }
}

function findHistory(id) {
    var i;
    for (i = 0; i < plotJobs.length; i++) if (plotJobs[i].id === id) return plotJobs[i];
    return null;
}

function jobText(entry) {
    var lines = ["Host " + entry.host + ":" + entry.port];
    if (historyDuration(entry)) lines.push("Dauer " + historyDuration(entry));
    lines.push("");
    var paths = entry.job && entry.job.paths ? entry.job.paths : [];
    var i, path;
    for (i = 0; i < paths.length; i++) {
        path = paths[i];
        lines.push((path.layer || path.mode || "Pfad") + "  " + (path.holder || "") + "  F" + (path.forces ? path.forces.join("/") : path.force) + "  S" + path.cut_speed + "  T" + path.travel_speed + "  x" + path.passes + (path.blade_offset_mm != null ? "  O" + path.blade_offset_mm : "") + (path.cut_depth != null ? "  D" + path.cut_depth : "") + (path.stay_down === false ? "  abheben" : "  zusammenhaengend"));
    }
    return lines.join("\n");
}

function openHistory(event) {
    var entry = findHistory(event.currentTarget.getAttribute("data-id"));
    if (!entry) return;
    historyOpen = entry.id;
    document.getElementById("history-title").textContent = historyWhen(entry.at) + (historyDuration(entry) ? "  " + historyDuration(entry) : "");
    document.getElementById("history-params").textContent = jobText(entry);
    document.getElementById("history-note").value = entry.note || "";
    openSheet("history-sheet");
    renderHistory();
    logLine("history open " + entry.id);
}

function applyHistoryTemplate() {
    var entry = findHistory(historyOpen);
    if (!entry || !entry.job || !entry.job.paths) return;
    var seen = {};
    var pending = 0;
    var i, path, key, rgb;
    for (i = 0; i < entry.job.paths.length; i++) {
        path = entry.job.paths[i];
        if (!path.rgb || !path.layer) continue;
        key = path.rgb.join(",");
        if (seen[key]) continue;
        seen[key] = true;
        rgb = path.rgb;
        pending++;
        evalHost("applyColorName(" + rgb[0] + "," + rgb[1] + "," + rgb[2] + "," + jsString(path.layer) + ")", function () {
            pending--;
            if (pending <= 0) refreshColors(function () {});
        });
    }
    var first = null;
    for (i = 0; i < entry.job.paths.length; i++) {
        if (entry.job.paths[i].mode !== "pen") { first = entry.job.paths[i]; break; }
    }
    if (!first) first = entry.job.paths[0];
    if (first) {
        var lapCount = parseInt(first.passes, 10);
        var lapList = [];
        var lapIndex;
        if (isNaN(lapCount) || lapCount < 1) lapCount = 1;
        for (lapIndex = 0; lapIndex < lapCount; lapIndex++) {
            lapList.push({
                force: first.forces && first.forces[lapIndex] != null ? first.forces[lapIndex] : first.force,
                speed: first.speeds && first.speeds[lapIndex] != null ? first.speeds[lapIndex] : first.cut_speed,
                travel: first.travels && first.travels[lapIndex] != null ? first.travels[lapIndex] : first.travel_speed
            });
        }
        applyLaps(lapList, "");
        if (first.cut_depth != null) document.getElementById("depth").value = first.cut_depth;
        if (entry.job.anchor === "bottom-left" || entry.job.anchor === "top-left") {
            document.getElementById("origin-anchor").value = entry.job.anchor;
        }
        if (first.blade_offset_mm != null) document.getElementById("offset").value = first.blade_offset_mm;
        setStayChecked("stay", first.stay_down !== false);
        if (first.holder) document.getElementById("holder").value = first.holder;
        fieldsDirty = true;
    }
    logLine("template " + historyOpen);
    setStatus("Job als Vorlage geladen.");
}

var simData = null;
var simSeg = 0;
var simPart = 0;
var simPlayTimer = 0;
var simPlayTarget = 0;
var simCommandStamp = "";
var simZoom = 1;
var simPanX = 0;
var simPanY = 0;
var simSpace = false;
var simPanning = false;
var simPanLast = null;

function refreshSimulate() {
    var jobPath = tempPath("plotter_preview_job.json");
    var previewPath = tempPath("plotter_preview.json");
    var marked = document.getElementById("marked").checked;
    readFields();
    saveLibrary();
    logLine("simulate refresh");
    writeProgress(0.15, "Sammle Pfade");
    evalHost("collectJob(" + jsString(jobPath) + ",0.35," + turnMm() + "," + (marked ? "true" : "false") + "," + jsString(COLORS_FILE) + ",true," + jsString(jobAnchor()) + ")", function (msg) {
        if (msg.indexOf("ok ") !== 0) {
            document.getElementById("sim-tip").textContent = msg === "nodoc" ? "Kein Dokument offen." : msg;
            setBusy(false);
            return;
        }
        try {
            var fs = nodeRequire("fs");
            writeProgress(0.72, "Berechne Vorschau");
            runPython([PLOTTER_PY, jobPath, "--preview-out", previewPath], function (err) {
                setBusy(false);
                if (err) {
                    document.getElementById("sim-tip").textContent = err;
                    return;
                }
                simData = JSON.parse(fs.readFileSync(previewPath, "utf8"));
                simStopPlay();
                simSeg = 0;
                simPart = 0;
                renderSimCommands(simData.sections);
                drawSimulate();
                var count = simData.strokes ? simData.strokes.length : 0;
                if (!count) document.getElementById("sim-tip").textContent = "Keine Linie im Dokument.";
                logLine("simulate strokes " + count);
            });
        } catch (eSim) {
            logLine("simulate ERR " + eSim.message);
            setBusy(false);
        }
    });
}

function renderSimCommands(sections) {
    var root = document.getElementById("sim-commands");
    var i, k, n, section, part, block, summary, note, code, name, stamp, open;
    if (!root) return;
    stamp = JSON.stringify(sections || []);
    if (stamp === simCommandStamp && root.firstChild) return;
    open = {};
    var nodes = root.querySelectorAll("details");
    for (n = 0; n < nodes.length; n++) {
        if (!nodes[n].open) continue;
        name = nodes[n].querySelector("summary");
        if (name) open[name.textContent] = true;
    }
    simCommandStamp = stamp;
    while (root.firstChild) root.removeChild(root.firstChild);
    if (!sections) return;
    for (i = 0; i < sections.length; i++) {
        section = sections[i];
        block = document.createElement("details");
        summary = document.createElement("summary");
        summary.textContent = section.title || ("Part " + (i + 1));
        if (open[summary.textContent]) block.open = true;
        block.appendChild(summary);
        part = section.parts || [];
        for (k = 0; k < part.length; k++) {
            note = document.createElement("p");
            note.className = "sim-note";
            note.textContent = part[k].note || "";
            code = document.createElement("pre");
            code.className = "sim-cmd";
            code.textContent = part[k].commands || "";
            block.appendChild(note);
            block.appendChild(code);
        }
        root.appendChild(block);
    }
}

function simTravelOn() {
    var box = document.getElementById("sim-travel");
    return !box || box.checked;
}

function simSteps() {
    var all = simData && simData.segments ? simData.segments : [];
    var showTravel = simTravelOn();
    var steps = [];
    var i, seg, pts, open, last;
    open = false;
    last = null;
    for (i = 0; i < all.length; i++) {
        seg = all[i];
        pts = seg.points || [];
        if (!pts.length) continue;
        if (seg.kind === "travel") {
            if (open && last) steps.push({ kind: "up", points: [last] });
            open = false;
            if (showTravel && pts.length >= 2) steps.push({ kind: "travel", points: pts });
            continue;
        }
        if (!open) steps.push({ kind: "down", points: [pts[0]] });
        steps.push({ kind: seg.kind, points: pts, force: seg.force });
        open = true;
        last = pts[pts.length - 1];
    }
    if (open && last) steps.push({ kind: "up", points: [last] });
    return steps;
}

function simStepTitle(steps, index) {
    var step = steps[index];
    var nxt, after;
    if (!step) return "";
    if (step.kind === "down") return "Messer runter";
    if (step.kind === "up") return "Messer hoch";
    if (step.kind === "tick") return "1 mm schneiden";
    if (step.kind === "cut") return step.force ? ("Durchgang F" + step.force) : "Pfad schneiden";
    nxt = steps[index + 1];
    if (!nxt) return "Fahrt zurueck zum Start";
    if (nxt.kind === "down") {
        after = steps[index + 2];
        if (after && after.kind === "tick") return "Fahrt zum 1-mm-Ansatz";
        return "Fahrt zum Schnitt";
    }
    return "Fahrt";
}

function simSetTip(steps) {
    var el = document.getElementById("sim-tip");
    var title;
    if (!el) return;
    if (!steps.length) {
        el.textContent = "Keine Linie im Dokument.";
        return;
    }
    if (simSeg <= 0) {
        el.textContent = "Vor: " + simStepTitle(steps, 0);
        return;
    }
    title = simSeg + "/" + steps.length + " " + simStepTitle(steps, simSeg - 1);
    if (simSeg < steps.length) title += "   ·   Vor: " + simStepTitle(steps, simSeg);
    el.textContent = title;
}

function simBounds(segments) {
    var minX = 1e9, minY = 1e9, maxX = -1e9, maxY = -1e9, i, j, p;
    for (i = 0; i < segments.length; i++) {
        for (j = 0; j < segments[i].points.length; j++) {
            p = segments[i].points[j];
            if (p[0] < minX) minX = p[0];
            if (p[1] < minY) minY = p[1];
            if (p[0] > maxX) maxX = p[0];
            if (p[1] > maxY) maxY = p[1];
        }
    }
    if (maxX <= minX) maxX = minX + 1;
    if (maxY <= minY) maxY = minY + 1;
    return { minX: minX, minY: minY, maxX: maxX, maxY: maxY };
}

function simProject(bounds, point, width, height) {
    var pad = 16;
    var sx = (width - pad * 2) / (bounds.maxX - bounds.minX);
    var sy = (height - pad * 2) / (bounds.maxY - bounds.minY);
    var fit = Math.min(sx, sy);
    var cx = width / 2;
    var cy = height / 2;
    var x = pad + (point[0] - bounds.minX) * fit;
    var y = height - pad - (point[1] - bounds.minY) * fit;
    return [
        cx + (x - cx) * simZoom + simPanX,
        cy + (y - cy) * simZoom + simPanY
    ];
}

function simResetView() {
    simZoom = 1;
    simPanX = 0;
    simPanY = 0;
    drawSimulate();
}

function simZoomAt(canvasX, canvasY, factor) {
    var canvas = document.getElementById("sim-canvas");
    var next = simZoom * factor;
    var cx, cy, baseX, baseY;
    if (next < 0.4) next = 0.4;
    if (next > 24) next = 24;
    cx = canvas.width / 2;
    cy = canvas.height / 2;
    baseX = cx + (canvasX - simPanX - cx) / simZoom;
    baseY = cy + (canvasY - simPanY - cy) / simZoom;
    simPanX = canvasX - cx - (baseX - cx) * next;
    simPanY = canvasY - cy - (baseY - cy) * next;
    simZoom = next;
}

function speedColor(speed, slow, fast) {
    var t = fast <= slow ? 0 : (speed - slow) / (fast - slow);
    if (t < 0) t = 0;
    if (t > 1) t = 1;
    var r = Math.round(40 + t * 180);
    var g = Math.round(150 - t * 110);
    var b = Math.round(70 - t * 30);
    return "rgb(" + r + "," + g + "," + b + ")";
}

function drawSimulate() {
    var canvas = document.getElementById("sim-canvas");
    var steps = simSteps();
    if (!canvas || !simData) return;
    var ctx = canvas.getContext("2d");
    var width = canvas.width;
    var height = canvas.height;
    var bounds = simBounds(steps);
    var i;
    if (simSeg > steps.length) simSeg = steps.length;
    if (simSeg < 0) simSeg = 0;
    ctx.clearRect(0, 0, width, height);
    simSetTip(steps);
    if (!steps.length) return;
    for (i = 0; i < simSeg; i++) {
        drawSimStep(ctx, bounds, width, height, steps[i]);
    }
    if (simPart > 0 && simSeg < steps.length) {
        drawSimStep(ctx, bounds, width, height, steps[simSeg], simPart);
    }
    drawSimBlade(ctx, bounds, width, height, steps);
}

function simForceWidth(force) {
    var f = typeof force === "number" ? force : 13;
    var width = 1.2 + Math.max(0, f - 8) * 0.45;
    if (width > 8) width = 8;
    return width;
}

function drawSimStep(ctx, bounds, width, height, step, limit) {
    var pts = step.points;
    var j, at, first, count;
    var screen = [];
    if (!pts.length) return;
    count = pts.length;
    if (typeof limit === "number" && limit < count) count = limit;
    if (count < 1) return;
    if (step.kind === "down") {
        drawSimMark(ctx, simProject(bounds, pts[0], width, height), "down");
        return;
    }
    if (step.kind === "up") {
        drawSimMark(ctx, simProject(bounds, pts[0], width, height), "up");
        return;
    }
    ctx.save();
    ctx.lineWidth = step.kind === "travel" ? 1.4 : (step.kind === "tick" ? 2.4 : simForceWidth(step.force));
    if (step.kind === "travel") {
        ctx.strokeStyle = "#c8c8c8";
        ctx.setLineDash([5, 4]);
    } else if (step.kind === "tick") {
        ctx.strokeStyle = "#ff4d6d";
        ctx.setLineDash([]);
    } else {
        ctx.strokeStyle = "#e6b15a";
        ctx.setLineDash([]);
    }
    if (count > 1) {
        ctx.beginPath();
        for (j = 0; j < count; j++) {
            at = simProject(bounds, pts[j], width, height);
            screen.push(at);
            if (j === 0) ctx.moveTo(at[0], at[1]);
            else ctx.lineTo(at[0], at[1]);
        }
        ctx.stroke();
        ctx.setLineDash([]);
        drawSimArrows(ctx, screen, width, height);
    }
    ctx.restore();
    if (step.kind !== "travel") {
        first = simProject(bounds, pts[0], width, height);
        drawSimMark(ctx, first, "x");
    }
}

function simBladeOffset() {
    var value = simData && simData.blade_offset_mm;
    if (typeof value === "number" && value > 0) return value;
    return 0.35;
}

function simSegmentDir(points, fromStart) {
    var i, dx, dy, a, b;
    if (!points || points.length < 2) return null;
    if (fromStart) {
        for (i = 1; i < points.length; i++) {
            dx = points[i][0] - points[i - 1][0];
            dy = points[i][1] - points[i - 1][1];
            if (dx * dx + dy * dy > 1e-8) return [dx, dy];
        }
        return null;
    }
    for (i = points.length - 1; i > 0; i--) {
        a = points[i];
        b = points[i - 1];
        dx = a[0] - b[0];
        dy = a[1] - b[1];
        if (dx * dx + dy * dy > 1e-8) return [dx, dy];
    }
    return null;
}

function simKnifeTip(steps) {
    var step, nxt, i, dir, len, offset, center, partial;
    if (simPart > 1 && simSeg < steps.length) {
        partial = steps[simSeg];
        if (partial && (partial.kind === "cut" || partial.kind === "tick")) {
            step = { kind: partial.kind, points: partial.points.slice(0, simPart) };
        }
    }
    if (!step && simSeg <= 0) return null;
    if (!step) step = steps[simSeg - 1];
    if (!step || step.kind === "up" || step.kind === "travel") return null;
    if (step.kind === "down") {
        center = step.points[0];
        dir = null;
        for (i = simSeg; i < steps.length; i++) {
            nxt = steps[i];
            if (nxt.kind !== "tick" && nxt.kind !== "cut") continue;
            dir = simSegmentDir(nxt.points, true);
            break;
        }
    } else {
        center = step.points[step.points.length - 1];
        dir = simSegmentDir(step.points, false);
    }
    if (!center || !dir) return null;
    len = Math.sqrt(dir[0] * dir[0] + dir[1] * dir[1]);
    if (len < 1e-8) return null;
    offset = simBladeOffset();
    return {
        center: center,
        tip: [center[0] - dir[0] / len * offset, center[1] - dir[1] / len * offset],
        dir: dir
    };
}

function simCenterOn() {
    var box = document.getElementById("sim-center");
    return !box || box.checked;
}

function drawSimBlade(ctx, bounds, width, height, steps) {
    var pose = simKnifeTip(steps);
    var at, ahead, ang, hub;
    if (!pose) return;
    at = simProject(bounds, pose.tip, width, height);
    ahead = simProject(bounds, [pose.tip[0] + pose.dir[0], pose.tip[1] + pose.dir[1]], width, height);
    ang = Math.atan2(ahead[1] - at[1], ahead[0] - at[0]);
    if (simCenterOn()) {
        hub = simProject(bounds, pose.center, width, height);
        ctx.save();
        ctx.strokeStyle = "#9ad0ff";
        ctx.fillStyle = "#9ad0ff";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(hub[0], hub[1]);
        ctx.lineTo(at[0], at[1]);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(hub[0], hub[1], 5.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
    }
    ctx.save();
    ctx.translate(at[0], at[1]);
    ctx.rotate(ang);
    ctx.beginPath();
    ctx.moveTo(16, 0);
    ctx.lineTo(-10, 8);
    ctx.lineTo(-10, -8);
    ctx.closePath();
    ctx.fillStyle = "#ff8a00";
    ctx.fill();
    ctx.restore();
}

function simOnScreen(x, y, width, height) {
    return x >= -40 && y >= -40 && x <= width + 40 && y <= height + 40;
}

function drawSimArrow(ctx, x, y, ang) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(ang);
    ctx.beginPath();
    ctx.moveTo(9, 0);
    ctx.lineTo(-6, 4.5);
    ctx.lineTo(-6, -4.5);
    ctx.closePath();
    ctx.fillStyle = "#ffffff";
    ctx.fill();
    ctx.lineWidth = 1;
    ctx.strokeStyle = "#141414";
    ctx.stroke();
    ctx.restore();
}

function drawSimArrows(ctx, screen, width, height) {
    var spacing = 46;
    var total = 0;
    var j, dx, dy, len, walked, next, placed, t, x, y, ang, ax, ay, bx, by, guard;
    for (j = 1; j < screen.length; j++) {
        dx = screen[j][0] - screen[j - 1][0];
        dy = screen[j][1] - screen[j - 1][1];
        total += Math.sqrt(dx * dx + dy * dy);
    }
    if (total < 8) return;
    next = total < spacing ? total * 0.55 : spacing * 0.65;
    walked = 0;
    placed = 0;
    guard = 0;
    for (j = 1; j < screen.length; j++) {
        ax = screen[j - 1][0];
        ay = screen[j - 1][1];
        bx = screen[j][0];
        by = screen[j][1];
        dx = bx - ax;
        dy = by - ay;
        len = Math.sqrt(dx * dx + dy * dy);
        if (len < 0.01) continue;
        while (walked + len >= next - 0.01) {
            guard += 1;
            if (guard > 4000) return;
            t = (next - walked) / len;
            if (t < 0) t = 0;
            if (t > 1) t = 1;
            x = ax + dx * t;
            y = ay + dy * t;
            if (simOnScreen(x, y, width, height)) {
                ang = Math.atan2(dy, dx);
                drawSimArrow(ctx, x, y, ang);
                placed += 1;
                if (placed > 120) return;
            }
            next += spacing;
        }
        walked += len;
    }
}

function drawSimMark(ctx, at, kind) {
    ctx.save();
    ctx.lineWidth = 2.8;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (kind === "up" || kind === "down") {
        ctx.strokeStyle = kind === "up" ? "#8fd0ff" : "#ff4d6d";
        ctx.beginPath();
        if (kind === "up") {
            ctx.moveTo(at[0], at[1]);
            ctx.lineTo(at[0], at[1] - 32);
            ctx.moveTo(at[0] - 9, at[1] - 18);
            ctx.lineTo(at[0], at[1] - 32);
            ctx.lineTo(at[0] + 9, at[1] - 18);
        } else {
            ctx.moveTo(at[0], at[1] - 40);
            ctx.lineTo(at[0], at[1] - 12);
            ctx.moveTo(at[0] - 9, at[1] - 24);
            ctx.lineTo(at[0], at[1] - 12);
            ctx.lineTo(at[0] + 9, at[1] - 24);
        }
        ctx.stroke();
    }
    if (kind === "down" || kind === "x") {
        ctx.strokeStyle = "#ff4d6d";
        ctx.beginPath();
        ctx.moveTo(at[0] - 11, at[1] - 11);
        ctx.lineTo(at[0] + 11, at[1] + 11);
        ctx.moveTo(at[0] + 11, at[1] - 11);
        ctx.lineTo(at[0] - 11, at[1] + 11);
        ctx.stroke();
    }
    ctx.restore();
}

function simStopPlay() {
    if (simPlayTimer) clearTimeout(simPlayTimer);
    simPlayTimer = 0;
}

function simStep(dir) {
    var total = simSteps().length;
    if (!simData) return;
    simStopPlay();
    simPart = 0;
    simSeg += dir;
    if (simSeg < 0) simSeg = 0;
    if (simSeg > total) simSeg = total;
    drawSimulate();
}

function simRestart() {
    simStopPlay();
    simSeg = 0;
    simPart = 0;
    drawSimulate();
}

function simPlayPass() {
    var steps, i, target;
    if (!simData) return;
    simStopPlay();
    simPart = 0;
    steps = simSteps();
    target = simSeg;
    for (i = simSeg; i < steps.length; i++) {
        if (steps[i].kind === "cut") {
            target = i + 1;
            break;
        }
    }
    if (target <= simSeg) {
        for (i = simSeg; i < steps.length; i++) {
            if (steps[i].kind === "tick") {
                target = i + 1;
                break;
            }
        }
    }
    if (target <= simSeg) return;
    simPlayTarget = target;
    simPassTick();
}

function simPassTick() {
    var steps, step, n, jump;
    steps = simSteps();
    if (simSeg >= simPlayTarget) {
        simPart = 0;
        simStopPlay();
        drawSimulate();
        return;
    }
    step = steps[simSeg];
    if (step && (step.kind === "cut" || step.kind === "tick")) {
        n = step.points.length;
        jump = Math.max(1, Math.ceil(n / 16));
        simPart += jump;
        if (simPart >= n) {
            simSeg += 1;
            simPart = 0;
        }
    } else {
        simSeg += 1;
        simPart = 0;
    }
    drawSimulate();
    if (simSeg >= simPlayTarget && simPart === 0) {
        simStopPlay();
        return;
    }
    simPlayTimer = setTimeout(simPassTick, 28);
}

document.getElementById("squares").addEventListener("click", function () {
    openSheet("square-sheet");
    renderConfigs();
});
document.getElementById("square-close").addEventListener("click", function () {
    closeSheet("square-sheet");
});
document.getElementById("square-draw").addEventListener("click", startSquares);
document.getElementById("square-dashed").addEventListener("change", syncSquareDash);
document.getElementById("square-recipe-on").addEventListener("change", syncSquareDash);
document.getElementById("sq-passes").addEventListener("input", function () { renderPassRows("sq-"); });
document.getElementById("sq-angle").addEventListener("change", function () { applyAngle("sq-angle", "sq-offset"); });
document.getElementById("sq-offset").addEventListener("change", function () { syncAngleFrom("sq-offset", "sq-angle"); });
seedSquarePasses();
syncSquareDash();
document.getElementById("settings").addEventListener("click", function () {
    openSheet("settings-sheet");
    renderConfigs();
    if (selectedConfigName()) loadEditorConfig();
    else copyEditor(false);
    logLine("settings materials " + configs.length + " options " + document.getElementById("config-list").options.length);
});
document.getElementById("settings-close").addEventListener("click", function () {
    closeSheet("settings-sheet");
});
document.getElementById("connection-save").addEventListener("click", saveConnection);
document.getElementById("align").addEventListener("click", function () {
    setStayChecked("align", !stayChecked("align"));
    writeConnection();
    setStatus(stayChecked("align") ? "1 mm Ausrichten: Ja" : "1 mm Ausrichten: Nein");
});
document.getElementById("angle").addEventListener("change", function () {
    applyAngle("angle", "offset");
    markDirty();
    flushColorApply();
});
document.getElementById("cfg-angle").addEventListener("change", function () { applyAngle("cfg-angle", "cfg-offset"); });
document.getElementById("offset").addEventListener("change", function () { syncAngleFrom("offset", "angle"); });
document.getElementById("cfg-offset").addEventListener("change", function () { syncAngleFrom("cfg-offset", "cfg-angle"); });
document.getElementById("square-angle").addEventListener("change", function () { applyAngle("square-angle", "square-offset"); });
document.getElementById("square-offset").addEventListener("change", function () { syncAngleFrom("square-offset", "square-angle"); });
var splitPreviewTimer = null;

function openTool(which, title) {
    var previous = document.getElementById("tool-sheet").getAttribute("data-tool");
    var groups = ["tool-cutover", "tool-inward", "tool-overlap", "tool-process", "tool-split"];
    var i;
    if (previous === "tool-split" && which !== "tool-split") dropSplitPreview();
    for (i = 0; i < groups.length; i++) {
        document.getElementById(groups[i]).className = groups[i] === which ? "tool-fields" : "tool-fields hidden";
    }
    document.getElementById("tool-title").textContent = title;
    document.getElementById("tool-sheet").setAttribute("data-tool", which);
    openSheet("tool-sheet");
    logLine("tool " + which);
    if (which === "tool-split") scheduleSplitPreview();
}

function scheduleSplitPreview() {
    var deg = Math.round(numberValue("split-detail", 20));
    document.getElementById("split-detail-value").textContent = String(deg);
    if (splitPreviewTimer) clearTimeout(splitPreviewTimer);
    splitPreviewTimer = setTimeout(function () {
        evalHost("previewSplit(" + deg + ")", function (msg) {
            if (msg === "nodoc") setStatus("Kein Dokument offen.");
            else if (msg === "nosel") setStatus("Erst eine Form selektieren.");
            else if (msg.indexOf("ok") === 0) setStatus("Vorschau: " + msg);
            else setStatus(msg);
        });
    }, 80);
}

function dropSplitPreview() {
    if (splitPreviewTimer) clearTimeout(splitPreviewTimer);
    splitPreviewTimer = null;
    evalHost("clearSplitPreview()", function () {});
}

function runCutOver() {
    var mm = numberValue("cutover", 0);
    var loop = document.getElementById("connect-loops").checked ? numberValue("loop-size", 2) : 0;
    logLine("cutover click " + mm + " loop " + loop);
    runTracked("Cut over", "addCutOver(" + mm + "," + loop + ",0)", function (msg) {
        if (msg === "nodoc") setStatus("Kein Dokument offen.");
        else if (msg === "nosel") setStatus("Erst eine Form selektieren.");
        else if (msg === "none") setStatus("Keine Aussenecke gefunden.");
        else if (msg.indexOf("ok") === 0) setStatus("Cut over: " + msg.split(" ")[1] + " Pfade.");
        else setStatus(msg);
    });
}

function processStatus(msg) {
    if (msg === "nodoc") setStatus("Kein Dokument offen.");
    else if (msg === "nosel") setStatus("Erst eine geschlossene Form selektieren.");
    else if (msg === "none") setStatus("Keine steile Ecke gefunden.");
    else if (msg && msg.indexOf("ok") === 0) setStatus("Process: " + msg.split(" ")[1] + " Pfade.");
    else setStatus(msg || "Process fehlgeschlagen");
}

function runProcess() {
    var cut = numberValue("process-overcut", 6);
    var overlap = numberValue("process-overlap", 2);
    var offset = numberValue("process-offset", 6);
    var steep = numberValue("process-steep", 5);
    var gap = numberValue("process-clear", 1);
    var total = 1;
    logLine("process cut " + cut + " overlap " + overlap + " offset " + offset + " steep " + steep + " clear " + gap);
    saveProcessSettings();
    setBusy(true);
    showProgress("Process");
    writeProgress(0.02, "Selektion lesen");
    evalHost("processPrepare(" + cut + "," + overlap + "," + offset + "," + steep + "," + gap + ")", function (msg) {
        var parts;
        if (!msg || msg === "nodoc" || msg === "nosel" || msg === "none" || msg.indexOf("ok ") !== 0) {
            processStatus(msg);
            setBusy(false);
            return;
        }
        parts = msg.split(" ");
        total = parseInt(parts[2], 10);
        if (!(total > 0)) total = 1;
        function step() {
            evalHost("processStep()", function (stepMsg) {
                var bits, done, frac;
                if (!stepMsg || stepMsg.indexOf("ERR") === 0) {
                    processStatus(stepMsg);
                    evalHost("processEnd()", function () { setBusy(false); });
                    return;
                }
                if (stepMsg.indexOf("done") === 0) {
                    evalHost("processEnd()", function (endMsg) {
                        processStatus(endMsg);
                        writeProgress(1, "Fertig");
                        refreshColors(function () { setBusy(false); });
                    });
                    return;
                }
                bits = stepMsg.split(" ");
                done = parseInt(bits[1], 10);
                if (!(done > 0)) done = 0;
                frac = done / total;
                if (frac < 0.02) frac = 0.02;
                if (frac > 0.98) frac = 0.98;
                writeProgress(frac, "Abschnitt " + done + " von " + total);
                setTimeout(step, 60);
            });
        }
        step();
    });
}

function runOverlap() {
    var mm = numberValue("overlap", 0);
    runTracked("Overlap", "addOverlap(" + mm + ")", function (msg) {
        if (msg === "nodoc") setStatus("Kein Dokument offen.");
        else if (msg === "nosel") setStatus("Zwei Pfade selektieren.");
        else if (msg === "none") setStatus("Keine Beruehrung gefunden.");
        else if (msg.indexOf("ok") === 0) setStatus("Overlap: " + msg.split(" ")[1] + " Pfade.");
        else setStatus(msg);
    });
}

function runSplitInward() {
    runTracked("Split inward", "splitInward()", function (msg) {
        if (msg === "nodoc") setStatus("Kein Dokument offen.");
        else if (msg === "nosel") setStatus("Erst eine Form selektieren.");
        else if (msg === "none") setStatus("Keine Innen-Spitze gefunden.");
        else if (msg.indexOf("ok") === 0) setStatus("Innen-Spitzen: " + msg.split(" ")[1] + " Pfade.");
        else setStatus(msg);
    });
}

function runSplitForm() {
    var deg = Math.round(numberValue("split-detail", 20));
    logLine("split click " + deg);
    if (splitPreviewTimer) clearTimeout(splitPreviewTimer);
    runTracked("Detailgrad", "splitForm(" + deg + ")", function (msg) {
        if (msg === "nodoc") setStatus("Kein Dokument offen.");
        else if (msg === "nosel") setStatus("Erst eine Form selektieren.");
        else if (msg.indexOf("ok") === 0) setStatus("Geteilt: " + msg);
        else setStatus(msg);
    });
}

document.getElementById("add-cutover").addEventListener("click", function () { openTool("tool-cutover", "Cut over"); });
document.getElementById("split-inward").addEventListener("click", function () { openTool("tool-inward", "Split inward"); });
document.getElementById("process-form").addEventListener("click", function () { openTool("tool-process", "Process"); });
document.getElementById("add-overlap").addEventListener("click", function () { openTool("tool-overlap", "Overlap"); });
document.getElementById("split-form").addEventListener("click", function () { openTool("tool-split", "Detailgrad"); });
document.getElementById("split-detail").addEventListener("input", function () {
    if (document.getElementById("tool-sheet").getAttribute("data-tool") === "tool-split") scheduleSplitPreview();
});
document.getElementById("tool-close").addEventListener("click", function () {
    if (document.getElementById("tool-sheet").getAttribute("data-tool") === "tool-split") dropSplitPreview();
    closeSheet("tool-sheet");
});
["process-overcut", "process-overlap", "process-offset", "process-steep", "process-clear"].forEach(function (id) {
    document.getElementById(id).addEventListener("change", saveProcessSettings);
});
document.getElementById("tool-ok").addEventListener("click", function () {
    var which = document.getElementById("tool-sheet").getAttribute("data-tool");
    if (which === "tool-cutover" && numberValue("cutover", 0) <= 0) {
        setStatus("Cut over in mm angeben.");
        return;
    }
    if (which === "tool-overlap" && numberValue("overlap", 0) <= 0) {
        setStatus("Overlap in mm angeben.");
        return;
    }
    closeSheet("tool-sheet");
    if (which === "tool-cutover") runCutOver();
    else if (which === "tool-inward") runSplitInward();
    else if (which === "tool-overlap") runOverlap();
    else if (which === "tool-process") runProcess();
    else if (which === "tool-split") runSplitForm();
});
document.getElementById("color-load").addEventListener("click", loadColorConfig);
document.getElementById("plot").addEventListener("click", plot);
document.getElementById("busy-abort").addEventListener("click", abortCopies);
document.getElementById("sheet-feed").addEventListener("click", function () {
    if (busy) return;
    openSheet("feed-sheet");
});
document.getElementById("feed-close").addEventListener("click", function () {
    if (feedRunning) return;
    closeSheet("feed-sheet");
});
document.getElementById("feed-run").addEventListener("click", runFeed);
document.getElementById("feed-abort").addEventListener("click", abortFeed);
["job-pause", "feed-count"].forEach(function (id) {
    document.getElementById(id).addEventListener("change", saveCountSettings);
});

var feedAbort = false;
var feedTimer = null;
var feedTick = null;
var feedSent = 0;
var feedTotal = 0;

function saveCountSettings() {
    var fs = nodeRequire("fs");
    var data = readConnectionFile();
    data["job-count"] = "1";
    data["job-pause"] = document.getElementById("job-pause").value;
    data["feed-count"] = document.getElementById("feed-count").value;
    fs.writeFileSync(CONNECTION_FILE, JSON.stringify(data, null, 2));
}

function feedStatus(text) {
    var box = document.getElementById("feed-status");
    if (box) box.textContent = text || "";
    setStatus(text || "");
}

function clearFeedWait() {
    if (feedTimer) {
        clearTimeout(feedTimer);
        feedTimer = null;
    }
    if (feedTick) {
        clearInterval(feedTick);
        feedTick = null;
    }
}

function finishFeed(text) {
    clearFeedWait();
    feedRunning = false;
    feedAbort = false;
    setBusy(false);
    feedStatus(text || "");
}

function abortFeed() {
    if (!feedRunning) return;
    feedAbort = true;
    feedStatus("Abbrechen...");
    if (feedTimer) finishFeed("Abgebrochen nach " + feedSent + " von " + feedTotal + ".");
}

function feedJob(pageW, pageH) {
    return { feed: true, page_mm: [pageW, pageH] };
}

function runFeed() {
    var count, gap, host, port, jobPath;
    if (busy || feedRunning) return;
    count = wholeCount("feed-count", 1);
    feedTotal = count;
    feedSent = 0;
    gap = jobPauseMs();
    document.getElementById("feed-count").value = String(count);
    saveCountSettings();
    host = document.getElementById("host").value.replace(/^\s+|\s+$/g, "");
    port = document.getElementById("port").value.replace(/^\s+|\s+$/g, "");
    jobPath = tempPath("plotter_feed.json");
    feedAbort = false;
    feedRunning = true;
    setBusy(true);
    setFeedAbort(true);
    feedStatus("Lese Bogen...");
    evalHost("pageSize()", function (msg) {
        var pageW = 210;
        var pageH = 297;
        var parts;
        if (feedAbort) {
            finishFeed("Abgebrochen.");
            return;
        }
        if (msg.indexOf("ok ") === 0) {
            parts = msg.split(" ");
            pageW = parseFloat(parts[1]) || pageW;
            pageH = parseFloat(parts[2]) || pageH;
        }
        nodeRequire("fs").writeFileSync(jobPath, JSON.stringify(feedJob(pageW, pageH)));
        (function step() {
            if (feedAbort) {
                finishFeed("Abgebrochen nach " + feedSent + " von " + count + ".");
                return;
            }
            feedStatus("Sende Auftrag " + (feedSent + 1) + " von " + count);
            runPython([PLOTTER_PY, jobPath, "--host", host, "--port", port], function (err) {
                var left;
                if (!feedRunning) return;
                if (err) {
                    finishFeed(err);
                    return;
                }
                feedSent += 1;
                if (feedAbort || feedSent >= count) {
                    finishFeed(feedAbort ? ("Abgebrochen nach " + feedSent + " von " + count + ".") : ("Gesendet: " + feedSent + (feedSent === 1 ? " Auftrag." : " Auftraege.")));
                    return;
                }
                left = gap;
                feedStatus("Auftrag " + feedSent + " von " + count + " ist raus. Naechster in " + Math.ceil(left / 1000) + "s");
                feedTick = setInterval(function () {
                    left -= 1000;
                    if (left < 0) left = 0;
                    feedStatus("Auftrag " + feedSent + " von " + count + " ist raus. Naechster in " + Math.ceil(left / 1000) + "s");
                }, 1000);
                feedTimer = setTimeout(function () {
                    clearFeedWait();
                    step();
                }, gap);
            });
        })();
    });
}
var colorSaveTimer = null;

function colorNumberReady(id) {
    var text = String(document.getElementById(id).value).replace(/^\s+|\s+$/g, "").replace(",", ".");
    if (text === "" || /[.]$/.test(text)) return false;
    return !isNaN(parseFloat(text));
}

function colorFieldsReady() {
    var ids = ["passes", "force", "speed", "travel-set", "depth", "offset"];
    var extra = document.querySelectorAll("#pass-rows input");
    var i;
    for (i = 0; i < ids.length; i++) {
        if (!colorNumberReady(ids[i])) return false;
    }
    for (i = 0; i < extra.length; i++) {
        if (!colorNumberReady(extra[i].id)) return false;
    }
    return true;
}

function colorFieldFocused() {
    var el = document.activeElement;
    if (!el || !el.id) return false;
    if (el.className && String(el.className).indexOf("pass-field") >= 0) return true;
    return el.id === "holder" || el.id === "passes" || el.id === "force" || el.id === "speed" || el.id === "travel-set" || el.id === "depth" || el.id === "offset" || el.id === "angle" || el.id === "stay";
}

function passFractionNote() {
    var nodes = document.querySelectorAll("#pass-rows input, #speed, #travel-set");
    var i, note;
    for (i = 0; i < nodes.length; i++) {
        if (nodes[i].id.indexOf("speed") === 0) note = fractionNote(nodes[i].id, "Speed");
        else if (nodes[i].id.indexOf("travel") === 0) note = fractionNote(nodes[i].id, "Travel speed");
        else continue;
        if (note) return note;
    }
    return "";
}

function fractionNote(id, label) {
    var n = parseFloat(String(document.getElementById(id).value).replace(",", "."));
    if (isNaN(n) || Math.round(n) === n) return "";
    return label + " geht nur in ganzen Zahlen an den Plotter. " + String(n).replace(".", ",") + " wird " + Math.round(n) + ".";
}

function updateColorCaption() {
    var label;
    if (selected < 0 || !colors[selected] || !listEl.children[selected]) return;
    label = listEl.children[selected].querySelector("span");
    if (label) label.textContent = caption(colors[selected]);
}

function applySelectedColor(done, skipRefresh) {
    var color, name;
    if (colorSaveTimer) {
        clearTimeout(colorSaveTimer);
        colorSaveTimer = null;
    }
    readFields(true);
    saveLibrary();
    if (selected < 0 || !colors[selected]) {
        if (done) done("Keine Strichfarbe gewaehlt.");
        return;
    }
    color = colors[selected];
    name = qualifiedLayerName(color);
    updateColorCaption();
    evalHost(
        "applyColorName(" + color.rgb[0] + "," + color.rgb[1] + "," + color.rgb[2] + "," + jsString(name) + ")",
        function (msg) {
            logLine("uebernehmen '" + name + "' -> " + msg);
            if (!skipRefresh && !fieldsDirty && !colorFieldFocused()) refreshColors(function () {});
            if (done) done(msg);
        }
    );
}

function scheduleColorApply() {
    markDirty();
    if (colorSaveTimer) clearTimeout(colorSaveTimer);
    colorSaveTimer = setTimeout(function () { flushColorApply(); }, 400);
}

function flushColorApply() {
    var note;
    colorSaveTimer = null;
    if (!fieldsDirty || !colorFieldsReady() || selected < 0 || !colors[selected]) return;
    note = passFractionNote();
    applySelectedColor(function (msg) {
        if (msg === "nodoc") setStatus("Kein Dokument offen.");
        else if (msg && msg.indexOf("ok") !== 0 && msg !== "Keine Strichfarbe gewaehlt.") setStatus(msg);
        else if (note) setStatus(note);
    });
}

function commitColorSettings(done) {
    if (colorSaveTimer) {
        clearTimeout(colorSaveTimer);
        colorSaveTimer = null;
    }
    if (!(fieldsDirty && colorFieldsReady() && selected >= 0 && colors[selected])) {
        if (done) done(null);
        return;
    }
    applySelectedColor(function (msg) {
        if (done) done(msg);
    }, true);
}

document.getElementById("reread").addEventListener("click", function () {
    if (busy) return;
    commitColorSettings(function () {
        refreshColors(function (added, err) {
            if (err === "nodoc") setStatus("Kein Dokument offen.");
            else if (err) setStatus(err);
        });
    });
});

document.getElementById("passes").addEventListener("input", function () { renderPassRows(""); });
document.getElementById("cfg-passes").addEventListener("input", function () { renderPassRows("cfg-"); });
["passes", "force", "speed", "travel-set", "depth", "offset"].forEach(function (id) {
    var el = document.getElementById(id);
    el.addEventListener("input", scheduleColorApply);
    el.addEventListener("blur", function () {
        var note = id === "speed" ? fractionNote("speed", "Speed") : (id === "travel-set" ? fractionNote("travel-set", "Travel speed") : "");
        var n;
        if (id !== "depth" && id !== "offset") {
            n = numberValue(id, NaN);
            if (!isNaN(n)) el.value = String(Math.round(n));
        }
        flushColorApply();
        if (note) setStatus(note);
    });
});
document.getElementById("holder").addEventListener("change", function () {
    markDirty();
    flushColorApply();
});
document.getElementById("stay").addEventListener("click", function () {
    setStayChecked("stay", !stayChecked("stay"));
    markDirty();
    applySelectedColor(function (msg) {
        if (msg === "nodoc") setStatus("Kein Dokument offen.");
        else if (msg && msg.indexOf("ok") === 0) setStatus(stayChecked("stay") ? "Zusammenhaengend: Ja" : "Zusammenhaengend: Nein");
    });
});
document.getElementById("cfg-stay").addEventListener("click", function () {
    setStayChecked("cfg-stay", !stayChecked("cfg-stay"));
});
document.getElementById("holder").addEventListener("change", markDirty);
document.getElementById("notes").addEventListener("click", function () {
    openSheet("notes-sheet");
});
document.getElementById("notes-close").addEventListener("click", function () { closeSheet("notes-sheet"); });
document.getElementById("notes-text").addEventListener("input", saveNotes);
document.getElementById("history-close").addEventListener("click", function () { closeSheet("history-sheet"); });
document.getElementById("history-note").addEventListener("input", function () {
    var entry = findHistory(historyOpen);
    if (!entry) return;
    entry.note = document.getElementById("history-note").value;
    saveHistory();
    renderHistory();
});
document.getElementById("history-delete").addEventListener("click", function () {
    plotJobs = plotJobs.filter(function (entry) { return entry.id !== historyOpen; });
    saveHistory();
    historyOpen = "";
    closeSheet("history-sheet");
    renderHistory();
    logLine("history delete");
});
document.getElementById("history-template").addEventListener("click", applyHistoryTemplate);
document.getElementById("simulate").addEventListener("click", function () {
    if (busy) return;
    openSheet("simulate-sheet");
    setBusy(true);
    showProgress("Simulate");
    commitColorSettings(function () { refreshSimulate(); });
});
document.getElementById("simulate-close").addEventListener("click", function () {
    simStopPlay();
    closeSheet("simulate-sheet");
});
document.getElementById("sim-back").addEventListener("click", function () { simStep(-1); });
document.getElementById("sim-forward").addEventListener("click", function () { simStep(1); });
document.getElementById("sim-pass").addEventListener("click", simPlayPass);
document.getElementById("sim-restart").addEventListener("click", simRestart);
document.getElementById("sim-travel").addEventListener("change", function () {
    simStopPlay();
    simPart = 0;
    simSeg = 0;
    drawSimulate();
});
document.getElementById("sim-center").addEventListener("change", drawSimulate);
document.getElementById("sim-zoom-reset").addEventListener("click", simResetView);
(function () {
    var canvas = document.getElementById("sim-canvas");
    canvas.addEventListener("wheel", function (event) {
        var rect = canvas.getBoundingClientRect();
        var x, y;
        if (!rect.width || !rect.height) return;
        event.preventDefault();
        x = (event.clientX - rect.left) * (canvas.width / rect.width);
        y = (event.clientY - rect.top) * (canvas.height / rect.height);
        simZoomAt(x, y, event.deltaY < 0 ? 1.12 : 1 / 1.12);
        drawSimulate();
    }, { passive: false });
    canvas.addEventListener("mousedown", function (event) {
        if (!simSpace || event.button !== 0) return;
        simPanning = true;
        simPanLast = { x: event.clientX, y: event.clientY };
        canvas.style.cursor = "grabbing";
        event.preventDefault();
    });
    document.addEventListener("mousemove", function (event) {
        var rect, dx, dy;
        if (!simPanning || !simPanLast) return;
        rect = canvas.getBoundingClientRect();
        dx = (event.clientX - simPanLast.x) * (canvas.width / rect.width);
        dy = (event.clientY - simPanLast.y) * (canvas.height / rect.height);
        simPanX += dx;
        simPanY += dy;
        simPanLast = { x: event.clientX, y: event.clientY };
        drawSimulate();
    });
    document.addEventListener("mouseup", function () {
        simPanning = false;
        simPanLast = null;
        canvas.style.cursor = simSpace ? "grab" : "";
    });
    document.addEventListener("keydown", function (event) {
        var tag, sheet;
        if (event.code !== "Space") return;
        tag = document.activeElement && document.activeElement.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
        sheet = document.getElementById("simulate-sheet");
        if (!sheet || sheet.className.indexOf("open") < 0) return;
        simSpace = true;
        if (!simPanning) canvas.style.cursor = "grab";
        event.preventDefault();
    });
    document.addEventListener("keyup", function (event) {
        if (event.code !== "Space") return;
        simSpace = false;
        if (!simPanning) canvas.style.cursor = "";
    });
})();
if (!nodeRequire) {
    setStatus("Das Panel braucht den Illustrator-Erweiterungsmodus.");
} else {
    library = loadLibrary();
    configs = loadConfigs();
    loadConnection();
    loadNotes();
    plotJobs = loadHistory();
    renderHistory();
    renderPassRows("");
    renderPassRows("cfg-");
    renderConfigs(configs.length ? configs[0].name : "");
    if (configs.length) loadEditorConfig();
    logLine("panel ready materials " + configs.length + " shown " + document.getElementById("color-config").options.length + " " + (selectedConfigName() || "none") + " history " + plotJobs.length);
    setInterval(function () {
        if (busy) return;
        evalHost("rememberSelection()", function () {});
    }, 700);
    if (!configs.length) setStatus("Keine Materialien in configurations.json.");
    setTimeout(function () { renderConfigs(configs.length ? configs[0].name : ""); }, 300);
    var root = "";
    try { root = cs.getSystemPath("extension"); } catch (ePath) { root = ""; }
    if (root) {
        evalHost("$.evalFile(" + jsString(root + "/jsx/host.jsx") + ")", function () {
            renderConfigs(document.getElementById("color-config").value || (configs.length ? configs[0].name : ""));
            refreshColors(function () {});
        });
    }
    setInterval(function () {
        if (busy || evalRunning || evalQueue.length) return;
        var active = document.activeElement;
        if (active && (active.tagName === "INPUT" || active.tagName === "SELECT")) return;
        evalHost("sweepEmptyLayers(true)", function (msg) {
            if (busy || msg.indexOf("ok ") !== 0) return;
            if (parseInt(msg.split(" ")[1], 10) > 0) refreshColors(function () {});
        });
    }, 2000);
}
