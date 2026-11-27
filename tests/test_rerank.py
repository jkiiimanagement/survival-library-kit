"""The second re-ranker's service and the app's client for it, with a stand-in model (no graphics chip here)."""
import json
import sys
import threading
from http.server import HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
sys.path.insert(0, str(ROOT / "box"))
import rerank as rr  # noqa: E402
import rerank_service as svc  # noqa: E402


class Words:
    """Stand-in model: a page scores by how many of the question's words it holds."""
    calls = 0

    def score(self, question, passages):
        Words.calls += 1
        return [float(sum(w in p for w in question.split())) for p in passages]


@pytest.fixture
def service():
    server = HTTPServer(("127.0.0.1", 0), svc.make_handler(Words(), {"model": "stand-in", "scale": 2.0, "shift": -1.0}, floor_mb=0))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_the_client_asks_lazily_and_takes_the_calibration_from_the_service(service):
    _, url = service
    r = rr.RemoteReranker(url)                               # no request yet: the service may start after the app
    assert not r.ready and r.status() == "waiting" and r.calibration == (1.0, 0.0)
    assert r.score("boil water", ["boil the water", "split wood"]) == [2.0, 0.0]
    assert r.ready and r.calibration == (2.0, -1.0) and r.status() == "on (stand-in)"


def test_a_stopped_service_costs_one_failure_then_rests(service):
    server, url = service
    r = rr.RemoteReranker(url, timeout=1.0, rest=60.0)
    r.score("boil", ["boil"])
    server.shutdown()
    server.server_close()
    with pytest.raises(Exception):
        r.score("boil", ["boil"])
    assert not r.ready
    with pytest.raises(RuntimeError, match="resting"):      # not asked again during the rest
        r.score("boil", ["boil"])


def test_the_service_answers_503_when_memory_is_short(monkeypatch):
    monkeypatch.setattr(svc, "free_mb", lambda: 0)
    server = HTTPServer(("127.0.0.1", 0), svc.make_handler(Words(), {"model": "m"}, floor_mb=250))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    import urllib.error
    import urllib.request
    req = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/score", json.dumps({"q": "a", "passages": ["a"]}).encode(),
                                 {"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=2)
    assert e.value.code == 503
    server.shutdown()
    server.server_close()


def test_the_service_refuses_a_model_that_reads_the_check_cases_differently(tmp_path):
    cases = [{"q": "boil water", "passages": ["boil the water", "split wood", "water"], "scores": [2.0, 0.0, 1.0]}]
    (tmp_path / "check.json").write_text(json.dumps(cases))
    assert svc.check(Words(), tmp_path, 0.25).startswith("check passed")
    Words.calibration = (4.0, 0.0)                         # compared on the app's scale: a small raw slip counts four times
    assert svc.check(Words(), tmp_path, 0.25).startswith("check passed")

    class Off:
        def __init__(self, scores):
            self.scores = scores

        def score(self, q, ps):
            return self.scores
    with pytest.raises(SystemExit, match="differ"):
        svc.check(Off([2.0, 0.0, 1.6]), tmp_path, 0.25)
    scaled = Off([2.0, 0.0, 1.1])
    scaled.calibration = (4.0, -3.0)
    with pytest.raises(SystemExit, match="differ"):           # 0.1 raw, 0.4 on the app's scale
        svc.check(scaled, tmp_path, 0.25)
    with pytest.raises(SystemExit, match="score nan"):
        svc.check(Off([float("nan"), 0.0, 1.0]), tmp_path, 0.25)
    (tmp_path / "check.json").write_text(json.dumps([{"q": "q", "passages": ["a", "b", "c"], "scores": [3.0, 0.0, 1.0]}]))
    with pytest.raises(SystemExit, match="different page leads"):        # the full model's clear leader is not first
        svc.check(Off([3.0, 0.0, 3.2]), tmp_path, 5.0)
    # A near tie in the full model may come out either way.
    Words.calibration = (1.0, 0.0)
    (tmp_path / "check.json").write_text(json.dumps([{"q": "q", "passages": ["a", "b"], "scores": [1.0, 0.9]}]))
    assert svc.check(Off([0.95, 1.0]), tmp_path, 0.25).startswith("check passed")
    assert svc.check(Words(), tmp_path / "missing", 0.25) == "no check file"
