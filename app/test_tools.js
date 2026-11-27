// node app/test_tools.js — checks the offline tools' logic. No test framework needed.
const assert = require("assert");
const M = require("./morse.js");
const P = require("./phrases.js");

// encode / decode
assert.strictEqual(M.encode("SOS"), "... --- ...");
assert.strictEqual(M.encode("  need   water "), "-. . . -.. / .-- .- - . .-.");
assert.strictEqual(M.decode("-. . . -.. / .-- .- - . .-."), "NEED WATER");
assert.strictEqual(M.decode("...---..."), "SOS");                       // the prosign, sent without gaps
assert.strictEqual(M.decode("···   –––"), "S O");                        // typographic marks; triple space = word gap
assert.strictEqual(M.decode("· · ·   – – –"), "EEE TTT");                // spaced marks are separate letters
assert.strictEqual(M.decode(".-.-.-.-.-"), "?");                        // unknown group is flagged, never guessed
assert.strictEqual(M.decode(""), "");
for (const text of ["THE QUICK BROWN FOX 1234567890", "CAMP 2 AT 33.4N, 111.8W?", "A/B (C) D=E+F"]) {
  assert.strictEqual(M.decode(M.encode(text)), text, text);
}
assert.strictEqual(new Set(Object.values(M.TABLE)).size, Object.keys(M.TABLE).length, "every code is unique");

// taps: "SOS HELP"-style timing at an arbitrary hand speed (dot 90 ms)
function taps(morse, dot) {
  const ev = []; let t = 0;
  for (const ch of morse) {
    if (ch === ".") { ev.push({ down: t, up: t + dot }); t += dot * 2; }
    else if (ch === "-") { ev.push({ down: t, up: t + dot * 3 }); t += dot * 4; }
    else if (ch === " ") t += dot * 2;
    else if (ch === "/") t += dot * 4;
  }
  return ev;
}
for (const dot of [60, 90, 180, 300]) {
  for (const msg of ["... --- ...", ".... . .-.. .--. / -- .", "-. --- / .-- .- - . .-."]) {
    assert.strictEqual(M.fromTaps(taps(msg, dot)), msg, `${msg} @ ${dot}ms`);
  }
}
assert.strictEqual(M.fromTaps([]), "");
assert.strictEqual(M.fromTaps(taps(". . .", 100)), ". . .");            // all short presses stay dots
assert.strictEqual(M.fromTaps(taps("- - -", 150)), "- - -");            // all long (450 ms) presses are dashes

// schedule: ITU timing in units
assert.deepStrictEqual(M.schedule(".-"), [{ on: true, units: 1 }, { on: false, units: 1 }, { on: true, units: 3 }]);
const letterGap = M.schedule(". .");
assert.strictEqual(letterGap[1].units, 3);
const wordGap = M.schedule(". / .");
assert.strictEqual(wordGap[1].units, 7);

// phrase card: complete, short, and honestly labelled
const langs = Object.keys(P.LANGS);
assert.deepStrictEqual(langs, ["en", "es", "fr", "it", "de", "ru"]);
assert.ok(P.PHRASES.length >= 60);
assert.strictEqual(P.REVIEWED, false, "translations are unreviewed until a native speaker signs off");
const seen = new Set();
for (const p of P.PHRASES) {
  for (const l of [...langs, "ru_say", "group"]) assert.ok(p[l] && p[l].trim(), `${p.en}: missing ${l}`);
  assert.ok(/[а-яё]/i.test(p.ru), `${p.en}: Russian must be Cyrillic`);
  assert.ok(!/[а-яё]/i.test(p.ru_say), `${p.en}: pronunciation must be Latin letters`);
  assert.ok(p.en.split(/\s+/).length <= 8, `${p.en}: keep phrases short`);
  assert.ok(!seen.has(p.en), `${p.en}: duplicate`); seen.add(p.en);
}
console.log(`ok — morse + ${P.PHRASES.length} phrases x ${langs.length} languages`);
