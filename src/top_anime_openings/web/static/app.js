import { createBuilder } from "./builder.js";
import { language, switchLanguage, t } from "./strings.js";

const $ = (id) => document.getElementById(id);
const EXAMPLE = [
  "Gurenge - Demon Slayer",
  "A Cruel Angel's Thesis - Evangelion",
  "Blue Bird - Naruto Shippuden",
  "Tank! - Cowboy Bebop",
  "unravel - Tokyo Ghoul",
].join("\n");
// Shown while a list has room to grow.
const MIN_LINES = 6;

let entries = [];
let search = null; // the running search, so that a newer one can stop it
let usedTitle = ""; // the last title filled in for the user
let nextId = 1;

// --- helpers ---------------------------------------------------------------

/** Build an element. Text is always set as text, never as HTML. */
function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (name in element) element[name] = value;
    else element.setAttribute(name, value);
  }
  element.append(...children.filter((child) => child !== null && child !== undefined));
  return element;
}

class AppError extends Error {
  constructor(code, detail = "") {
    super(detail || code);
    this.code = code;
    this.detail = detail;
  }
}

let build = null;

/** Reload a page left open from before the program was updated. Nothing is lost: see remember(). */
function noticeUpdate(current) {
  build ??= current;
  if (current && current !== build && document.body.dataset.step !== "work") location.reload();
}

async function api(path, { body, method = "POST", signal } = {}) {
  let response;
  try {
    response = await fetch(path, {
      method,
      signal,
      headers: { "X-Tao": "1" },
      body: body instanceof Blob || body === undefined ? body : JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new AppError("gone");
  }
  noticeUpdate(response.headers.get("X-Tao-Build"));
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new AppError(data.error ?? "unknown", data.detail);
  return data;
}

function explain(error) {
  const key = `error_${error.code ?? "unknown"}`;
  return t(key) === key ? t("error_unknown") : t(key);
}

function setProblem(id, text) {
  $(id).textContent = text ?? "";
  $(id).hidden = !text;
}

function formatTime(seconds) {
  const s = Math.round(seconds);
  return s < 60 ? t("seconds", { s }) : t("minutes", { m: Math.floor(s / 60), s: s % 60 });
}

// --- moving between steps --------------------------------------------------

const STEPS = ["write", "check", "builder", "work", "done", "failed"];
// Where the camera goes through each number: a spot inside its stroke.
const CARDS = {
  check: { number: "2", x: 0.02, y: -0.07 },
  work: { number: "3", x: 0.21, y: -0.22 },
};
const calm = matchMedia("(prefers-reduced-motion: reduce)");

function go(step) {
  const from = document.body.dataset.step;
  for (const name of STEPS) $(name).hidden = name !== step;
  document.body.dataset.step = step;
  if (from === "builder" && step !== "builder") builder.close();
  // After a reload, everything past the list continues at the choices.
  sessionStorage.setItem("tao-step", step === "write" ? "write" : "check");
  if (step !== "done") {
    $("result").removeAttribute("src");
    $("result").load();
  }
  if (step !== "work") document.title = "tao";
  scrollTo(0, 0);
  $(`${step}-title`).focus({ preventScroll: true });
  const forward = STEPS.indexOf(step) > STEPS.indexOf(from);
  if (forward && CARDS[step] && !calm.matches) flyThrough(CARDS[step], from);
}

/** The transition of the videos: a card with the step number cut out, seen from closer and closer. */
function flyThrough({ number, x, y }, from) {
  const ns = "http://www.w3.org/2000/svg";
  const [w, height] = [innerWidth, innerHeight];
  const size = Math.min(height * 1.1, w * 0.9);
  const svg = document.createElementNS(ns, "svg");
  svg.classList.add("card");
  svg.setAttribute("aria-hidden", "true");
  const colour = from === "write" ? "var(--sun)" : "var(--black)";
  svg.innerHTML = `<mask id="hole"><rect width="100%" height="100%" fill="#fff"/>
    <text fill="#000">${number}</text></mask>
    <rect width="100%" height="100%" mask="url(#hole)"/>`;
  // The content security policy refuses style attributes, so the colour is set from here.
  svg.lastElementChild.style.fill = colour;
  document.body.append(svg);
  const text = svg.querySelector("text");
  text.setAttribute("font-size", size);
  const focus = [w / 2 + x * size, height / 2 + size * (0.363 + y)];
  const base = [w / 2, height / 2 + size * 0.363];
  const started = performance.now();
  const hold = 220;
  const duration = 460;

  const frame = (now) => {
    const done = Math.min(1, Math.max(0, (now - started - hold) / duration));
    const scale = Math.exp(Math.log(60) * done ** 3);
    text.setAttribute(
      "transform",
      `translate(${focus[0]} ${focus[1]}) scale(${scale}) translate(${-focus[0]} ${-focus[1]})`,
    );
    text.setAttribute("x", base[0]);
    text.setAttribute("y", base[1]);
    svg.style.opacity = done > 0.85 ? (1 - done) / 0.15 : 1;
    if (done < 1) requestAnimationFrame(frame);
    else svg.remove();
  };
  requestAnimationFrame(frame);
}

// --- 1: the list -----------------------------------------------------------

function drawGutter() {
  const lines = $("list").value.split("\n");
  let rank = 0;
  const rows = [];
  for (let index = 0; index < Math.max(MIN_LINES, lines.length); index += 1) {
    const text = (lines[index] ?? "").trim();
    const skipped = index < lines.length && (text === "" || /^#(?!\d)/.test(text));
    const waiting = index >= lines.length || text === "";
    if (!skipped || waiting) rank += 1;
    rows.push(h("li", { className: waiting ? "empty" : "", textContent: skipped && !waiting ? "" : rank }));
  }
  $("gutter").replaceChildren(...rows);
  $("gutter").scrollTop = $("list").scrollTop;
}

function setList(text) {
  $("list").value = text;
  localStorage.setItem("tao-list", text);
  setProblem("write-problem");
  drawGutter();
}

async function acceptTerms() {
  const state = await api("/api/state", { method: "GET" });
  if (state.terms_accepted) return true;
  const dialog = $("terms");
  dialog.returnValue = "";
  dialog.showModal();
  await new Promise((resolve) => dialog.addEventListener("close", resolve, { once: true }));
  if (dialog.returnValue !== "yes") return false;
  await api("/api/terms");
  return true;
}

async function startSearch(event) {
  event.preventDefault();
  setProblem("write-problem");
  const text = $("list").value;
  if (!text.trim()) {
    setProblem("write-problem", t("error_empty"));
    $("list").focus();
    return;
  }
  try {
    const list = await api("/api/parse", { body: { text } });
    if (!(await acceptTerms())) return;
    entries = list.entries.map((wanted) => ({ id: nextId++, wanted, status: "searching", start: null }));
    if (!$("title").value || $("title").value === usedTitle) {
      usedTitle = list.title === "Top Anime Openings" ? t("defaultTitle") : list.title;
      $("title").value = usedTitle;
    }
  } catch (error) {
    setProblem("write-problem", explain(error));
    return;
  }
  setProblem("check-problem");
  drawEntries();
  go("check");
  await searchAll();
}

async function searchAll() {
  search?.abort();
  const running = (search = new AbortController());
  for (const entry of [...entries]) {
    if (running.signal.aborted) return;
    if (entry.status === "searching" && entries.includes(entry)) {
      await searchOne(entry, running.signal);
    }
  }
}

function searchAgain(entry) {
  entry.status = "searching";
  redraw(entry);
  searchAll();
}

async function searchOne(entry, signal) {
  try {
    const found = await api("/api/resolve", { body: { ...entry.wanted, rank: 1 }, signal });
    // The user may have chosen something else in the meantime.
    if (entry.status !== "searching") return;
    entry.status = found.status;
    entry.note = found.note;
    entry.opening = found.opening;
    entry.alternatives = found.alternatives;
  } catch (error) {
    if (error.name === "AbortError" || entry.status !== "searching") return;
    entry.status = "missing";
    entry.note = "offline";
    entry.alternatives = [];
  }
  redraw(entry);
}

// --- 2: checking -----------------------------------------------------------

const written = ({ wanted }) => (wanted.theme_type || !wanted.anime ? wanted.title : `${wanted.title} - ${wanted.anime}`);

function drawEntries() {
  $("entries").replaceChildren(...entries.map(drawEntry));
  drawSummary();
}

/** Replace one row, so that a video playing in another one goes on. */
function redraw(entry, focus) {
  const row = $(`entry-${entry.id}`);
  if (!row) return;
  const hadFocus = row.contains(document.activeElement);
  row.replaceWith(drawEntry(entry));
  drawSummary();
  if (hadFocus || focus) {
    const next = $(`entry-${entry.id}`);
    (next.querySelector(focus ?? "[data-tool]") ?? next.querySelector("[data-tool]"))?.focus();
  }
}

function drawEntry(entry) {
  const index = entries.indexOf(entry);
  const { opening, status, source } = entry;
  const tool = (key, action, disabled = false) =>
    h("button", { type: "button", className: "link", disabled, "data-tool": key, onclick: action }, t(key));

  const info = h("div", {});
  if (opening) {
    info.append(
      h("div", { className: "song" }, opening.song),
      h("p", {}, opening.anime),
      h("p", {}, opening.artists.join(", ")),
    );
  } else {
    info.append(h("div", { className: "song" }, written(entry)));
    if (source) info.append(h("p", {}, t("ownVideo", { name: entry.fileName })));
  }
  if (status === "searching") info.append(h("p", {}, t("lookingFor")));
  if (status === "missing") {
    info.append(
      h("p", {}, t(entry.note === "not_found" || !entry.note ? "notFound" : entry.note)),
      h(
        "div",
        { className: "doubt" },
        entry.note === "offline"
          ? h("button", { type: "button", className: "small", onclick: () => searchAgain(entry) }, t("retry"))
          : h("button", { type: "button", className: "small", onclick: () => toggle(entry, "swap") }, t("pickAnother")),
      ),
    );
  }
  if (status === "check") {
    info.append(
      h("p", {}, t("youWrote", { text: written(entry) })),
      h(
        "div",
        { className: "doubt" },
        h("span", {}, t(entry.note)),
        h("button", { type: "button", className: "small", onclick: () => settle(entry) }, t("yes")),
      ),
    );
  }
  if (opening?.nsfw) info.append(h("p", {}, t("sensitive")));
  if (entry.start !== null && opening) {
    info.append(h("p", {}, t("startsAt", { seconds: Math.round(entry.start) })));
  }

  const row = h(
    "li",
    { className: `entry ${status}`, id: `entry-${entry.id}` },
    h("span", { className: "rank" }, String(index + 1)),
    opening?.cover
      ? h("img", { className: "cover", src: opening.cover, alt: "", loading: "lazy", referrerPolicy: "no-referrer" })
      : h("span", { className: "cover" }),
    info,
    h(
      "div",
      { className: "tools" },
      opening ? tool(entry.open === "preview" ? "close" : "watch", () => toggle(entry, "preview")) : null,
      status === "searching" ? null : tool(entry.open === "swap" ? "close" : "swap", () => toggle(entry, "swap")),
      tool("up", () => move(entry, -1), index === 0),
      tool("down", () => move(entry, 1), index === entries.length - 1),
      tool("remove", () => remove(entry)),
    ),
  );
  if (entry.open === "preview" && opening) row.append(drawPreview(entry));
  if (entry.open === "swap") row.append(drawSwap(entry));
  return row;
}

function drawPreview(entry) {
  const video = h("video", { src: entry.opening.video_link, controls: true, autoplay: true, playsInline: true });
  if (entry.start !== null) {
    video.addEventListener("loadedmetadata", () => (video.currentTime = entry.start), { once: true });
  }
  const setStart = (value) => {
    entry.start = value;
    entry.open = null;
    redraw(entry);
  };
  return h(
    "div",
    { className: "wide preview" },
    video,
    h(
      "div",
      { className: "actions" },
      h("button", { type: "button", className: "small", onclick: () => setStart(video.currentTime) }, t("startHere")),
      entry.start === null
        ? null
        : h("button", { type: "button", className: "link", onclick: () => setStart(null) }, t("startAuto")),
    ),
  );
}

function drawSwap(entry) {
  const list = h("ul", { className: "options-list" });
  const message = h("p", { role: "status" });
  const field = h("input", { type: "text", maxLength: 200, value: written(entry), "aria-label": t("searchAgain") });

  const show = (openings) => {
    list.replaceChildren(
      ...openings.map((opening) =>
        h(
          "li",
          {},
          h(
            "button",
            { type: "button", onclick: () => choose(entry, opening) },
            opening.cover
              ? h("img", { src: opening.cover, alt: "", loading: "lazy", referrerPolicy: "no-referrer" })
              : h("span"),
            h(
              "span",
              {},
              opening.song,
              h("br"),
              `${opening.anime} (${opening.theme_type}${opening.sequence}${opening.year ? `, ${opening.year}` : ""})`,
            ),
          ),
        ),
      ),
    );
  };
  show((entry.alternatives ?? []).filter((item) => item.theme_id !== entry.opening?.theme_id));

  const find = async (event) => {
    event.preventDefault();
    if (!field.value.trim()) return;
    message.textContent = t("lookingFor");
    try {
      const found = await api("/api/search", { body: { text: field.value } });
      message.textContent = found.length ? "" : t("nothing");
      show(found);
    } catch (error) {
      message.textContent = explain(error);
    }
  };

  const upload = async (event) => {
    const file = event.target.files[0];
    if (!file) return;
    message.textContent = t("copying");
    try {
      const { source } = await api(`/api/upload?name=${encodeURIComponent(file.name)}`, { method: "PUT", body: file });
      Object.assign(entry, { source, fileName: file.name, opening: null, start: null });
      settle(entry);
    } catch (error) {
      message.textContent = error.code === "gone" ? explain(error) : t("badFile");
    }
  };

  return h(
    "div",
    { className: "wide swap" },
    h("span", {}, t("searchAgain")),
    h("form", { onsubmit: find }, field, h("button", { className: "small" }, t("find"))),
    message,
    list,
    h(
      "label",
      { className: "link file" },
      h("span", {}, t("ownFile")),
      h("input", { type: "file", accept: "video/*,.mkv", onchange: upload }),
    ),
  );
}

function toggle(entry, panel) {
  entry.open = entry.open === panel ? null : panel;
  for (const other of entries) {
    if (other !== entry && other.open) {
      other.open = null;
      redraw(other);
    }
  }
  redraw(entry, entry.open === "swap" ? ".swap input" : undefined);
}

function choose(entry, opening) {
  Object.assign(entry, { opening, source: null, start: null });
  settle(entry);
}

function settle(entry) {
  Object.assign(entry, { status: "ok", note: null, open: null });
  redraw(entry);
}

function move(entry, by) {
  const from = entries.indexOf(entry);
  entries.splice(from, 1);
  entries.splice(from + by, 0, entry);
  drawEntries();
  const row = $(`entry-${entry.id}`);
  const key = row.querySelector(`[data-tool="${by < 0 ? "up" : "down"}"]:enabled`);
  (key ?? row.querySelector("[data-tool]")).focus();
  row.scrollIntoView({ block: "nearest" });
}

function remove(entry) {
  const index = entries.indexOf(entry);
  entries.splice(index, 1);
  drawEntries();
  const next = entries[Math.min(index, entries.length - 1)];
  if (next) $(`entry-${next.id}`).querySelector("[data-tool]").focus();
}

/** Keep the choices of this tab, so that reloading the page does not lose them. */
function remember() {
  const kept = entries.map(({ open, ...entry }) => entry);
  sessionStorage.setItem("tao-entries", JSON.stringify({ entries: kept, title: $("title").value }));
}

function restore() {
  try {
    const saved = JSON.parse(sessionStorage.getItem("tao-entries"));
    entries = saved.entries;
    $("title").value = saved.title;
    nextId = Math.max(0, ...entries.map((entry) => entry.id)) + 1;
  } catch {
    entries = [];
  }
}

function drawSummary() {
  remember();
  const waiting = entries.filter((entry) => entry.status === "searching").length;
  const doubts = entries.filter((entry) => entry.status === "check" || entry.status === "missing").length;
  $("summary").textContent = !entries.length
    ? t("emptyList")
    : waiting
      ? t("searching", { done: entries.length - waiting + 1, total: entries.length })
      : doubts
        ? t("someDoubt", { count: doubts })
        : t("allFound");
  setProblem("check-problem");
  drawTotal();
}

function chosen(name) {
  return document.querySelector(`input[name="${name}"]:checked`).value;
}

function drawTotal() {
  const each = chosen("seconds") === "full" ? 90 : Number(chosen("seconds"));
  $("total").textContent = entries.length ? t("total", { time: formatTime(3.5 + each * entries.length) }) : "";
}

// --- 3: making the video ---------------------------------------------------

/** The choices of the check step, as the server wants them. */
function settings() {
  const height = Number(chosen("height"));
  const seconds = chosen("seconds");
  return {
    title: $("title").value.trim() || t("defaultTitle"),
    output: {
      height,
      width: (height * 16) / 9,
      excerpt_seconds: seconds === "full" ? null : Number(seconds),
      countdown: chosen("order") === "down",
    },
  };
}

function sent(entry, index) {
  return {
    rank: index + 1,
    title: entry.wanted.title,
    anime: entry.wanted.anime,
    source: entry.source ?? null,
    opening: entry.opening ?? null,
    // Lets the program look for the same song elsewhere if a video is missing.
    alternatives: entry.alternatives ?? [],
    start: entry.start,
    status: "ok",
  };
}

const builder = createBuilder({
  h,
  api,
  explain,
  project: () => ({
    ...settings(),
    entries: entries.map((entry, index) => ({ ...sent(entry, index), alternatives: [] })),
  }),
  changed: () => ($("look-note").hidden = !builder.custom()),
  setTitle: (title) => {
    $("title").value = title;
    remember();
  },
});

async function make(event) {
  event?.preventDefault();
  const open = entries.filter((entry) => entry.status === "missing");
  if (!entries.length || open.length || entries.some((entry) => entry.status === "searching")) {
    const ranks = open.map((entry) => entries.indexOf(entry) + 1).join(", ");
    setProblem("check-problem", !entries.length ? t("emptyList") : open.length ? t("stillMissing", { ranks }) : t("stillSearching"));
    return;
  }
  $("make").setAttribute("aria-busy", "true");
  try {
    const { title, output } = settings();
    const project = { title, output: { ...output, ...(await builder.output()) }, entries: entries.map(sent) };
    await api("/api/make", { body: project });
  } catch (error) {
    if (error.code === "terms") {
      if (await acceptTerms()) await make();
    } else if (document.body.dataset.step === "check") {
      setProblem("check-problem", explain(error));
    } else {
      fail({ error: error.code, detail: error.detail });
    }
    return;
  } finally {
    $("make").removeAttribute("aria-busy");
  }
  drawJob({ fraction: 0 });
  go("work");
  await watch();
}

function drawJob(job) {
  const percent = `${Math.floor(job.fraction * 100)}%`;
  $("percent").textContent = percent;
  $("bar").value = job.fraction;
  $("stage").textContent = job.stage ? t(job.stage, job) : t("starting");
  document.title = `${percent} · tao`;
  // Videos of the user's own have no opening, and so no cover.
  const cover = entries.find(({ opening }) => opening && opening.song === job.label)?.opening.cover;
  if (cover) $("percent").style.setProperty("--cover", `url("${encodeURI(cover)}")`);
}

async function watch() {
  for (;;) {
    let job;
    try {
      job = await api("/api/job", { method: "GET" });
    } catch (error) {
      fail({ error: error.code });
      return;
    }
    if (job.state === "running") {
      drawJob(job);
      await new Promise((resolve) => setTimeout(resolve, 500));
    } else if (job.state === "done") {
      finish(job);
      return;
    } else if (job.state === "failed") {
      fail(job);
      return;
    } else {
      go(entries.length ? "check" : "write");
      return;
    }
  }
}

function finish(job) {
  go("done");
  // The address is always the same, so the time keeps an older video out of view.
  $("result").src = `/api/video?${Date.now()}`;
  $("save").href = "/api/video?download";
  $("saved").textContent = `${job.folder}/${job.file}`;

  const left = Object.entries(job.skipped ?? {});
  $("skipped").hidden = !left.length;
  $("skipped-list").textContent = left
    .map(([rank, reason]) => {
      const entry = entries[rank - 1];
      const song = entry ? (entry.opening?.song ?? written(entry)) : "";
      return t("skippedOne", { rank, song, reason: t(`skipped_${reason}`) });
    })
    .join("\n");
  $("replace").hidden = !entries.length;
  $("replace").onclick = () => askForOthers(left.map(([rank]) => Number(rank)));
}

/** Mark openings whose video cannot be used and show them to the user. */
function askForOthers(ranks) {
  for (const rank of ranks) {
    const entry = entries[rank - 1];
    if (!entry) continue;
    entry.alternatives = (entry.alternatives ?? []).filter((item) => item.theme_id !== entry.opening?.theme_id);
    Object.assign(entry, { status: "missing", note: "video_gone", opening: null, source: null, start: null, open: null });
  }
  drawEntries();
  go("check");
  $(`entry-${entries[ranks[0] - 1]?.id}`)?.scrollIntoView({ block: "center" });
}

function fail(job) {
  if (job.ranks?.length && entries.length) {
    askForOthers(job.ranks);
    setProblem("check-problem", t("error_video_gone"));
    return;
  }
  go("failed");
  $("failure").textContent = explain({ code: job.error });
  $("failure-detail").textContent = job.detail ?? "";
  $("failure-detail").parentElement.hidden = !job.detail;
  $("retry").hidden = !entries.length;
}

// --- start -----------------------------------------------------------------

function translate() {
  document.documentElement.lang = language();
  for (const element of document.querySelectorAll("[data-t]")) {
    element.textContent = t(element.dataset.t);
  }
  for (const element of document.querySelectorAll("[data-label]")) {
    element.setAttribute("aria-label", t(element.dataset.label));
  }
  // The builder hides the header to make room, so it has a button of its own.
  for (const button of [$("language"), $("builder-language")]) {
    button.textContent = t("language");
    button.lang = language() === "pt" ? "en" : "pt";
  }
  $("list").placeholder = t("placeholder");
  $("look-note").hidden = !builder.custom();
  builder.translate();
  if (entries.length) drawEntries();
}

for (const button of [$("language"), $("builder-language")]) {
  button.addEventListener("click", () => {
    switchLanguage();
    translate();
  });
}
$("list-form").addEventListener("submit", startSearch);
$("list").addEventListener("input", () => setList($("list").value));
$("list").addEventListener("scroll", () => ($("gutter").scrollTop = $("list").scrollTop));
$("example").addEventListener("click", () => {
  setList(EXAMPLE);
  $("list").focus();
});
$("list-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  const bytes = await file.arrayBuffer();
  // Older Windows programs save lists in the system code page.
  let text = new TextDecoder("utf-8").decode(bytes);
  if (text.includes("\ufffd")) text = new TextDecoder("windows-1252").decode(bytes);
  setList(text.trim());
  event.target.value = "";
});
$("options").addEventListener("submit", make);
$("options").addEventListener("change", drawTotal);
$("customise").addEventListener("click", () => {
  go("builder");
  builder.open();
});
$("plain-look").addEventListener("click", () => {
  builder.reset();
  $("customise").focus();
});
$("cancel").addEventListener("click", () => api("/api/job/cancel").catch(() => {}));
$("retry").addEventListener("click", () => make());
$("folder").addEventListener("click", () => api("/api/folder").catch(() => {}));
for (const button of document.querySelectorAll("[data-go]")) {
  button.addEventListener("click", () => {
    search?.abort();
    go(button.dataset.go);
    // A search stopped half way continues when the list is seen again.
    if (button.dataset.go === "check") searchAll();
  });
}

restore();
translate();
setList(localStorage.getItem("tao-list") ?? "");
$("title").addEventListener("input", remember);
const job = await api("/api/job", { method: "GET" }).catch(() => null);
if (job?.state === "running") {
  drawJob(job);
  go("work");
  watch();
} else if (entries.length && sessionStorage.getItem("tao-step") === "check") {
  go("check");
  searchAll();
} else {
  $("list").focus();
  $("list").setSelectionRange(0, 0);
  $("list").scrollTop = 0;
}
