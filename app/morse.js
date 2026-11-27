// Morse code: encode, decode, and decode timed taps. No dependencies, works offline.
// International Morse (ITU-R M.1677-1). Letters separated by a space, words by " / ".
(function (root) {
  const TABLE = {
    A: ".-", B: "-...", C: "-.-.", D: "-..", E: ".", F: "..-.", G: "--.", H: "....", I: "..", J: ".---", K: "-.-",
    L: ".-..", M: "--", N: "-.", O: "---", P: ".--.", Q: "--.-", R: ".-.", S: "...", T: "-", U: "..-", V: "...-",
    W: ".--", X: "-..-", Y: "-.--", Z: "--..",
    0: "-----", 1: ".----", 2: "..---", 3: "...--", 4: "....-", 5: ".....", 6: "-....", 7: "--...", 8: "---..", 9: "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "'": ".----.", "!": "-.-.--", "/": "-..-.", "(": "-.--.", ")": "-.--.-",
    "&": ".-...", ":": "---...", ";": "-.-.-.", "=": "-...-", "+": ".-.-.", "-": "-....-", "\"": ".-..-.", "@": ".--.-.",
  };
  const REVERSE = Object.fromEntries(Object.entries(TABLE).map(([k, v]) => [v, k]));
  const PROSIGNS = { "...---...": "SOS" };          // sent as one character, no letter gaps

  function encode(text) {
    return String(text).toUpperCase().trim().split(/\s+/).filter(Boolean)
      .map((word) => [...word].map((ch) => TABLE[ch] || "").filter(Boolean).join(" "))
      .filter(Boolean).join(" / ");
  }

  // Accepts ". -" or "· –" style marks; "/" or 3+ spaces between words. Unknown groups become "?".
  function decode(morse) {
    const clean = String(morse).replace(/[·•∙]/g, ".").replace(/[–—_]/g, "-").replace(/[^.\-\/\s]/g, " ").trim();
    if (!clean) return "";
    return clean.split(/\s*\/\s*|\s{3,}/).map((word) =>
      word.trim().split(/\s+/).filter(Boolean).map((g) => PROSIGNS[g] || REVERSE[g] || "?").join("")).join(" ");
  }

  // Timed key presses → Morse. events: [{down: ms, up: ms}, …] in order.
  // The dot length is estimated from the presses themselves, so any steady hand speed works.
  function fromTaps(events) {
    if (!events.length) return "";
    const lens = events.map((e) => e.up - e.down).sort((a, b) => a - b);
    const shortest = lens[0], longest = lens[lens.length - 1];
    // One length only: call it dots unless it is clearly held long (> 350 ms).
    const unit = longest > shortest * 2 ? (shortest + lens[Math.floor((lens.length - 1) / 3)]) / 2 : (shortest > 350 ? shortest / 3 : shortest);
    let out = "";
    events.forEach((e, i) => {
      if (i > 0) {
        const gap = e.down - events[i - 1].up;
        if (gap >= unit * 5) out += " / "; else if (gap >= unit * 2) out += " ";
      }
      out += (e.up - e.down) >= unit * 2 ? "-" : ".";
    });
    return out;
  }

  // Morse → on/off schedule in units (dot 1, dash 3, gap 1, letter gap 3, word gap 7), for sound or a flashing screen.
  function schedule(morse) {
    const seq = [];
    const push = (on, units) => { if (seq.length && seq[seq.length - 1].on === on) seq[seq.length - 1].units += units; else seq.push({ on, units }); };
    for (const ch of String(morse).trim()) {
      if (ch === ".") { push(true, 1); push(false, 1); }
      else if (ch === "-") { push(true, 3); push(false, 1); }
      else if (ch === " ") push(false, 2);
      else if (ch === "/") push(false, 2);
    }
    while (seq.length && !seq[seq.length - 1].on) seq.pop();
    return seq;
  }

  const api = { TABLE, encode, decode, fromTaps, schedule };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.Morse = api;
})(typeof window !== "undefined" ? window : globalThis);
