// What a ready-made movement looks like as points, so that it can be changed from there.

export const REST = { x: 0, y: 0, scale: 1, rotation: 0, opacity: 1 };
// How far words go when they rise or slide, in the units of the video.
const RISE = 130;
const SLIDE = 200;
// Large enough for the camera to go through any number.
const THROUGH = 40;

function easing(name, entering) {
  return {
    smooth: entering ? "out" : "in",
    gentle: entering ? "out" : "in",
    in_out: "in_out",
    linear: "linear",
    overshoot: entering ? "overshoot" : "anticipate",
    bounce: entering ? "bounce" : "in",
  }[name];
}

/** The two points of a movement that starts, or ends, away from rest. */
function points(rest, far, entering, curve) {
  return entering
    ? [
        { at: 0, ...rest, ...far, easing: "linear" },
        { at: 1, ...rest, easing: curve },
      ]
    : [
        { at: 0, ...rest, easing: "linear" },
        { at: 1, ...rest, ...far, easing: curve },
      ];
}

/** The keys and mask of a caption or title movement, whatever its type. */
export function wordKeys(motion, entering) {
  if (motion.type === "custom") return { keys: motion.keys, mask: motion.mask };
  const toward = entering ? 1 : -1;
  const far = {
    rise: { y: RISE * toward },
    drop: { y: -RISE * toward },
    left: { x: SLIDE * toward, opacity: 0 },
    right: { x: -SLIDE * toward, opacity: 0 },
    fade: { opacity: 0 },
    typewriter: { opacity: 0 },
    wipe: { opacity: 0 },
    pop: { scale: 0.4, opacity: 0 },
    none: {},
  }[motion.type];
  return {
    keys: points({ ...REST, blur: 0 }, far, entering, easing(motion.easing, entering)),
    mask: motion.type === "rise" || motion.type === "drop",
  };
}

/** The keys of the arrival or the exit of the card. */
export function cardKeys(card, entering) {
  if (entering) {
    if (card.arrival === "custom") return card.enter_keys;
    return points(REST, { scale: 1.14 }, true, easing(card.easing, true));
  }
  if (card.exit === "custom") return card.leave_keys;
  const far = {
    zoom: { scale: THROUGH },
    up: { y: -1080 },
    left: { x: -1920 },
    wipe: { opacity: 0 },
    fade: { opacity: 0 },
  }[card.exit];
  return points(REST, far, false, easing(card.easing, false));
}

/** Where a movement is at a part of its way, well enough to put a new point there. */
export function between(keys, at) {
  const next = keys.findIndex((key) => key.at >= at);
  const [a, b] = [keys[next - 1], keys[next]];
  const part = (at - a.at) / (b.at - a.at);
  const pose = { ...b, at };
  for (const name of Object.keys(b)) {
    if (name !== "at" && name !== "easing") pose[name] = Math.round((a[name] + (b[name] - a[name]) * part) * 100) / 100;
  }
  return pose;
}
