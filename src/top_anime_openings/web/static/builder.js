// The builder: every choice about how the video looks, next to a picture of the result.
// Each tab is one moment of the video, and shows only what belongs to that moment.

import { between, cardKeys, wordKeys } from "./keyframes.js";
import { language, t } from "./strings.js";
import { createTimeline } from "./timeline.js";

const $ = (id) => document.getElementById(id);
const LOOK_KEY = "tao-look";
const SAVED_KEY = "tao-saved-looks";
const OUTPUT_DEFAULTS = { transition_mode: "number", transition_duration: 0.5, intro_seconds: 3.5 };
const PIECES = ["song", "anime", "artists", "studios", "season", "theme", "text"];
// In the order they are seen in the video, after the choices that apply to all of it.
const TABS = ["general", "intro", "card", "caption", "end", "first"];
const PREVIEW_DELAY = 180;
const MAX_KEYS = 12;

const calm = matchMedia("(prefers-reduced-motion: reduce)");
const clone = (value) => structuredClone(value);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function readStored(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}

const rounded = (value) => Math.round(value * 1000) / 1000;
const within = (value, low, high) => Math.min(high, Math.max(low, value));

export function createBuilder({ h, api, explain, project, changed, setTitle }) {
  let options = null; // the default style, the presets and the limits, from the server
  let look = null; // { style, transition_mode, transition_duration, intro_seconds }
  let fonts = [];
  let history = [];
  let at = 0;
  let tab = "general";
  let shown = null; // what the server said about the last picture
  let playhead = null; // seconds on the timeline; null lets the server pick
  let picked = null; // { track, index } in the timeline
  let expanded = false; // whether the timeline shows every line
  let sample = null; // the position whose opening is shown
  let comparing = false;
  let syncs = []; // one per control, to show the current value
  let built = false;
  let loading = null;
  let timer = 0;
  let still = null;
  let clip = null;
  let playing = false;
  let drawing = false;
  let outdated = false;
  let autoplay = false;
  let thumbsFor = "";
  let thumbsStop = null;

  const defaults = () => ({ style: clone(options.default), ...OUTPUT_DEFAULTS });

  // --- state ---------------------------------------------------------------

  async function load() {
    loading ??= (async () => {
      options = await api("/api/style", { method: "GET" });
      look = defaults();
      const stored = readStored(LOOK_KEY, null);
      if (stored) {
        // A look saved by an older version, or with a font since removed, may no longer fit.
        look = await check(stored).catch((error) => {
          if (error.code === "gone") throw error;
          return defaults();
        });
      }
      history = [clone(look)];
      at = 0;
    })().catch((error) => {
      loading = null;
      throw error;
    });
    return loading;
  }

  /** Let the server read a look, so that only valid ones are ever used. */
  async function check(data) {
    const read = await api("/api/style/check", { body: data });
    const filled = defaults();
    for (const key of ["style", ...Object.keys(OUTPUT_DEFAULTS)]) {
      if (read[key] !== null && read[key] !== undefined) filled[key] = read[key];
    }
    return filled;
  }

  const walk = (path) => {
    const keys = path.split(".");
    const last = keys.pop();
    return [keys.reduce((node, key) => node[key], look), last];
  };
  const get = (path) => {
    const [node, key] = walk(path);
    return node[key];
  };

  function persist() {
    if (same(look, defaults())) localStorage.removeItem(LOOK_KEY);
    else localStorage.setItem(LOOK_KEY, JSON.stringify(look));
    changed();
  }

  /** Remember a finished change, for undo. */
  function commit() {
    if (same(history[at], look)) return;
    history.splice(at + 1, Infinity, clone(look));
    if (history.length > 100) history.shift();
    at = history.length - 1;
    drawHistory();
  }

  /** Change the look in any way. `done` marks the end of a change, for undo. */
  function change(write, { done = true, motion = false, delay = PREVIEW_DELAY } = {}) {
    const next = clone(look);
    write(next);
    if (!same(next, look)) {
      look = next;
      comparing = false;
      persist();
      sync();
      drawTimeline();
      schedule(motion, delay);
    }
    if (done) commit();
  }

  function set(path, value, settings) {
    change((next) => {
      const keys = path.split(".");
      const last = keys.pop();
      keys.reduce((node, key) => node[key], next)[last] = value;
    }, settings);
  }

  function replace(next, settings) {
    change((draft) => Object.assign(draft, clone(next)), settings);
  }

  function travel(step) {
    if (!history[at + step]) return;
    at += step;
    look = clone(history[at]);
    persist();
    sync();
    drawTimeline();
    drawHistory();
    schedule(false);
  }

  function drawHistory() {
    $("undo").disabled = at === 0;
    $("redo").disabled = at === history.length - 1;
  }

  function sync() {
    for (const update of syncs) update();
  }

  // --- limits --------------------------------------------------------------

  function schemaOf(path) {
    const root = options.schema;
    const deref = (node) => (node.$ref ? root.$defs[node.$ref.split("/").pop()] : node);
    let node = root;
    for (const key of path.split(".").slice(1)) node = deref(deref(node).properties[key]);
    return node;
  }

  // --- controls ------------------------------------------------------------

  let nextId = 0;
  const uid = () => `b${nextId++}`;

  /** Register how a control shows the state, and whether it has any effect now. */
  function control(element, update, when) {
    syncs.push(() => {
      if (when) element.hidden = !when();
      if (update) update();
    });
    return element;
  }

  const row = (label, input, extra) =>
    h("div", { className: "row" }, h("label", { htmlFor: input.id }, label), input, extra);

  function range(path, label, { min, max, step = 1, unit = "", percent = false, ...rest } = {}) {
    const limits = path.startsWith("style.") ? schemaOf(path) : {};
    const input = h("input", {
      type: "range",
      id: uid(),
      min: min ?? limits.minimum,
      max: max ?? limits.maximum,
      step,
    });
    const output = h("output", { htmlFor: input.id });
    const show = (value) => {
      const shown = percent ? Math.round(value * 100) : Math.round(value * 100) / 100;
      output.textContent = `${shown}${percent ? "%" : unit}`;
      input.setAttribute("aria-valuetext", output.textContent);
    };
    input.addEventListener("input", () => set(path, Number(input.value), { ...rest, done: false }));
    input.addEventListener("change", () => set(path, Number(input.value), rest));
    return control(row(label, input, output), () => {
      input.value = get(path);
      show(get(path));
    }, rest.when);
  }

  function select(path, label, choices, { number = false, ...rest } = {}) {
    const input = h("select", { id: uid() });
    const fill = () => {
      const list = typeof choices === "function" ? choices() : choices;
      input.replaceChildren(...list.map(([value, text]) => h("option", { value: String(value) }, text)));
    };
    input.addEventListener("change", () => {
      const raw = input.value;
      set(path, raw === "null" ? null : number ? Number(raw) : raw, rest);
    });
    return control(row(label, input), () => {
      fill();
      input.value = String(get(path));
    }, rest.when);
  }

  function choice(path, label, choices, rest = {}) {
    const name = uid();
    const inputs = choices.map(([value, text]) => {
      const input = h("input", { type: "radio", name, value: String(value) });
      input.addEventListener("change", () => set(path, value, rest));
      return h("label", {}, input, h("span", {}, text));
    });
    const element = h("fieldset", { className: "row segmented" }, h("legend", {}, label), h("div", {}, ...inputs));
    return control(element, () => {
      for (const input of element.querySelectorAll("input")) input.checked = input.value === String(get(path));
    }, rest.when);
  }

  function toggle(path, label, rest = {}) {
    const input = h("input", { type: "checkbox", id: uid() });
    input.addEventListener("change", () => set(path, input.checked, rest));
    const element = h("label", { className: "row switch" }, input, h("span", {}, label));
    return control(element, () => (input.checked = get(path)), rest.when);
  }

  function words(path, label, rest = {}) {
    const input = h("input", { type: "text", id: uid(), maxLength: schemaOf(path).maxLength });
    input.addEventListener("input", () => set(path, input.value, { ...rest, done: false }));
    input.addEventListener("change", () => commit());
    return control(row(label, input), () => {
      if (input.value !== get(path)) input.value = get(path);
    }, rest.when);
  }

  function colour(path, label, rest = {}) {
    const input = h("input", { type: "color", id: uid() });
    input.addEventListener("input", () => set(path, input.value.toUpperCase(), { ...rest, done: false }));
    input.addEventListener("change", () => commit());
    return control(row(label, input), () => (input.value = get(path).toLowerCase()), rest.when);
  }

  /** A colour that may follow the colours of the style, or be any other. */
  function ink(path, label, { keywords = ["text", "accent"], ...rest } = {}) {
    const kind = h("select", { id: uid() });
    const custom = h("input", { type: "color", "aria-label": `${label}: ${t("b_ownColour")}` });
    for (const keyword of keywords) kind.append(h("option", { value: keyword }, t(`b_ink_${keyword}`)));
    kind.append(h("option", { value: "own" }, t("b_ownColour")));
    kind.addEventListener("change", () =>
      set(path, kind.value === "own" ? custom.value.toUpperCase() : kind.value, rest),
    );
    custom.addEventListener("input", () => set(path, custom.value.toUpperCase(), { ...rest, done: false }));
    custom.addEventListener("change", () => commit());
    return control(row(label, kind, custom), () => {
      const value = get(path);
      const own = value.startsWith("#");
      kind.value = own ? "own" : value;
      custom.hidden = !own;
      if (own) custom.value = value.toLowerCase();
    }, rest.when);
  }

  const fontName = (id) => fonts.find((font) => font.id === id)?.name ?? t("b_missingFont");

  function fontChoices(roles) {
    return () => {
      const list = fonts.map((font) => [font.id, font.name]);
      if (!roles) return list;
      return [
        ["display", t("b_fontDisplay", { name: fontName(look.style.fonts.display) })],
        ["text", t("b_fontText", { name: fontName(look.style.fonts.text) })],
        ...list,
      ];
    };
  }

  const pairs = (prefix, values) => values.map((value) => [value, t(`${prefix}_${value}`)]);
  const cases = () => pairs("b_case", ["as_is", "upper", "lower"]);
  const aligns = () => pairs("b_align", ["left", "center", "right"]);
  const easings = () => pairs("b_easing", ["smooth", "gentle", "in_out", "linear", "overshoot", "bounce"]);
  const motions = () =>
    pairs("b_motion", ["rise", "drop", "left", "right", "fade", "pop", "typewriter", "wipe", "none"]);
  const seconds = (path, label, settings = {}) =>
    range(path, label, { step: 0.05, unit: " s", ...settings });

  // --- groups --------------------------------------------------------------

  function subheading(text, when) {
    return control(h("h3", {}, text), null, when);
  }

  function hint(text, when) {
    return control(h("p", { className: "hint" }, text), null, when);
  }

  /** A part of the panel that opens, with its own way back to normal. */
  function group(key, paths, open, ...children) {
    const restore = h("button", { type: "button", className: "link" }, t("b_resetGroup"));
    restore.addEventListener("click", () => {
      const next = clone(look);
      const normal = defaults();
      for (const path of paths) {
        const keys = path.split(".");
        const last = keys.pop();
        const from = keys.reduce((node, part) => node[part], normal);
        keys.reduce((node, part) => node[part], next)[last] = from[last];
      }
      replace(next);
    });
    control(restore, () => {
      const normal = defaults();
      const value = (root, path) => path.split(".").reduce((node, part) => node[part], root);
      restore.disabled = paths.every((path) => same(value(look, path), value(normal, path)));
    });
    return h(
      "details",
      { className: "group", id: `group-${key}`, open },
      h("summary", {}, t(`b_group_${key}`)),
      h("div", { className: "body" }, ...children, restore),
    );
  }

  function pieceControls(name) {
    const base = `style.pieces.${name}`;
    const number = name === "number";
    return [
      number ? select(`${base}.place`, t("b_place"), pairs("b_numberPlace", schemaOf(`${base}.place`).enum)) : null,
      name === "text" ? words(`${base}.content`, t("b_content")) : null,
      name === "text" ? select(`${base}.place`, t("b_place"), pairs("b_textPlace", schemaOf(`${base}.place`).enum)) : null,
      number ? words(`${base}.prefix`, t("b_prefix")) : null,
      number ? words(`${base}.suffix`, t("b_suffix")) : null,
      number
        ? range(`${base}.scale`, t("b_size"), { step: 0.05, percent: true })
        : range(`${base}.size`, t("b_size")),
      select(`${base}.font`, t("b_font"), fontChoices(true)),
      ink(`${base}.color`, t("b_colour")),
      choice(`${base}.case`, t("b_case"), cases()),
      range(`${base}.outline`, t("b_outline"), { step: 0.1, percent: true }),
      range(`${base}.halo`, t("b_halo"), { step: 0.05, percent: true }),
      range(`${base}.opacity`, t("b_opacity"), { step: 0.05, percent: true }),
    ];
  }

  function pieceRow(name) {
    const shownPiece = h("input", {
      type: "checkbox",
      "aria-label": t("b_showPiece", { name: t(`b_piece_${name}`) }),
    });
    shownPiece.addEventListener("change", () => set(`style.pieces.${name}.show`, shownPiece.checked));
    const details = h(
      "details",
      {},
      h("summary", {}, t(`b_piece_${name}`)),
      h("div", { className: "body" }, ...pieceControls(name)),
    );
    const item = h("li", { className: "piece", "data-piece": name }, shownPiece, details);
    if (name !== "number") {
      const move = (by) => {
        const order = [...look.style.layout.order];
        const from = order.indexOf(name);
        order.splice(from, 1);
        order.splice(from + by, 0, name);
        set("style.layout.order", order);
        item.querySelector(`[data-move="${by}"]:enabled, [data-move]:enabled`)?.focus();
      };
      const arrow = (by, sign) =>
        h(
          "button",
          {
            type: "button",
            className: "arrow",
            "data-move": by,
            "aria-label": t(by < 0 ? "b_moveUp" : "b_moveDown", { name: t(`b_piece_${name}`) }),
            onclick: () => move(by),
          },
          sign,
        );
      item.append(arrow(-1, "↑"), arrow(1, "↓"));
    }
    return control(item, () => {
      shownPiece.checked = look.style.pieces[name].show;
      item.classList.toggle("off", !shownPiece.checked);
      const index = look.style.layout.order.indexOf(name);
      for (const button of item.querySelectorAll("[data-move]")) {
        button.disabled = Number(button.dataset.move) < 0 ? index === 0 : index === PIECES.length - 1;
      }
    });
  }

  function piecesGroup() {
    const list = h("ul", { className: "pieces" });
    const rows = Object.fromEntries(["number", ...PIECES].map((name) => [name, pieceRow(name)]));
    let drawn = "";
    control(list, () => {
      const order = ["number", ...look.style.layout.order];
      // Moving rows would take the focus away, so only when the order changed.
      if (order.join() === drawn) return;
      drawn = order.join();
      const focused = document.activeElement;
      list.replaceChildren(...order.map((name) => rows[name]));
      if (list.contains(focused)) focused.focus();
    });
    return group(
      "pieces",
      ["style.pieces", "style.layout.order", "style.layout.details"],
      true,
      h("p", { className: "hint" }, t("b_piecesHelp")),
      list,
      choice("style.layout.details", t("b_details"), pairs("b_details", ["apart", "together"])),
    );
  }

  function positionPad() {
    const spots = [];
    for (const [y, vertical] of [[0, "top"], [0.5, "middle"], [1, "bottom"]]) {
      for (const [x, horizontal] of [[0, "left"], [0.5, "center"], [1, "right"]]) {
        const button = h("button", {
          type: "button",
          "aria-label": `${t(`b_v_${vertical}`)}, ${t(`b_h_${horizontal}`)}`,
        });
        button.addEventListener("click", () => {
          change((next) => Object.assign(next.style.layout, { x, y, align: horizontal }));
        });
        control(button, () => {
          const layout = look.style.layout;
          button.setAttribute("aria-pressed", String(layout.x === x && layout.y === y));
        });
        spots.push(button);
      }
    }
    return h("fieldset", { className: "row" }, h("legend", {}, t("b_position")), h("div", { className: "pad" }, ...spots));
  }

  function lettersGroup() {
    const upload = h("input", { type: "file", accept: ".ttf,.otf,font/ttf,font/otf" });
    const message = h("p", { className: "hint", role: "status" });
    upload.addEventListener("change", async () => {
      const file = upload.files[0];
      if (!file) return;
      message.textContent = t("b_fontCopying");
      try {
        const font = await api(`/api/fonts?name=${encodeURIComponent(file.name)}`, { method: "PUT", body: file });
        fonts = await api("/api/fonts", { method: "GET" });
        message.textContent = t("b_fontAdded", { name: font.name });
        set("style.fonts.display", font.id);
        sync();
      } catch (error) {
        message.textContent = error.code === "input" ? t("b_badFont") : explain(error);
      }
      upload.value = "";
    });

    const palette = h("div", { className: "palette" });
    control(palette, () => {
      const colours = look.style.colors.palette;
      if (palette.childElementCount !== colours.length + 1) {
        const swatches = colours.map((_, index) => {
          const input = h("input", { type: "color", "aria-label": t("b_paletteColour", { n: index + 1 }) });
          const write = (done) => {
            const next = [...look.style.colors.palette];
            next[index] = input.value.toUpperCase();
            set("style.colors.palette", next, { done });
          };
          input.addEventListener("input", () => write(false));
          input.addEventListener("change", () => write(true));
          return h("span", {}, input);
        });
        const add = h("button", { type: "button", className: "arrow", "aria-label": t("b_addColour") }, "+");
        add.addEventListener("click", () =>
          set("style.colors.palette", [...look.style.colors.palette, "#FFFFFF"]),
        );
        const drop = h("button", { type: "button", className: "arrow", "aria-label": t("b_dropColour") }, "−");
        drop.addEventListener("click", () => set("style.colors.palette", look.style.colors.palette.slice(0, -1)));
        palette.replaceChildren(...swatches, h("span", {}, drop, add));
      }
      const inputs = palette.querySelectorAll("input");
      colours.forEach((value, index) => (inputs[index].value = value.toLowerCase()));
      const [drop, add] = palette.querySelectorAll("button");
      drop.disabled = colours.length <= 2;
      add.disabled = colours.length >= 8;
    }, () => look.style.colors.accent_from === "palette");

    return group(
      "letters",
      ["style.fonts", "style.colors"],
      false,
      select("style.fonts.display", t("b_displayFont"), fontChoices(false)),
      select("style.fonts.text", t("b_textFont"), fontChoices(false)),
      h("label", { className: "link file" }, h("span", {}, t("b_addFont")), upload),
      message,
      choice("style.colors.accent_from", t("b_accentFrom"), pairs("b_accent", ["video", "fixed", "palette"])),
      colour("style.colors.accent", t("b_accentColour"), { when: () => look.style.colors.accent_from === "fixed" }),
      palette,
      colour("style.colors.text", t("b_textColour")),
      colour("style.colors.outline", t("b_outlineColour")),
    );
  }

  function placeGroup() {
    const boxed = () => look.style.background.type !== "none";
    return group(
      "place",
      ["style.layout.x", "style.layout.y", "style.layout.align", "style.layout.margin_x", "style.layout.margin_y",
        "style.layout.spacing", "style.layout.gap", "style.layout.width", "style.background"],
      false,
      positionPad(),
      h("p", { className: "hint" }, t("b_dragHelp")),
      range("style.layout.x", t("b_across"), { step: 0.01, percent: true }),
      range("style.layout.y", t("b_down"), { step: 0.01, percent: true }),
      choice("style.layout.align", t("b_align"), aligns()),
      range("style.layout.margin_x", t("b_marginX")),
      range("style.layout.margin_y", t("b_marginY")),
      range("style.layout.spacing", t("b_spacing"), { step: 0.05, percent: true }),
      range("style.layout.gap", t("b_gap")),
      range("style.layout.width", t("b_width"), { step: 0.01, percent: true }),
      choice("style.background.type", t("b_background"), pairs("b_backgroundType", ["none", "box", "bar"])),
      ink("style.background.color", t("b_backgroundColour"), { when: boxed }),
      range("style.background.opacity", t("b_opacity"), { step: 0.05, percent: true, when: boxed }),
      range("style.background.padding", t("b_padding"), { when: boxed }),
      range("style.background.radius", t("b_radius"), { when: () => look.style.background.type === "box" }),
    );
  }

  /** The movement chosen from a list. Choosing points starts from the movement there was. */
  function movementSelect(base, entering) {
    const input = h("select", { id: uid() });
    input.append(...motions().map(([value, text]) => h("option", { value }, text)));
    input.addEventListener("change", () => {
      change(
        (next) => {
          const motion = base.split(".").slice(1).reduce((node, key) => node[key], next.style);
          const untouched = same(motion.keys, schemaDefaults(base).keys);
          if (input.value === "custom" && untouched) Object.assign(motion, wordKeys(motion, entering));
          motion.type = input.value;
        },
        { motion: true },
      );
    });
    return control(row(t("b_movement"), input), () => (input.value = get(`${base}.type`)));
  }

  const schemaDefaults = (path) =>
    path.split(".").slice(1).reduce((node, key) => node[key], options.default);

  function motionControls(base, entering) {
    const moving = () => get(`${base}.type`) !== "none";
    const preset = () => !["none", "custom"].includes(get(`${base}.type`));
    return [
      movementSelect(base, entering),
      seconds(`${base}.duration`, t("b_duration"), { when: moving, motion: true }),
      select(`${base}.easing`, t("b_easing"), easings(), { when: preset, motion: true }),
      seconds(`${base}.stagger`, t("b_stagger"), { step: 0.01, when: moving, motion: true }),
      seconds(`${base}.delay`, t("b_delay"), { step: 0.1, motion: true }),
    ];
  }

  const ownPaths = (key) => ["number", ...PIECES].map((name) => `style.pieces.${name}.${key}`);

  function entranceGroup() {
    return group(
      "entrance",
      ["style.timing", "style.entrance", ...ownPaths("entrance")],
      false,
      choice("style.timing.show", t("b_when"), pairs("b_show", ["all", "start", "ends"])),
      seconds("style.timing.seconds", t("b_showSeconds"), {
        step: 0.5,
        when: () => look.style.timing.show !== "all",
      }),
      h("p", { className: "hint" }, t("b_tracksHelp")),
      ...motionControls("style.entrance", true),
    );
  }

  function exitGroup() {
    return group(
      "exit",
      ["style.exit", ...ownPaths("exit")],
      true,
      h("p", { className: "hint" }, t("b_tracksHelp")),
      ...motionControls("style.exit", false),
    );
  }

  function transitionSelect() {
    return select("transition_mode", t("b_transition"), pairs("b_transition", ["number", "fade", "crossfade", "none"]), {
      motion: true,
    });
  }

  function passingGroup() {
    return group(
      "passing",
      ["transition_mode", "transition_duration"],
      true,
      transitionSelect(),
      seconds("transition_duration", t("b_transitionLength"), {
        min: 0,
        max: 5,
        step: 0.1,
        when: () => ["fade", "crossfade"].includes(look.transition_mode),
        motion: true,
      }),
    );
  }

  const carded = () => look.transition_mode === "number" && look.style.card.look !== "off";

  function cardGroup() {
    return group(
      "card",
      ["style.card.look", "style.card.color", "style.card.numeral", "style.card.font", "style.card.size"],
      true,
      transitionSelect(),
      hint(t("b_noCard"), () => look.transition_mode !== "number"),
      choice("style.card.look", t("b_cardLook"), pairs("b_cardLook", ["window", "solid", "off"]), {
        when: () => look.transition_mode === "number",
      }),
      ink("style.card.color", t("b_cardColour"), { when: carded }),
      ink("style.card.numeral", t("b_numeralColour"), {
        when: () => carded() && look.style.card.look === "solid",
      }),
      select("style.card.font", t("b_font"), fontChoices(true), { when: carded }),
      range("style.card.size", t("b_numberHeight"), { step: 0.01, percent: true, when: carded }),
    );
  }

  /** A way for the card to move; choosing points starts from the one there was. */
  function cardMovement(path, label, choices, entering) {
    const input = h("select", { id: uid() });
    const key = entering ? "enter_keys" : "leave_keys";
    input.append(...choices.map(([value, text]) => h("option", { value }, text)));
    input.addEventListener("change", () => {
      change(
        (next) => {
          const card = next.style.card;
          if (input.value === "custom" && same(card[key], options.default.card[key])) {
            card[key] = clone(cardKeys(card, entering));
          }
          card[path.split(".").pop()] = input.value;
        },
        { motion: true },
      );
    });
    return control(row(label, input), () => (input.value = get(path)), carded);
  }

  function cardMotionGroup() {
    const see = { when: carded, motion: true };
    const preset = () => carded() && !(look.style.card.arrival === "custom" && look.style.card.exit === "custom");
    return group(
      "cardMotion",
      ["enter", "hold", "leave", "arrival", "exit", "easing", "enter_keys", "leave_keys"].map(
        (name) => `style.card.${name}`,
      ),
      false,
      cardMovement("style.card.arrival", t("b_arrival"), pairs("b_arrival", ["settle", "custom"]), true),
      cardMovement("style.card.exit", t("b_cardExit"), pairs("b_exitKind", ["zoom", "up", "left", "wipe", "fade", "custom"]), false),
      select("style.card.easing", t("b_easing"), easings(), { when: preset, motion: true }),
      seconds("style.card.enter", t("b_enter"), see),
      seconds("style.card.hold", t("b_hold"), see),
      seconds("style.card.leave", t("b_leave"), see),
    );
  }

  function titleGroup() {
    const input = h("input", { type: "text", id: uid(), maxLength: 80 });
    input.addEventListener("input", () => {
      setTitle(input.value);
      schedule(false);
    });
    return control(row(t("videoTitle"), input), () => {
      if (input !== document.activeElement) input.value = project().title;
    });
  }

  function introGroup() {
    const moving = { motion: true };
    const on = () => look.intro_seconds > 0;
    const shownIntro = h("input", { type: "checkbox" });
    shownIntro.addEventListener("change", () => set("intro_seconds", shownIntro.checked ? 3.5 : 0));
    const enabled = control(
      h("label", { className: "row switch" }, shownIntro, h("span", {}, t("b_introOn"))),
      () => (shownIntro.checked = on()),
    );
    const titled = () => on() && look.style.intro.motion.type !== "none";
    const preset = () => on() && !["none", "custom"].includes(look.style.intro.motion.type);
    const movement = movementSelect("style.intro.motion", true);
    control(movement, null, on);
    return group(
      "intro",
      ["intro_seconds", "style.intro"],
      true,
      titleGroup(),
      enabled,
      seconds("intro_seconds", t("b_introLength"), { min: 1, max: 30, step: 0.5, when: on, ...moving }),
      select("style.intro.font", t("b_font"), fontChoices(true), { when: on }),
      ink("style.intro.color", t("b_colour"), { when: on }),
      choice("style.intro.case", t("b_case"), cases(), { when: on }),
      range("style.intro.size", t("b_size"), { step: 0.05, percent: true, when: on }),
      choice("style.intro.position", t("b_titlePlace"), pairs("b_v", ["top", "middle", "bottom"]), { when: on }),
      choice("style.intro.align", t("b_align"), aligns(), { when: on }),
      movement,
      seconds("style.intro.motion.duration", t("b_duration"), { when: titled, ...moving }),
      select("style.intro.motion.easing", t("b_easing"), easings(), { when: preset, ...moving }),
      seconds("style.intro.motion.stagger", t("b_stagger"), { step: 0.01, when: titled, ...moving }),
      seconds("style.intro.motion.delay", t("b_delay"), { step: 0.1, when: on, ...moving }),
      select(
        "style.intro.cuts",
        t("b_cuts"),
        [[null, t("b_automatic")], ...[1, 2, 3, 4, 6, 8, 12, 16, 24].map((n) => [n, String(n)])],
        { number: true, when: on, ...moving },
      ),
      hint(t("b_cutsHelp"), on),
      choice("style.intro.treatment", t("b_treatment"), pairs("b_treatment", ["two_tone", "dimmed", "flat"]), { when: on }),
      range("style.intro.brightness", t("b_brightness"), { step: 0.05, percent: true, when: on }),
    );
  }

  function firstGroup() {
    const first = () => look.style.first.enabled;
    return group(
      "first",
      ["style.first"],
      true,
      toggle("style.first.enabled", t("b_firstOn")),
      range("style.first.scale", t("b_size"), { step: 0.01, percent: true, when: first }),
      ink("style.first.color", t("b_colour"), { keywords: ["same", "text", "accent"], when: first }),
    );
  }

  function countdownGroup() {
    const rolling = () => carded() && look.style.card.roll;
    return group(
      "countdown",
      ["style.card.roll", "style.card.roll_length", "style.card.roll_seconds"],
      true,
      hint(t("b_noCard"), () => !carded()),
      hint(t("b_countdownHelp"), () => carded() && !project().output.countdown),
      toggle("style.card.roll", t("b_roll"), { when: carded, motion: true }),
      range("style.card.roll_length", t("b_rollLength"), { when: rolling, motion: true }),
      seconds("style.card.roll_seconds", t("b_rollSeconds"), { step: 0.1, when: rolling, motion: true }),
    );
  }

  function progressGroup() {
    const line = () => look.style.progress.show;
    return group(
      "progress",
      ["style.progress"],
      false,
      toggle("style.progress.show", t("b_progressOn")),
      choice("style.progress.place", t("b_place"), pairs("b_v", ["top", "bottom"]), { when: line }),
      range("style.progress.thickness", t("b_thickness"), { when: line }),
      ink("style.progress.color", t("b_colour"), { when: line }),
    );
  }

  // --- presets and saved looks ---------------------------------------------

  const presetLook = (name) => ({ ...defaults(), style: clone(options.presets[name]) });

  function presetsGroup() {
    const buttons = Object.keys(options.presets).map((name) => {
      const image = h("img", { alt: "", "data-preset": name });
      const button = h("button", { type: "button", className: "preset" }, image, h("span", {}, t(`b_preset_${name}`)));
      button.addEventListener("click", () => replace(presetLook(name), { motion: true }));
      return control(button, () => button.setAttribute("aria-pressed", String(same(look, presetLook(name)))));
    });

    const saved = h("ul", { className: "saved" });
    const drawSaved = () => {
      const list = readStored(SAVED_KEY, []);
      saved.replaceChildren(
        ...list.map((item) => {
          const apply = h("button", { type: "button", className: "link" }, item.name);
          apply.addEventListener("click", async () => {
            try {
              replace(await check(item.look), { motion: true });
              message.textContent = "";
            } catch (error) {
              message.textContent = explain(error);
            }
          });
          const remove = h(
            "button",
            { type: "button", className: "arrow", "aria-label": t("b_forget", { name: item.name }) },
            "×",
          );
          remove.addEventListener("click", () => {
            localStorage.setItem(SAVED_KEY, JSON.stringify(list.filter((other) => other.name !== item.name)));
            drawSaved();
            name.focus();
          });
          return h("li", {}, apply, remove);
        }),
      );
    };

    const name = h("input", { type: "text", id: uid(), maxLength: 40 });
    const message = h("p", { className: "hint", role: "status" });
    const keep = h("button", { type: "submit", className: "small" }, t("b_save"));
    const form = h("form", { className: "save" }, row(t("b_saveName"), name), keep);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const label = name.value.trim();
      if (!label) return name.focus();
      const list = readStored(SAVED_KEY, []).filter((item) => item.name !== label);
      list.push({ name: label, look });
      localStorage.setItem(SAVED_KEY, JSON.stringify(list));
      name.value = "";
      message.textContent = t("b_savedAs", { name: label });
      drawSaved();
    });

    const exporting = h("button", { type: "button", className: "link" }, t("b_export"));
    exporting.addEventListener("click", () => {
      const file = new Blob([JSON.stringify(look, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(file);
      h("a", { href: url, download: t("b_exportName") }).click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    const file = h("input", { type: "file", accept: ".json,application/json" });
    file.addEventListener("change", async () => {
      const chosen = file.files[0];
      if (!chosen) return;
      try {
        replace(await check(JSON.parse(await chosen.text())), { motion: true });
        message.textContent = t("b_imported");
      } catch (error) {
        message.textContent = error.code && error.code !== "input" ? explain(error) : t("b_badFile");
      }
      file.value = "";
    });
    drawSaved();

    return h(
      "details",
      { className: "group", id: "group-presets", open: true },
      h("summary", {}, t("b_group_presets")),
      h(
        "div",
        { className: "body" },
        h("div", { className: "presets" }, ...buttons),
        h("h3", {}, t("b_yourStyles")),
        saved,
        form,
        h(
          "div",
          { className: "files" },
          exporting,
          h("label", { className: "link file" }, h("span", {}, t("b_import")), file),
        ),
        message,
      ),
    );
  }

  /** Real pictures of each ready-made look, one at a time. */
  async function drawThumbnails() {
    const { title, output, entries } = project();
    const wanted = JSON.stringify([title, output, entries]);
    if (wanted === thumbsFor) return;
    thumbsStop?.abort();
    const running = (thumbsStop = new AbortController());
    let waiting = false;
    for (const image of $("panel").querySelectorAll("img[data-preset]")) {
      const name = image.dataset.preset;
      try {
        const found = await api("/api/preview", {
          signal: running.signal,
          body: {
            moment: "caption",
            kind: "still",
            channel: `thumb-${name}`,
            title,
            output: { ...output, ...presetLook(name) },
            entries,
          },
        });
        image.src = found.url;
        waiting ||= found.waiting;
      } catch (error) {
        if (error.name === "AbortError") return;
      }
    }
    if (!waiting) thumbsFor = wanted;
    else setTimeout(() => !running.signal.aborted && drawThumbnails(), 3000);
  }

  // --- the timeline --------------------------------------------------------

  const timeline = createTimeline({
    h,
    root: $("tracks"),
    edit: {
      scrub,
      select: pick,
      addKey,
      deleteKey,
      moveKey,
      moveBar: (id, start) => change((next) => subject(next, id).move(start), { done: false, delay: 60 }),
      resizeBar: (id, end) => change((next) => subject(next, id).resize(end), { done: false, delay: 60 }),
      done: commit,
    },
  });

  /** The pieces on screen, and the turn of the first line of each. */
  function layers() {
    const names = shown?.layers ?? [];
    return names.map((name, index) => ({ name, index })).filter((item) => names.indexOf(item.name) === item.index);
  }

  /** Only the lines with a movement of their own, unless all were asked for. */
  function lineIds() {
    const key = tab === "end" ? "exit" : "entrance";
    return layers()
      .map((item) => item.name)
      .filter((name) => expanded || picked?.track === name || look.style.pieces[name][key]);
  }

  function trackIds() {
    if (!shown || tab === "general") return [];
    if (tab === "caption" || tab === "end") return ["all", ...lineIds()];
    if (tab === "intro") return look.intro_seconds > 0 ? ["title"] : [];
    return shown.phases ? ["arrive", "leave"] : [];
  }

  /** What a track moves, read from and written to a look. */
  function subject(state, id) {
    const style = state.style;
    if (id === "arrive" || id === "leave") return cardSubject(style.card, id === "arrive");
    const entering = tab !== "end";
    const key = entering ? "entrance" : "exit";
    const shared = id === "title" ? style.intro.motion : style[key];
    const piece = id === "all" || id === "title" ? null : style.pieces[id];
    const own = piece?.[key] ?? null;
    const motion = own ?? shared;
    // Which line this is, in the order in which lines arrive.
    const found = layers().find((item) => item.name === id);
    const turn = found ? (entering ? found.index : shown.layers.length - 1 - found.index) : 0;
    const wait = own ? 0 : turn * motion.stagger;
    const duration = motion.type === "none" ? 0 : motion.duration;
    const start = entering ? motion.delay + wait : -(motion.delay + wait) - duration;

    /** The motion this track may change: a line that follows the others leaves them first. */
    const mine = () => {
      if (!piece) return shared;
      piece[key] ??= { ...clone(shared), delay: rounded(within(shared.delay + turn * shared.stagger, 0, 5)), stagger: 0 };
      return piece[key];
    };
    const timing = (target, from, to) => {
      target.duration = rounded(within(to - from, 0.1, 3));
      target.delay = rounded(within(entering ? from : -to, 0, 5));
    };
    return {
      entering,
      start,
      duration,
      own: piece ? Boolean(own) : null,
      card: false,
      keys: () => wordKeys(motion, entering).keys,
      ghost: motion.type !== "custom",
      mask: () => wordKeys(motion, entering).mask,
      custom() {
        const target = mine();
        if (target.type !== "custom") Object.assign(target, clone(wordKeys(target, entering)), { type: "custom" });
        return target;
      },
      keysOf: (target) => target.keys,
      move(to) {
        const target = mine();
        timing(target, to, to + target.duration);
      },
      resize(end) {
        const target = mine();
        const from = entering ? target.delay : -target.delay - target.duration;
        timing(target, piece ? from : start, end);
      },
      follow() {
        piece[key] = null;
      },
      separate: mine,
    };
  }

  function cardSubject(card, entering) {
    const [enter, hold, leave] = shown.phases;
    const rolling = entering && tab === "first" && card.roll && project().output.countdown;
    const start = entering ? 0 : enter + hold;
    const duration = entering ? enter : leave;
    return {
      entering,
      start,
      duration,
      own: null,
      card: true,
      rolling,
      keys: () => (rolling ? [] : cardKeys(card, entering)),
      ghost: (entering ? card.arrival : card.exit) !== "custom",
      custom() {
        const key = entering ? "enter_keys" : "leave_keys";
        const type = entering ? "arrival" : "exit";
        if (card[type] !== "custom") Object.assign(card, { [key]: clone(cardKeys(card, entering)), [type]: "custom" });
        return card;
      },
      keysOf: () => card[entering ? "enter_keys" : "leave_keys"],
      // Moving the exit changes how long the number stands.
      move(to) {
        card.hold = rounded(within(to - card.enter, 0, 3));
      },
      resize(end) {
        if (rolling) card.roll_seconds = rounded(within(end, 0.5, 4));
        else if (entering) card.enter = rounded(within(end, 0.1, 2));
        else card.leave = rounded(within(end - start, 0.15, 2));
      },
    };
  }

  const locked = (item, key) => (item.entering ? key.at === 1 : key.at === 0);

  const trackLabel = (id) => t(`b_track_${id}`);

  function drawTimeline() {
    const ids = trackIds();
    if (picked && !ids.includes(picked.track)) picked = null;
    if (picked && picked.index >= subject(look, picked.track).keys().length) picked = null;
    const [from, to] = shown?.range ?? [0, 1];
    let [low, high] = [from, to];
    const tracks = ids.map((id) => {
      const item = subject(look, id);
      const end = item.start + item.duration;
      low = Math.min(low, item.start);
      high = Math.max(high, end);
      const note = item.rolling ? t("b_rolling") : item.own ? t("b_own") : "";
      return {
        id,
        label: trackLabel(id),
        note,
        ghost: item.ghost || item.own === false,
        selected: picked?.track === id,
        bar: {
          start: item.start,
          end,
          movable: item.card ? !item.entering : true,
          resizable: true,
        },
        keys: item.keys().map((key, index) => ({
          index,
          time: item.start + key.at * item.duration,
          locked: locked(item, key),
          end: key.at === 0 || key.at === 1,
          selected: picked?.track === id && picked.index === index,
        })),
      };
    });
    const time = playhead ?? shown?.time ?? 0;
    $("timeline").hidden = tab === "general" || !shown?.range;
    const scrubber = $("scrub");
    scrubber.min = low;
    scrubber.max = high;
    scrubber.value = time;
    timeline.draw({ range: [low, high], time, tracks });
    drawReadout(time);
    $("lines").hidden = tab !== "caption" && tab !== "end";
    $("lines").textContent = t(expanded ? "b_fewerLines" : "b_allLines");
    $("lines").setAttribute("aria-expanded", String(expanded));
    drawActions();
    drawInspector();
    drawHandle();
  }

  function drawReadout(time) {
    const key = tab === "end" ? "b_timeToEnd" : "b_timeValue";
    $("readout").textContent = t(key, { time: Math.abs(time).toFixed(2) });
    $("scrub").setAttribute("aria-valuetext", $("readout").textContent);
  }

  function drawActions() {
    const item = picked && subject(look, picked.track);
    const key = item && picked.index !== null ? item.keys()[picked.index] : null;
    $("add-key").disabled = !item || item.keys().length === 0;
    $("delete-key").disabled = !key || key.at === 0 || key.at === 1;
    $("own-motion").hidden = item?.own !== false;
    $("follow-motion").hidden = item?.own !== true;
  }

  function scrub(time) {
    playhead = rounded(time);
    timeline.time(playhead);
    $("scrub").value = playhead;
    drawReadout(playhead);
    autoplay = false;
    schedule(false, 30);
  }

  /** The instant whose picture shows a point: a frame shows where the movement is at its end. */
  function instant(item, at) {
    const time = item.start + at * item.duration;
    return at > 0 && shown ? time - 1 / shown.fps : time;
  }

  function pick(id, index) {
    picked = { track: id, index };
    if (index !== null) {
      const item = subject(look, id);
      scrub(instant(item, item.keys()[index].at));
    }
    drawTimeline();
  }

  function addKey(id, time) {
    const item = subject(look, id);
    const keys = item.keys();
    if (!keys.length || !item.duration) return;
    const at = rounded(within((time - item.start) / item.duration, 0, 1));
    const close = keys.findIndex((key) => Math.abs(key.at - at) < 0.02);
    if (close !== -1) return pick(id, close);
    if (keys.length >= MAX_KEYS) return setStatus(t("b_keyFull"));
    const index = keys.findIndex((key) => key.at > at);
    picked = { track: id, index };
    playhead = rounded(instant(item, at));
    change((next) => {
      const target = subject(next, id);
      const list = target.keysOf(target.custom());
      list.splice(index, 0, between(list, at));
    });
  }

  function deleteKey(id, index) {
    const key = subject(look, id).keys()[index];
    if (!key || key.at === 0 || key.at === 1) return;
    picked = { track: id, index: null };
    change((next) => {
      const item = subject(next, id);
      item.keysOf(item.custom()).splice(index, 1);
    });
  }

  function moveKey(id, index, time) {
    const item = subject(look, id);
    const keys = item.keys();
    const at = rounded(within((time - item.start) / item.duration, keys[index - 1].at + 0.02, keys[index + 1].at - 0.02));
    playhead = rounded(instant(item, at));
    change(
      (next) => {
        const target = subject(next, id);
        target.keysOf(target.custom())[index].at = at;
      },
      { done: false, delay: 60 },
    );
  }

  /** Change the values of the picked point. */
  function writeKey(values, settings) {
    const { track, index } = picked;
    change((next) => {
      const item = subject(next, track);
      Object.assign(item.keysOf(item.custom())[index], values);
    }, settings);
  }

  // --- the picked point ----------------------------------------------------

  let inspected = "";

  function drawInspector() {
    const item = picked && picked.index !== null ? subject(look, picked.track) : null;
    $("inspector").hidden = !item;
    if (!item) {
      inspected = "";
      return;
    }
    const keys = item.keys();
    const key = keys[picked.index];
    const id = `${tab}:${picked.track}:${picked.index}:${keys.length}:${item.ghost}:${language()}`;
    if (id !== inspected) {
      inspected = id;
      buildInspector(item, key, keys.length);
    }
    for (const input of $("inspector").querySelectorAll("[data-prop]")) {
      const prop = input.dataset.prop;
      if (input.type === "checkbox") input.checked = item.mask();
      else if (prop === "easing") input.value = key.easing;
      else if (input !== document.activeElement) input.value = rounded(key[prop] * Number(input.dataset.factor));
    }
  }

  function buildInspector(item, key, total) {
    const rest = locked(item, key);
    const [wide, high] = item.card ? [1920, 1080] : [1000, 600];
    // [property, smallest, largest on the slider, largest at all, shown times]
    const props = [
      ["x", -wide, wide, 1920, 1],
      ["y", -high, high, 1080, 1],
      ["scale", 0, 300, item.card ? 10000 : 800, 100],
      ["rotation", -360, 360, 720, 1],
      ["opacity", 0, 100, 100, 100],
      ...(item.card ? [] : [["blur", 0, 30, 30, 1]]),
    ];
    const fields = props.map(([prop, low, most, limit, factor]) => {
      const name = t(`b_prop_${prop}`);
      const slider = h("input", { type: "range", min: low, max: most, step: 1, "data-prop": prop, "data-factor": factor, "aria-label": name });
      const number = h("input", { type: "number", min: prop === "scale" || low >= 0 ? low : -limit, max: limit, step: 1, "data-prop": prop, "data-factor": factor, "aria-label": name });
      for (const input of [slider, number]) {
        const write = (done) => {
          if (input.value === "" || !input.validity.valid) return;
          writeKey({ [prop]: Number(input.value) / factor }, { done, delay: 60 });
        };
        input.addEventListener("input", () => write(false));
        input.addEventListener("change", () => write(true));
      }
      return h("div", { className: "prop" }, h("span", {}, name), slider, number);
    });

    const curve = h("select", { id: uid(), "data-prop": "easing" });
    curve.append(...schemaKeyEasings().map((value) => h("option", { value }, t(`b_key_${value}`))));
    curve.addEventListener("change", () => writeKey({ easing: curve.value }));

    const mask = h("input", { type: "checkbox", "data-prop": "mask" });
    mask.addEventListener("change", () => {
      const { track } = picked;
      change((next) => (subject(next, track).custom().mask = mask.checked));
    });

    const close = h("button", { type: "button", className: "link" }, t("b_close"));
    close.addEventListener("click", () => pick(picked.track, null));

    $("inspector").replaceChildren(
      h("h3", {}, t("b_keyTitle", { n: picked.index + 1, total, track: trackLabel(picked.track) })),
      h("p", { className: "hint" }, t(rest ? "b_keyLocked" : "b_dragKey")),
      ...(rest ? [] : fields),
      // The first point has nothing to arrive from.
      ...(picked.index > 0 ? [row(t("b_keyEasing"), curve)] : []),
      ...(item.card ? [] : [h("label", { className: "row switch" }, mask, h("span", {}, t("b_mask")))]),
      close,
    );
  }

  const schemaKeyEasings = () => options.schema.$defs.Key.properties.easing.enum;

  // --- the preview ---------------------------------------------------------

  function setStatus(text) {
    $("screen-status").textContent = text;
    $("screen-status").hidden = !text;
  }

  const moment = () => (tab === "general" ? "caption" : tab);

  function setTab(next) {
    tab = next;
    playhead = null;
    picked = null;
    shown = null;
    for (const input of document.querySelectorAll('input[name="moment"]')) input.checked = input.value === next;
    for (const name of TABS) $(`panel-${name}`).hidden = name !== next;
    $("panel").scrollTop = 0;
    $("still").hidden = true;
    drawTimeline();
    schedule(next !== "general", 0);
  }

  function request(kind, signal) {
    const { title, output, entries } = project();
    return api("/api/preview", {
      signal,
      body: {
        moment: moment(),
        kind,
        channel: `main-${kind}`,
        title,
        at: kind === "still" ? playhead : null,
        sample: tab === "first" || tab === "intro" ? null : sample,
        output: { ...output, ...(comparing ? defaults() : look) },
        entries,
      },
    });
  }

  /** Draw again, a moment after the last change. */
  function schedule(motion, delay = PREVIEW_DELAY) {
    autoplay ||= motion && !calm.matches;
    clearTimeout(timer);
    stopClip();
    timer = setTimeout(draw, delay);
  }

  async function draw() {
    // One picture at a time: while dragging, each finished one is shown and the latest follows.
    if (drawing) {
      outdated = true;
      return;
    }
    drawing = true;
    const running = (still = new AbortController());
    // Quick drawings need no notice.
    const notice = setTimeout(() => setStatus(t("b_drawing")), 500);
    try {
      const wanted = tab;
      const found = await request("still", running.signal);
      if (wanted !== tab) return;
      if (!found.url) {
        $("still").hidden = true;
        shown = null;
        drawTimeline();
        autoplay = false;
        setStatus(t("b_noIntro"));
        return;
      }
      const image = new Image();
      image.src = found.url;
      await image.decode();
      if (running.signal.aborted || wanted !== tab) return;
      $("still").src = found.url;
      $("still").hidden = false;
      if (!playing) $("motion").hidden = true;
      shown = found;
      drawTimeline();
      drawSamples();
      clearTimeout(notice);
      setStatus(comparing ? t("b_comparing") : "");
      $("preview-note").textContent = !found.video
        ? t("b_standIn")
        : found.calmed
          ? t("b_calmed")
          : found.waiting
            ? t("b_findingColour")
            : "";
      // The colour of a video takes a few seconds to be found the first time.
      if (found.waiting) setTimeout(() => still === running && draw(), 2000);
    } catch (error) {
      if (error.name !== "AbortError" && error.message !== "superseded") setStatus(explain(error));
    } finally {
      clearTimeout(notice);
      drawing = false;
      if (outdated) {
        outdated = false;
        draw();
      } else if (autoplay && shown) {
        autoplay = false;
        play();
      }
    }
  }

  function stopClip() {
    clip?.abort();
    playing = false;
    const video = $("motion");
    video.pause();
    video.hidden = true;
    $("play").textContent = t("b_play");
    drawHandle();
  }

  async function play() {
    stopClip();
    const running = (clip = new AbortController());
    $("play").setAttribute("aria-busy", "true");
    try {
      const found = await request("clip", running.signal);
      if (!found.url || running.signal.aborted) return;
      const video = $("motion");
      video.src = found.url;
      await video.play();
      if (running.signal.aborted) return;
      video.hidden = false;
      playing = true;
      $("play").textContent = t("b_stop");
      drawHandle();
      const follow = () => {
        if (!playing || running.signal.aborted) return;
        const time = within(found.begin + video.currentTime, found.range[0], found.range[1]);
        timeline.time(time);
        $("scrub").value = time;
        drawReadout(time);
        requestAnimationFrame(follow);
      };
      follow();
    } catch (error) {
      // A newer change interrupts playing; that is not a problem.
      if (error.name !== "AbortError" && error.message !== "superseded" && error.code) setStatus(explain(error));
    } finally {
      $("play").removeAttribute("aria-busy");
    }
  }

  function togglePlay() {
    if (!playing) return play();
    stopClip();
    scrub(playhead ?? shown?.time ?? 0);
  }

  /** Which opening the preview shows. */
  function drawSamples() {
    const list = $("sample");
    const { entries } = project();
    list.parentElement.hidden = tab === "intro" || entries.length < 2;
    list.disabled = tab === "first";
    const options_ = entries.map((entry) =>
      h("option", { value: entry.rank }, `${entry.rank}. ${entry.opening?.song ?? entry.title}`),
    );
    list.replaceChildren(...options_);
    list.value = String(shown?.rank ?? sample ?? 1);
  }

  // --- moving things on the picture ----------------------------------------

  /** Whether dragging the picture moves the picked point, rather than the captions. */
  function movingKey() {
    if (!picked || picked.index === null) return false;
    const item = subject(look, picked.track);
    return !locked(item, item.keys()[picked.index]);
  }

  function drawHandle() {
    const handle = $("handle");
    const captions = Boolean(shown?.box) && ["general", "caption", "end"].includes(tab);
    const key = movingKey();
    handle.hidden = !(captions || key);
    if (handle.hidden) return;
    const [x0, y0, x1, y1] = captions ? shown.box : [0, 0, 1, 1];
    handle.style.left = `${x0 * 100}%`;
    handle.style.top = `${y0 * 100}%`;
    handle.style.width = `${(x1 - x0) * 100}%`;
    handle.style.height = `${(y1 - y0) * 100}%`;
    handle.classList.toggle("whole", !captions);
    handle.setAttribute("aria-label", t(key ? "b_dragKey" : "b_handle"));
  }

  /** Move the picked point by parts of the screen. */
  function nudgeKey(dx, dy, done) {
    const { width, height } = project().output;
    const key = subject(look, picked.track).keys()[picked.index];
    writeKey(
      {
        x: Math.round(within(key.x + dx * 1080 * (width / height), -1920, 1920)),
        y: Math.round(within(key.y + dy * 1080, -1080, 1080)),
      },
      { done },
    );
  }

  function guides(x, y) {
    $("guide-v").hidden = x !== 0.5;
    $("guide-h").hidden = y !== 0.5;
  }

  function wireHandle() {
    const handle = $("handle");
    let drag = null;
    handle.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      // The captions are held where they rest, not where a running preview has them.
      if (playing) {
        stopClip();
        clearTimeout(timer);
      }
      handle.focus();
      handle.setPointerCapture(event.pointerId);
      const screen = $("screen").getBoundingClientRect();
      drag = { startX: event.clientX, startY: event.clientY, screen, key: movingKey(), x: 0, y: 0 };
      if (!drag.key) Object.assign(drag, { box: shown.box, free: shown.free, from: clone(look.style.layout) });
    });
    handle.addEventListener("pointermove", (event) => {
      if (!drag) return;
      drag.x = (event.clientX - drag.startX) / drag.screen.width;
      drag.y = (event.clientY - drag.startY) / drag.screen.height;
      if (drag.key) return;
      // Where the captions would come to rest, held by the middle of the screen when near.
      for (const [index, axis] of ["x", "y"].entries()) {
        const free = drag.free[index];
        let value = free > 0 ? within(drag.from[axis] + drag[axis] / free, 0, 1) : drag.from[axis];
        if (Math.abs(value - 0.5) * free < 0.02) value = 0.5;
        drag[`to${axis}`] = rounded(value);
        drag[axis] = (value - drag.from[axis]) * free;
      }
      const [x0, y0] = drag.box;
      handle.style.left = `${(x0 + drag.x) * 100}%`;
      handle.style.top = `${(y0 + drag.y) * 100}%`;
      guides(drag.tox, drag.toy);
    });
    const drop = () => {
      if (!drag) return;
      const done = drag;
      drag = null;
      guides();
      if (!done.x && !done.y) return drawHandle();
      if (done.key) nudgeKey(done.x, done.y, true);
      else change((next) => Object.assign(next.style.layout, { x: done.tox, y: done.toy }));
    };
    handle.addEventListener("pointerup", drop);
    handle.addEventListener("pointercancel", () => {
      drag = null;
      guides();
      drawHandle();
    });
    handle.addEventListener("keydown", (event) => {
      const step = event.shiftKey ? 0.1 : 0.02;
      const move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[event.key];
      if (!move) return;
      event.preventDefault();
      if (movingKey()) return nudgeKey(...move, true);
      change((next) => {
        const layout = next.style.layout;
        layout.x = rounded(within(layout.x + move[0], 0, 1));
        layout.y = rounded(within(layout.y + move[1], 0, 1));
      });
    });
  }

  // --- the page ------------------------------------------------------------

  const PANELS = {
    general: () => [presetsGroup(), lettersGroup()],
    intro: () => [introGroup()],
    card: () => [cardGroup(), cardMotionGroup()],
    caption: () => [piecesGroup(), placeGroup(), entranceGroup(), progressGroup()],
    end: () => [exitGroup(), passingGroup()],
    first: () => [firstGroup(), countdownGroup()],
  };

  function build() {
    syncs = [];
    inspected = "";
    const open = [...$("panel").querySelectorAll("details.group[open]")].map((element) => element.id);
    $("panel").replaceChildren(
      h("div", { id: "inspector", hidden: true }),
      ...TABS.map((name) => h("div", { id: `panel-${name}`, hidden: name !== tab }, ...PANELS[name]())),
    );
    if (built) {
      for (const element of $("panel").querySelectorAll("details.group")) element.open = open.includes(element.id);
    }
    const inputs = TABS.map((value) => {
      const input = h("input", { type: "radio", name: "moment", value, checked: value === tab });
      input.addEventListener("change", () => setTab(value));
      return h("label", {}, input, h("span", {}, t(`b_moment_${value}`)));
    });
    $("moments").replaceChildren(h("legend", { className: "hidden-text" }, t("b_moment")), ...inputs);
    $("still").alt = t("b_previewAlt");
    $("play").textContent = t("b_play");
    built = true;
    thumbsFor = "";
    sync();
    drawHistory();
    drawTimeline();
  }

  $("undo").addEventListener("click", () => travel(-1));
  $("redo").addEventListener("click", () => travel(1));
  $("reset-look").addEventListener("click", () => replace(defaults()));
  $("play").addEventListener("click", togglePlay);
  $("motion").addEventListener("ended", () => {
    playing = false;
    $("play").textContent = t("b_replay");
    drawHandle();
  });
  $("scrub").addEventListener("input", () => scrub(Number($("scrub").value)));
  $("add-key").addEventListener("click", () => addKey(picked.track, Number($("scrub").value)));
  $("delete-key").addEventListener("click", () => deleteKey(picked.track, picked.index));
  $("own-motion").addEventListener("click", () => change((next) => subject(next, picked.track).separate()));
  $("follow-motion").addEventListener("click", () => change((next) => subject(next, picked.track).follow()));
  $("lines").addEventListener("click", () => {
    expanded = !expanded;
    if (!expanded) picked = null;
    drawTimeline();
  });
  $("sample").addEventListener("change", () => {
    sample = Number($("sample").value);
    schedule(false, 0);
  });
  $("compare").addEventListener("click", () => {
    comparing = !comparing;
    $("compare").setAttribute("aria-pressed", String(comparing));
    schedule(false, 0);
  });
  wireHandle();
  document.addEventListener("keydown", (event) => {
    if (document.body.dataset.step !== "builder") return;
    if (event.code === "Space" && !event.target.closest("input, select, button, summary, a, textarea")) {
      event.preventDefault();
      togglePlay();
      return;
    }
    if (!(event.ctrlKey || event.metaKey) || event.target.matches('input[type="text"], input[type="number"]')) return;
    const key = event.key.toLowerCase();
    if (key === "z" || key === "y") {
      event.preventDefault();
      travel(key === "y" || event.shiftKey ? 1 : -1);
    }
  });

  const custom = () => localStorage.getItem(LOOK_KEY) !== null;

  return {
    /** Show the builder, with pictures of the openings now in the list. */
    async open() {
      try {
        await load();
        fonts = await api("/api/fonts", { method: "GET" });
      } catch (error) {
        setStatus(explain(error));
        return;
      }
      if (!built) build();
      else sync();
      comparing = false;
      $("compare").setAttribute("aria-pressed", "false");
      schedule(false, 0);
      drawThumbnails();
    },

    close() {
      clearTimeout(timer);
      outdated = false;
      autoplay = false;
      still?.abort();
      thumbsStop?.abort();
      stopClip();
    },

    translate() {
      if (!built) return;
      build();
      if (document.body.dataset.step === "builder") {
        schedule(false);
        drawThumbnails();
      }
    },

    /** Whether the video will look different from the normal design. */
    custom,

    /** What to add to the output settings of the video. */
    async output() {
      if (!custom()) return {};
      await load();
      return clone(look);
    },

    reset() {
      localStorage.removeItem(LOOK_KEY);
      if (options) {
        look = defaults();
        commit();
        if (built) sync();
      }
      changed();
    },
  };
}
