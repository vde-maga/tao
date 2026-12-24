// The timeline under the preview: one track for each thing that moves, with its points.

import { t } from "./strings.js";

// Points and bars are placed in steps of this many seconds.
export const STEP = 0.05;

/**
 * `edit` receives what the user does:
 * scrub(time), select(track, index|null), moveKey(track, index, time), addKey(track, time),
 * deleteKey(track, index), moveBar(track, start), resizeBar(track, end), done().
 */
export function createTimeline({ h, root, edit }) {
  let model = null;
  let lanes = [];
  let pressed = null; // the last press on a lane, to know two quick ones apart

  const percent = (time) => {
    const [from, to] = model.range;
    return `${((time - from) / (to - from || 1)) * 100}%`;
  };
  const snap = (time) => Math.round(time / STEP) * STEP;

  /** The time under the pointer, in the lane of a track. */
  function timeAt(lane, clientX) {
    const box = lane.getBoundingClientRect();
    const [from, to] = model.range;
    const part = Math.min(1, Math.max(0, (clientX - box.left) / box.width));
    return from + part * (to - from);
  }

  /** Whether this press is the second of two in the same place. The first may have redrawn. */
  function twice(event, track) {
    const again =
      pressed?.track === track && event.timeStamp - pressed.at < 450 && Math.abs(event.clientX - pressed.x) < 6;
    pressed = again ? null : { track, at: event.timeStamp, x: event.clientX };
    return again;
  }

  /** Follow the pointer until it is let go. The timeline may be drawn again meanwhile. */
  function drag(event, move) {
    event.preventDefault();
    event.stopPropagation();
    const track = event.target.closest("[data-track]").dataset.track;
    let moved = false;
    const at = (clientX) => timeAt(lanes.find((lane) => lane.dataset.track === track), clientX);
    const origin = at(event.clientX);
    const startX = event.clientX;
    const follow = (next) => {
      if (!moved && Math.abs(next.clientX - startX) < 4) return;
      moved = true;
      move(at(next.clientX) - origin);
    };
    const stop = () => {
      removeEventListener("pointermove", follow);
      removeEventListener("pointerup", stop);
      removeEventListener("pointercancel", stop);
      if (moved) edit.done();
    };
    addEventListener("pointermove", follow);
    addEventListener("pointerup", stop);
    addEventListener("pointercancel", stop);
  }

  function keyButton(track, key) {
    const button = h("button", {
      type: "button",
      className: `key${key.locked ? " locked" : ""}${track.ghost ? " ghost" : ""}`,
      "data-id": `${track.id}:${key.index}`,
      "aria-pressed": String(key.selected),
      "aria-label": t(key.locked ? "b_keyRest" : "b_keyAt", {
        track: track.label,
        time: key.time.toFixed(2),
      }),
    });
    button.style.left = percent(key.time);
    button.addEventListener("pointerdown", (event) => {
      edit.select(track.id, key.index);
      button.focus();
      // The two ends stay at the ends of the movement.
      if (!key.end) drag(event, (by) => edit.moveKey(track.id, key.index, snap(key.time + by)));
      else event.stopPropagation();
    });
    button.addEventListener("keydown", (event) => {
      const by = { ArrowLeft: -STEP, ArrowRight: STEP }[event.key];
      if (by && !key.end) {
        event.preventDefault();
        edit.moveKey(track.id, key.index, snap(key.time + by));
        edit.done();
      } else if (event.key === "Delete" || event.key === "Backspace") {
        event.preventDefault();
        edit.deleteKey(track.id, key.index);
      } else if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        edit.select(track.id, key.index);
      }
    });
    return button;
  }

  function lane(track) {
    const element = h("div", { className: "lane", "data-track": track.id });
    element.addEventListener("pointerdown", (event) => {
      if (event.target !== element) return;
      const time = timeAt(element, event.clientX);
      if (twice(event, track.id)) return edit.addKey(track.id, snap(time));
      edit.select(track.id, null);
      edit.scrub(time);
    });
    if (track.bar) {
      const { start, end, movable } = track.bar;
      const bar = h("div", {
        className: `bar${movable ? " movable" : ""}`,
        "data-id": `${track.id}:bar`,
      });
      bar.style.left = percent(start);
      bar.style.width = `calc(${percent(end)} - ${percent(start)})`;
      if (movable) {
        bar.tabIndex = 0;
        bar.setAttribute("role", "slider");
        bar.setAttribute("aria-label", t("b_barLabel", { track: track.label }));
        bar.setAttribute("aria-valuetext", t("b_barValue", { start: start.toFixed(2), end: end.toFixed(2) }));
        bar.addEventListener("pointerdown", (event) => {
          if (twice(event, track.id)) return edit.addKey(track.id, snap(timeAt(element, event.clientX)));
          edit.select(track.id, null);
          drag(event, (by) => edit.moveBar(track.id, snap(start + by)));
        });
        bar.addEventListener("keydown", (event) => {
          const by = { ArrowLeft: -STEP, ArrowRight: STEP }[event.key];
          if (!by) return;
          event.preventDefault();
          // With Shift the movement gets longer or shorter instead.
          if (event.shiftKey) edit.resizeBar(track.id, snap(end + by));
          else edit.moveBar(track.id, snap(start + by));
          edit.done();
        });
      }
      else {
        bar.addEventListener("pointerdown", (event) => {
          if (twice(event, track.id)) return edit.addKey(track.id, snap(timeAt(element, event.clientX)));
          edit.select(track.id, null);
        });
      }
      element.append(bar);
      if (track.bar.resizable) {
        const handle = h("div", { className: "resize", title: t("b_resize") });
        handle.style.left = percent(end);
        handle.addEventListener("pointerdown", (event) => drag(event, (by) => edit.resizeBar(track.id, snap(end + by))));
        element.append(handle);
      }
    }
    element.append(...track.keys.map((key) => keyButton(track, key)));
    const head = h("div", { className: "playhead" });
    head.style.left = percent(model.time);
    element.append(head);
    return element;
  }

  return {
    /** Draw `{range, time, tracks}`, keeping the focus where it was. */
    draw(next) {
      model = next;
      const focused = root.contains(document.activeElement) ? document.activeElement.dataset.id : null;
      lanes = model.tracks.map(lane);
      root.replaceChildren(
        ...model.tracks.map((track, index) => {
          const name = h(
            "button",
            {
              type: "button",
              className: "track-name",
              "data-id": `${track.id}:name`,
              "aria-pressed": String(track.selected),
              onclick: () => edit.select(track.id, null),
            },
            h("span", {}, track.label),
            track.note ? h("small", {}, track.note) : null,
          );
          return h("li", { className: `track${track.selected ? " selected" : ""}` }, name, lanes[index]);
        }),
      );
      if (focused) root.querySelector(`[data-id="${focused}"]`)?.focus({ preventScroll: true });
    },

    /** Only move the playhead, many times a second. */
    time(value) {
      if (!model) return;
      model.time = value;
      for (const head of root.querySelectorAll(".playhead")) head.style.left = percent(value);
    },
  };
}
