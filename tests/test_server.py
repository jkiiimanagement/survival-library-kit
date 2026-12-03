"""Server smoke test over a real socket with the small built index and no model."""
import json
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box"))
sys.path.insert(0, str(ROOT / "tests"))
import server  # noqa: E402
from test_answer import built, with_people  # noqa: E402,F401  (fixtures)


def call(port, path, q):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps({"q": q}).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=20))


def test_ask_returns_verbatim_passage_and_refusals(built):  # noqa: F811
    box = server.Box(ROOT / "meta", Path(built[0]), None, None, "", "http://127.0.0.1:9")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(box, (ROOT / "app" / "ask.html").read_bytes()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        a = call(port, "/api/ask", "how long do I boil water to make it safe")
        assert a["status"] == "answered" and "rolling boil" in a["passages"][0]["text"] and a["steps"] == [] and a["search"] == "keyword"
        assert call(port, "/api/steps", "how long do I boil water to make it safe")["steps"] == []       # no model: passage only
        assert call(port, "/api/ask", "how do I turn plastic into fuel")["status"] == "refused"
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10).read().decode()
        import re
        assert "Survival Box" in page
        refs = re.findall(r"""<(?:script|link|img|iframe)[^>]*(?:src|href)\s*=\s*["']([^"']*)""", page)
        assert all(r.startswith("/") and not r.startswith("//") for r in refs), refs   # no external assets: the box is offline
        assert "location.hostname" in page and not re.search(r"https?://(?!\"\+location)[a-z0-9]", page)   # the only link out is to the box's own reader
    finally:
        srv.shutdown()


def test_steps_call_reuses_the_search_and_a_misspelt_question_is_cleaned(built):  # noqa: F811
    box = server.Box(ROOT / "meta", Path(built[0]), None, None, "", "http://127.0.0.1:9")
    plain, full = box.answerers()
    calls = []
    real = plain.answer
    plain.answer = lambda q, *a, **k: (calls.append(q), real(q, *a, **k))[1]

    class Canned:
        def summarize(self, question, passages):
            return [("Bring the water to a rolling boil.", [passages[0].cite]), ("Sing to it.", [])]
    full.summarizer = Canned()
    first = box.ask("how long do I boil water to make it safe", steps=False)
    second = box.ask("how long do I boil water to make it safe", steps=True)
    assert calls == ["how long do I boil water to make it safe"]                 # searched once, summarized on the second call
    assert first["steps"] == [] and [s["unsourced"] for s in second["steps"]] == [False, True]
    assert second["passages"] == first["passages"]
    typo = box.ask("how long do i boil watr to make it safe", steps=False)
    assert typo["asked"] == "how long do i boil watr to make it safe" and typo["question"].count("water") == 1 and typo["status"] == "answered"
    assert box.ask("how do I trun plastic into fuel", steps=False)["status"] == "refused"      # the refusal check sees the cleaned question


def test_videos_are_found_by_title_and_served_in_ranges(tmp_path):
    (tmp_path / "Channel A").mkdir()
    (tmp_path / "Channel A" / "How to Build a Log Cabin by Hand [abc123XYZ_-].mp4").write_bytes(b"0123456789")
    (tmp_path / "Channel A" / "Sharpening an axe.mp4").write_bytes(b"x")
    (tmp_path / "Channel A" / "._junk.mp4").write_bytes(b"x")
    v = server.Videos(tmp_path)
    found = v.find("how can I build a log cabin")
    assert [f["title"] for f in found] == ["How to Build a Log Cabin by Hand"] and found[0]["channel"] == "Channel A"
    assert v.find("how do I treat a burn") == [] and server.Videos(None).find("log cabin") == []
    assert v.path(found[0]["id"]).read_bytes() == b"0123456789" and v.path("nope") is None


def test_video_range_and_missing_page_over_http(built, tmp_path):  # noqa: F811
    (tmp_path / "Build a log cabin.mp4").write_bytes(b"0123456789")
    box = server.Box(ROOT / "meta", Path(built[0]), None, None, "", "http://127.0.0.1:9", videos=tmp_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(box, b"page"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        vids = json.load(urllib.request.urlopen(base + "/api/videos?q=build%20a%20log%20cabin", timeout=10))["videos"]
        r = urllib.request.urlopen(urllib.request.Request(f"{base}/video/{vids[0]['id']}", headers={"Range": "bytes=2-5"}), timeout=10)
        assert r.status == 206 and r.read() == b"2345" and r.headers["Content-Range"] == "bytes 2-5/10"
        assert urllib.request.urlopen(f"{base}/video/{vids[0]['id']}", timeout=10).read() == b"0123456789"
        for bad in ("/api/page?cite=nope", "/video/nope"):
            try:
                urllib.request.urlopen(base + bad, timeout=10)
                raise AssertionError(bad)
            except urllib.error.HTTPError as e:
                assert e.code == 404
    finally:
        srv.shutdown()


def _fake_ollama(pieces):
    """An Ollama stand-in that streams the given text pieces as /api/generate does."""
    class O(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.end_headers()
            for piece in pieces:
                self.wfile.write(json.dumps({"response": piece}).encode() + b"\n")
                self.wfile.flush()
            self.wfile.write(b'{"response": "", "done": true}\n')
    srv = ThreadingHTTPServer(("127.0.0.1", 0), O)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_steps_stream_hands_over_each_step_as_its_line_ends_and_withdraws_on_a_late_decline(built):  # noqa: F811
    import summarize as sm
    model = _fake_ollama(["1. Bring the wat", "er to a rolling boil [1]\n2. Sing ", "to it loudly every hour.\n", "3. Let it cool before drinking [1]"])
    declines = _fake_ollama(["1. Bring the water to a rolling boil [1]\n", "NOT IN THE PASSAGES"])
    try:
        box = server.Box(ROOT / "meta", Path(built[0]), None, None, "", "http://127.0.0.1:9")
        _, full = box.answerers()
        full.summarizer = sm.OllamaSummarizer("m", f"http://127.0.0.1:{model.server_address[1]}")
        q = "how long do I boil water to make it safe"
        events = list(box.steps_stream(q))
        steps = [e["step"] for e in events if "step" in e]
        assert [s["text"] for s in steps] == ["Bring the water to a rolling boil.", "Sing to it loudly every hour.", "Let it cool before drinking."]
        assert [s["unsourced"] for s in steps] == [False, True, False] and events[-1]["done"] is True
        full.summarizer = sm.OllamaSummarizer("m", f"http://127.0.0.1:{declines.server_address[1]}")
        events = list(box.steps_stream(q))
        assert [sorted(e)[0] for e in events] == ["step", "retract", "done"]
        # Over HTTP: one JSON object per line.
        full.summarizer = sm.OllamaSummarizer("m", f"http://127.0.0.1:{model.server_address[1]}")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(box, b"page"))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/steps_stream", json.dumps({"q": q}).encode(), {"Content-Type": "application/json"})
            box.answerers()[1].summarizer = full.summarizer
            lines = [json.loads(x) for x in urllib.request.urlopen(req, timeout=20).read().decode().splitlines()]
            assert lines[-1]["done"] is True and all(set(x) & {"step", "retract", "done"} for x in lines)
        finally:
            srv.shutdown()
    finally:
        model.shutdown()
        declines.shutdown()


def test_maintenance_is_absent_until_set_up_and_only_takes_the_two_modes(built, tmp_path):  # noqa: F811
    box = server.Box(ROOT / "meta", Path(built[0]), None, None, "", "http://127.0.0.1:9")
    assert box.maintenance.status() == {"available": False} and box.maintenance.switch("home") is False     # no helper on a build machine

    # A stand-in helper and nmcli: the helper records what it was asked, nmcli reports the hotspot as active.
    asked = tmp_path / "asked"
    helper = tmp_path / "sbox-wifi"
    helper.write_text(f"#!/bin/sh\necho \"$1\" >> {asked}\n")
    helper.chmod(0o755)
    nmcli = tmp_path / "nmcli"
    nmcli.write_text("#!/bin/sh\necho BoxNet\necho docker0\n")
    nmcli.chmod(0o755)
    sudo = tmp_path / "sudo"                      # `sudo -n helper mode` without root
    sudo.write_text("#!/bin/sh\nshift\nexec \"$@\"\n")
    sudo.chmod(0o755)
    conf = tmp_path / "wifi.conf"
    conf.write_text('HOME_CONNECTION="HomeNet"\nHOTSPOT_CONNECTION="BoxNet"\n')
    import os
    old = os.environ["PATH"]
    os.environ["PATH"] = f"{tmp_path}:{old}"
    try:
        box.maintenance = server.Maintenance(helper, conf, str(nmcli))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(box, b""))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        try:
            got = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/maintenance", timeout=10))
            assert got == {"available": True, "mode": "hotspot", "home": "HomeNet", "hotspot": "BoxNet"}

            def switch(mode):
                req = urllib.request.Request(f"http://127.0.0.1:{port}/api/maintenance", json.dumps({"mode": mode}).encode())
                try:
                    return urllib.request.urlopen(req, timeout=10).status
                except urllib.error.HTTPError as e:
                    return e.code
            assert switch("home") == 200
            assert switch("reboot; rm -rf /") == 400 and switch("") == 400          # nothing but the two words reaches the helper
            import time
            for _ in range(50):
                if asked.exists():
                    break
                time.sleep(0.1)
            assert asked.read_text().split() == ["home"]
        finally:
            srv.shutdown()
    finally:
        os.environ["PATH"] = old


def test_followup_carries_what_was_said_before(built):  # noqa: F811
    box = server.Box(ROOT / "meta", Path(built[0]), None, None, "", "http://127.0.0.1:9")
    assert box.followup([], "how do I purify water") == {"q": "how do I purify water", "by": "as typed"}
    # No model: the last thing the person said is put in front; the step they were on is context, not their words.
    got = box.followup(["my car battery is dead", "They are on this step: Connect the red clamp."], "I don't have jumper cables")
    assert got == {"q": "my car battery is dead I don't have jumper cables", "by": "joined"}
    # With a model, its one-line restatement is the question, and a useless reply falls back to joining.
    box.follower = lambda earlier, now: "how do I start a car with a dead battery without jumper cables"
    assert box.followup(["my car battery is dead"], "no cables")["by"] == "model"
    box.follower = lambda earlier, now: ""
    assert box.followup(["my car battery is dead"], "no cables") == {"q": "my car battery is dead no cables", "by": "joined"}

    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(box, b""))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/followup",
                                     json.dumps({"prev": ["how long do I boil water"], "q": "what if I am at altitude"}).encode())
        assert json.load(urllib.request.urlopen(req, timeout=10)) == {"q": "how long do I boil water what if I am at altitude", "by": "joined"}
    finally:
        srv.shutdown()


def test_small_talk_is_answered_without_a_search_and_real_questions_are_not_caught():
    assert server.small_talk("Thanks!") == "thanks" and server.small_talk("ok thanks") == "thanks"
    assert server.small_talk("hi there") == "greeting" and server.small_talk("ok") == "ack"
    assert server.small_talk("HELP!!") == "help" and server.small_talk("hey can you help") == "help"
    for q in ("how do I start a fire", "thanks, what about at night?", "please help my son is choking", "wifi", "yes"):
        assert server.small_talk(q) is None, q


def test_chat_carries_the_conversation_and_streams_the_words_as_they_come(built):  # noqa: F811
    import summarize as sm
    model = _fake_ollama(["1. Bring the wat", "er to a rolling boil [1]\n2. Let it cool before drinking [1]"])
    try:
        box = server.Box(ROOT / "meta", Path(built[0]), None, None, "", "http://127.0.0.1:9")
        box.summarizer = sm.OllamaSummarizer("m", f"http://127.0.0.1:{model.server_address[1]}")
        q = "how long do I boil water to make it safe"
        events = list(box.chat([q]))
        kinds = [next(iter(e)) for e in events]
        assert events[0] == {"status": "searching"} and "understood" not in kinds
        assert kinds.index("answer") < kinds.index("status", 1) < kinds.index("partial") < kinds.index("step")
        assert {"partial": "Bring the wat"} in events
        assert [e["step"]["text"] for e in events if "step" in e] == ["Bring the water to a rolling boil.", "Let it cool before drinking."]
        assert kinds.count("done") == 1 and events[-1]["done"] is True
        # Earlier messages decide what is looked up; small talk is neither looked up nor carried.
        seen = []
        box.follower = lambda earlier, now: seen.append(list(earlier)) or "how long do I boil water at high altitude"
        events = list(box.chat([q, "thanks", "what if I'm up high"]))
        assert seen == [[q]] and events[0] == {"status": "understanding"}
        assert {"understood": "how long do I boil water at high altitude", "by": "model"} in events
        events = list(box.chat([q, "thank you!"]))
        assert events[0]["kind"] == "thanks" and events[-1]["done"] is True and not any("answer" in e for e in events)
        # The step they are stuck on is context for the restatement.
        list(box.chat([q, "the pot is too small"], step="Bring the water to a rolling boil."))
        assert seen[-1] == [q, "They are on this step: Bring the water to a rolling boil."]

        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(box, b"page", {"/icon-192.png": (b"PNG", "image/png")}))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/chat", json.dumps({"messages": ["hi"]}).encode(), {"Content-Type": "application/json"})
            r = urllib.request.urlopen(req, timeout=20)
            lines = [json.loads(x) for x in r.read().decode().splitlines()]
            assert r.headers["Content-Type"] == "application/x-ndjson" and lines[0]["kind"] == "greeting" and lines[-1]["done"] is True
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/chat", json.dumps({"messages": [q]}).encode(), {"Content-Type": "application/json"})
            lines = [json.loads(x) for x in urllib.request.urlopen(req, timeout=20).read().decode().splitlines()]
            assert any("answer" in x for x in lines) and lines[-1]["done"] is True
            for body in (b'{"messages": []}', b'{"messages": ["  "]}', b"not json"):
                try:
                    urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/chat", body), timeout=10)
                    raise AssertionError("expected 400")
                except urllib.error.HTTPError as e:
                    assert e.code == 400
            r = urllib.request.urlopen(f"http://127.0.0.1:{port}/icon-192.png", timeout=10)
            assert r.read() == b"PNG" and r.headers["Content-Type"] == "image/png" and "max-age" in r.headers["Cache-Control"]
        finally:
            srv.shutdown()
    finally:
        model.shutdown()


def test_the_home_screen_files_are_served_and_nothing_else_from_the_app_folder():
    files = server.static_files(ROOT / "app")
    assert {"/manifest.webmanifest", "/icon-180.png", "/icon-192.png", "/icon-512.png"} <= set(files)
    assert files["/manifest.webmanifest"][1] == "application/manifest+json"
    assert json.loads(files["/manifest.webmanifest"][0])["display"] == "standalone"
    assert not any(k.endswith((".html", ".js")) for k in files)
    import re
    page = (ROOT / "app" / "ask.html").read_text()
    refs = re.findall(r"""<(?:script|link|img|iframe)[^>]*(?:src|href)\s*=\s*["']([^"']*)""", page)
    assert refs and all(r in files for r in refs), refs        # every file the page asks for is one the box serves



def test_chat_sends_the_answer_first_and_people_s_experience_after_it(with_people):  # noqa: F811
    from test_answer import ByLayer
    box = server.Box(ROOT / "meta", Path(with_people[0]), None, None, "", "http://127.0.0.1:9")
    box.reranker = ByLayer(people=1.0)
    q = "how long do I boil water to make it safe"
    events = list(box.chat([q]))
    kinds = [next(iter(e)) for e in events]
    answer = next(e["answer"] for e in events if "answer" in e)
    more = next(e["more"] for e in events if "more" in e)
    assert kinds.index("answer") < kinds.index("more") < kinds.index("done") and kinds.count("more") == 1
    assert answer["more"] and not any(p["community"] for p in answer["passages"])
    assert more["passages"] and all(p["community"] for p in more["passages"] if p["layer"] == "experience")
    # The kept answer now holds everything, so asking again (or /api/ask without "later") gets it whole.
    whole = box.ask(q, steps=False)
    assert not whole["more"] and [p["cite"] for p in whole["passages"]] == [p["cite"] for p in answer["passages"] + more["passages"]]
    assert box.more(q)["passages"] == []                       # already added: nothing twice
    box.recent.clear()
    first = box.ask(q, steps=False, later=True)
    assert first["more"] and box.more(q)["passages"] and not box.ask(q, steps=False)["more"]


def test_turning_the_box_off_needs_setup_to_have_allowed_it(tmp_path):
    helper = tmp_path / "sbox-wifi"
    asked = tmp_path / "asked"
    helper.write_text(f"#!/bin/sh\necho \"$1\" >> {asked}\n")
    helper.chmod(0o755)
    sudo = tmp_path / "sudo"
    sudo.write_text("#!/bin/sh\nshift\nexec \"$@\"\n")
    sudo.chmod(0o755)
    wifi_only = tmp_path / "a.conf"
    wifi_only.write_text('HOME_CONNECTION="HomeNet"\nHOTSPOT_CONNECTION="BoxNet"\n')
    m = server.Maintenance(helper, wifi_only, "nmcli")
    assert m.can_off is False and m.switch("off") is False and "off" not in m.status()      # a box set up before the button existed

    off_only = tmp_path / "b.conf"
    off_only.write_text('POWER_OFF="yes"\n')
    m = server.Maintenance(helper, off_only, "nmcli")
    assert m.status() == {"available": False, "off": True} and m.switch("home") is False     # no home Wi-Fi: only the off button
    import os
    import time
    old = os.environ["PATH"]
    os.environ["PATH"] = f"{tmp_path}:{old}"
    try:
        assert m.switch("off") is True
        for _ in range(50):
            if asked.exists():
                break
            time.sleep(0.1)
        assert asked.read_text().split() == ["off"]
    finally:
        os.environ["PATH"] = old
    assert server.Maintenance(tmp_path / "missing", off_only, "nmcli").can_off is False       # no helper, no button


# ---- answer styles: "talk it through" and "deep" (docs/AI-DESIGN-LOG.md, designs E2 and F2) ----
import summarize as sm  # noqa: E402


def _passage(cite, text, community=False):
    return server.an.Passage(cite, f"Manual › {cite}", text, "manual", "official", f"Manual: {cite}", "", 1, community)


def test_a_written_reply_is_checked_against_the_passages_it_was_given():
    ps = [_passage("m#1", "Boil water for 1 minute at a rolling boil."), _passage("m#2", "Store water in clean containers.")]
    ok = sm.check_reply("Boil it for 1 minute [1]. Keep it covered [2, 9].", ps)
    assert ok["refs"] == {"1": "m#1", "2": "m#2"} and ok["sourced"] and ok["loose"] == [] and not ok["asks"]       # [9] names no passage
    bad = sm.check_reply("Boil it for 12 minutes.", ps)
    assert bad["sourced"] is False and bad["loose"] == ["12"]                    # a figure in no passage is called out
    assert sm.check_reply("Is the water cloudy, smelly, or salty?", ps)["asks"] is True
    assert sm.check_reply("1. Boil it [1].\n2. Cool it [1].", ps)["loose"] == []  # list numbering is not a figure


def test_a_trailing_question_is_dropped_only_after_a_real_answer():
    full = ("Boil the water for one full minute at a rolling boil and let it cool before you drink it, keeping the pot "
            "covered so nothing falls in while it cools [1].\n\nWhat is the source of your water?")
    assert sm.trim_tail_question(full).endswith("[1].")
    assert sm.trim_tail_question("Is it cloudy, smelly, or salty?") == "Is it cloudy, smelly, or salty?"       # a question back stays
    assert sm.trim_tail_question("Short answer [1].\n\nAnything else?") == "Short answer [1].\n\nAnything else?"  # too little before it


class _Talker:
    def __init__(self, act="", reply=""):
        self.model, self.act, self.reply, self.seen = "m", act, reply, []

    def once(self, system, user, num_predict=40):
        self.seen.append(("once", user))
        return self.act

    def stream(self, system, user, num_predict=500):
        self.seen.append(("stream", user))
        yield self.reply


def _box_for_reply(talker, extra=None):
    box = server.Box.__new__(server.Box)
    box.talker = talker

    class Plain:
        def answer(self, q, later=False):
            return extra
    box.answerers = lambda: (Plain(), None)
    return box


def _answer(passages, status="answered", weak=False):
    a = server.an.Answer.__new__(server.an.Answer)
    a.passages, a.status, a.weak = passages, status, weak
    return a


def test_talk_style_answers_from_the_boxs_own_passages_and_leaves_community_posts_out():
    t = _Talker(reply="Boil it for 1 minute [1].")
    a = _answer([_passage("m#1", "Boil water for 1 minute."), _passage("f#1", "I never boil mine.", community=True)])
    events = list(_box_for_reply(t).written_reply("is it safe", ["the creek water"], a, "talk"))
    assert events[0] == {"status": "writing"} and events[-1]["reply"]["refs"] == {"1": "m#1"} and events[-1]["reply"]["style"] == "talk"
    sent = t.seen[0][1]
    assert t.seen[0][0] == "stream" and "I never boil mine" not in sent and "Earlier the person said: the creek water" in sent


def test_deep_style_adds_what_the_models_search_found_behind_the_boxs_own_results():
    t = _Talker(act="SEARCH: water purification boiling time", reply="Boil it [1]. Or use bleach [2].")
    a = _answer([_passage("m#1", "Boil water for 1 minute.")])
    extra = _answer([_passage("m#1", "Boil water for 1 minute."), _passage("m#7", "Add bleach.")])
    events = list(_box_for_reply(t, extra).written_reply("how do I clean water", [], a, "deep"))
    assert events[0] == {"status": "thinking"}
    assert [p["cite"] for p in events[1]["more"]["passages"]] == ["m#7"]            # only what is new, and after the box's own
    assert [p.cite for p in a.passages] == ["m#1", "m#7"] and events[-1]["reply"]["refs"] == {"1": "m#1", "2": "m#7"}


def test_deep_style_can_ask_a_question_back_without_searching_or_writing_an_answer():
    t = _Talker(act="ASK: Is the water cloudy, smelly, or salty?")
    events = list(_box_for_reply(t).written_reply("something is wrong with the water", [], _answer([], "no-answer"), "deep"))
    assert events[-1]["reply"]["asks"] is True and events[-1]["reply"]["text"].startswith("Is the water") and all(k != "stream" for k, _ in t.seen)


def test_the_model_can_only_be_switched_to_one_that_fits_and_is_installed(tmp_path):
    box = server.Box.__new__(server.Box)
    box.model, box.model_file = "gemma4:e2b", tmp_path / "model.txt"
    box.summarizer = box.rewriter = box.follower = box.plainer = box.judge = None
    box.talker = _Talker()
    box.warm_model = lambda: None
    box.model_choices = lambda: {"model": box.model, "choices": [{"name": "gemma4:e2b", "label": "Fast"}, {"name": "qwen3.5:4b", "label": "Thorough"}]}
    assert box.set_model("granite4.1:8b") is False and box.set_model("anything") is False and box.model == "gemma4:e2b"
    assert box.set_model("qwen3.5:4b") is True and box.model == "qwen3.5:4b" and box.talker.model == "qwen3.5:4b"
    assert (tmp_path / "model.txt").read_text().strip() == "qwen3.5:4b"


def test_passages_the_models_own_search_added_are_marked_as_extra():
    ps = [_passage("m#1", "Boil water."), _passage("m#2", "Use bleach.")]
    assert "(extra" not in sm.talk_context(ps)
    marked = sm.talk_context(ps, own=1)
    assert marked.index("[2] (extra, from a second search)") > marked.index("[1] Manual") and "[1] (extra" not in marked
    assert sm.talk_context([]) == "(the library found no passages)"


_TABLE = ("Recommended process time for Tomato Ketchup in a boiling-water canner\nStyle of Pack\nJar Size\n0– 1,000 ft\n1,001– 6,000 ft\n"
          "Above 6,000 ft\nHot\nPints\n15 min\n20 min\n25 min\nQuarts\n20 min\n5%")


def test_nothing_is_written_from_a_table_whose_columns_were_lost():
    """A figure in a lost table may not sit beside its row. The box shows the page; the model writes nothing from it."""
    assert server.lost_table(_passage("m#1", _TABLE)) and not server.lost_table(_passage("m#2", "Boil water for 1 minute."))
    t = _Talker(reply="Process pints for 25 minutes [1].")
    events = list(_box_for_reply(t).written_reply("how long do I process ketchup", [], _answer([_passage("m#1", _TABLE)]), "talk"))
    assert t.seen == [] and len(events) == 1                                              # the model was never asked
    assert "table" in events[0]["reply"]["text"] and events[0]["reply"]["refs"] == {} and not events[0]["reply"]["sourced"]
    t = _Talker(reply="Boil the jars for 10 minutes [1].")                                 # prose beside the table is still used, the table is not
    a = _answer([_passage("m#1", _TABLE), _passage("m#2", "Boil the jars for 10 minutes before filling.")])
    events = list(_box_for_reply(t).written_reply("how long do I process ketchup", [], a, "talk"))
    assert "Tomato Ketchup" not in t.seen[0][1] and events[-1]["reply"]["refs"] == {"1": "m#2"}


def test_no_steps_are_written_when_the_leading_passage_is_a_lost_table():
    import threading
    box = server.Box.__new__(server.Box)
    box.recent, box.recent_lock = {}, threading.Lock()
    a = _answer([_passage("m#1", _TABLE)]); a.question = "how long do I process ketchup"

    class Full:
        def steps_stream(self, q, passages, partial=False):
            raise AssertionError("the model was asked to write steps from a table")
    box.answerers = lambda: (None, Full())
    box.recent[a.question] = a
    events = list(box.steps_stream(a.question))
    assert len(events) == 1 and events[0]["done"]
