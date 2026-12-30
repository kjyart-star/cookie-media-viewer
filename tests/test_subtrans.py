"""자막 자동 번역: 흉내 낸 llama-server(가짜 HTTP 서버)로 묶기·재시도·취소·캐시·탐색 우선·종료 정리, 내려받기 이어받기·해시."""
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from oneview import subtrans

SRC = str(Path(__file__).resolve().parent.parent / "src")

# llama-server 흉내: 같은 인자를 받고 /health, /v1/chat/completions 를 답한다. FAKE_MODE 로 고장을 낸다.
FAKE = r'''
import json, os, re, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
a = sys.argv[1:]
port = int(a[a.index("--port") + 1])
mode = os.environ.get("FAKE_MODE", "")
gpu = "--device" not in a
if mode == "dead" or (mode == "nogpu_start" and gpu):
    sys.exit(1)
class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self.send(200, {"status": "ok"})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer " + os.environ["LLAMA_API_KEY"]:
            return self.send(401, {})
        if mode == "nogpu_ask" and gpu:
            return self.send(500, {"error": "out of memory"})
        rows = re.findall(r"^(\d+)\|(.*)$", body["messages"][0]["content"], re.M)
        out = "\n".join(f"{n}|번역 {t}" for n, t in rows) or "번역 한 줄"
        self.send(200, {"choices": [{"message": {"content": out}}]})
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEVIEW_CACHE_DIR", str(tmp_path / "cache"))


@pytest.fixture
def fake(tmp_path):
    f = tmp_path / "fake_server.py"
    f.write_text(FAKE, encoding="utf-8")
    made = []

    def make():
        s = subtrans.Server([sys.executable, str(f)], model=tmp_path / "m.gguf")
        made.append(s)
        return s

    yield make
    for s in made:
        s.stop()


def cues(n, text="I know what you did {}"):
    return [(i * 2.0, i * 2.0 + 1.5, text.format(i)) for i in range(n)]


class Ask:
    """묶음에는 bad 번호를 빼거나 이상하게, 한 줄 요청에는 single 로 답한다."""

    def __init__(self, bad=(), single="다시 번역", how="drop"):
        self.bad, self.single, self.how, self.prompts = set(bad), single, how, []

    def __call__(self, prompt, max_tokens):
        self.prompts.append(prompt)
        rows = re.findall(r"^(\d+)\|(.*)$", prompt, re.M)
        if not rows:
            return self.single
        out = []
        for n, t in rows:
            if int(n) in self.bad:
                if self.how == "drop":
                    continue
                t = "still English"
                out.append(f"{n}|{t}")
            else:
                out.append(f"{n}|번역{n}")
        return "\n".join(out)


def test_batch_numbers_context_and_tags():
    c = cues(40)
    c[16] = (32.0, 33.0, "- Where?\n- Over there.")
    c[17] = (34.0, 35.0, "first half\nsecond half")
    c[18] = (36.0, 37.0, "♪ ~ ♪")
    ask = Ask()
    res = subtrans.translate_batch(ask, c, list(range(15, 29)), "en", threading.Event())
    p = ask.prompts[0]
    assert "Previous lines" in p and "I know what you did 12" in p and "I know what you did 11" not in p
    assert "|- Where?\n" in p and "|- Over there.\n" in p and "|first half second half\n" in p
    assert "♪" not in p and res[18] == "♪ ~ ♪"
    assert res[16].count("\n") == 1 and len(ask.prompts) == 1 and sorted(res) == list(range(15, 29))
    assert not re.search(r"\d\.\d|-->", p)                      # 시간 정보는 보내지 않는다


@pytest.mark.parametrize("how", ["drop", "bad"])
def test_retry_only_bad_lines_then_keep_original(how):
    ask = Ask(bad={2, 4}, how=how)
    res = subtrans.translate_batch(ask, cues(5), list(range(5)), "ja", threading.Event())
    assert len(ask.prompts) == 3 and res[1] == res[3] == "다시 번역" and res[0] == "번역1"
    ask = Ask(bad={2}, single="nope", how=how)
    res = subtrans.translate_batch(ask, cues(3), [0, 1, 2], "en", threading.Event())
    assert res[1] == "I know what you did 1" and res[2] == "번역3"


def test_good_strips_tags_and_rejects_runaway():
    assert subtrans.good("<i>안녕</i>{\\an8}", "Hi") == "안녕"
    assert subtrans.good("가" * 200, "Hi") is None and subtrans.good("Hello", "Hi") is None
    assert "\n" in subtrans.wrap("가나다라마바사 " * 6)


def test_next_batch_starts_at_position_and_wraps():
    c = cues(100)
    assert subtrans.next_batch(c, {}, 0.0) == list(range(15))
    assert subtrans.next_batch(c, {}, 101.0)[0] == 50          # 탐색하면 그 위치부터
    assert subtrans.next_batch(c, dict.fromkeys(range(50, 100)), 101.0)[0] == 0
    assert subtrans.next_batch(c, dict.fromkeys([55]), 101.0) == list(range(50, 55))
    assert subtrans.next_batch(c, dict.fromkeys(range(100)), 3.0) == []
    two = [(i, i + 0.5, "- a\n- b") for i in range(20)]
    assert len(subtrans.next_batch(two, {}, 0)) == 7            # 줄 수 기준 15줄


def test_detect():
    assert subtrans.detect(["안녕하세요 반갑습니다"], "eng") == "ko"
    assert subtrans.detect(["whatever"], "jpn") == "ja" and subtrans.detect(["x"], "fre") == ""
    assert subtrans.detect(["これは何ですか"], "") == "ja" and subtrans.detect(["你在这里干什么"], "und") == "zh"
    assert subtrans.detect(["What are you doing here? I don't know."], "") == "en"
    assert subtrans.detect(["¿Qué estás haciendo aquí? No lo sé, señor."], "") == ""


def run_job(tmp_path, server, c, **kw):
    video = tmp_path / "v.mkv"
    if not video.exists():
        video.write_bytes(b"video")
    job = subtrans.Job(video, lambda: c, server=server, **kw)
    job.run()
    return job


def test_job_cache_and_restore(tmp_path, fake):
    server = fake()
    c = cues(40)
    job = run_job(tmp_path, server, c)
    assert job.state == "done" and len(job.done) == 40 and job.lang == "en" and server.running
    assert job.merged()[3][:2] == c[3][:2] and job.merged()[3][2].startswith("번역")
    server.stop()
    again = run_job(tmp_path, server, c)                        # 캐시: 서버를 다시 켜지 않는다
    assert again.state == "done" and again.done == job.done and not server.running
    key = subtrans.recall(tmp_path / "v.mkv")
    r = subtrans.Job(tmp_path / "v.mkv", server=server, restore=key)
    r.run()
    assert r.state == "done" and r.merged() == job.merged() and not server.running
    assert subtrans.cache_key(c, "en") != subtrans.cache_key(c, "ja") != subtrans.cache_key(cues(39), "ja")


def test_job_seek_priority_and_cancel_keeps_lines(tmp_path, fake):
    server = fake()
    c = cues(90)
    video = tmp_path / "v.mkv"
    video.write_bytes(b"video")
    job = subtrans.Job(video, lambda: c, server=server)
    job.position = 120.0                                        # 60번째 줄
    seen, real = [], server.ask

    def ask(prompt, n, cancel=None):
        seen.append(int(re.search(r"^1\|I know what you did (\d+)", prompt, re.M)[1]))
        if len(seen) == 1:
            job.position = 20.0                                 # 탐색: 다음 묶음은 그 위치
        if len(seen) == 3:
            job.stop()
        return real(prompt, n, cancel)

    server.ask = ask
    job.run()
    assert seen == [60, 10, 25] and job.state == "cancelled"
    assert subtrans.load_result(job.key)[2] and set(range(60, 75)) <= set(job.done) and len(job.done) < 90


@pytest.mark.parametrize("mode", ["nogpu_start", "nogpu_ask"])
def test_cpu_fallback(tmp_path, fake, monkeypatch, mode):
    monkeypatch.setenv("FAKE_MODE", mode)
    server = fake()
    job = run_job(tmp_path, server, cues(5))
    assert job.state == "done" and server.cpu and len(job.done) == 5


def test_server_cannot_start(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "dead")
    job = run_job(tmp_path, fake(), cues(5))
    assert job.state == "error" and job.error == "server"


def test_unsupported_and_empty(tmp_path, fake):
    assert run_job(tmp_path, fake(), []).error == "empty"
    assert run_job(tmp_path, fake(), [(0, 1, "안녕하세요")]).error == "lang"


def alive(pid):
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
        return str(pid) in out
    r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(r.stdout.strip()) and not r.stdout.strip().startswith("Z")


def gone(pid, sec=10):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return False


def test_stop_kills_server(fake):
    server = fake()
    server.ensure()
    pid = server.proc.pid
    server.stop()
    assert gone(pid) and not server.running


@pytest.mark.parametrize("hard", [False, True])
def test_no_orphan_after_app_exit_or_kill(tmp_path, hard):
    """앱이 그냥 끝나도(atexit), 강제 종료돼도(감시 셸·Job) llama-server 가 남지 않는다"""
    f = tmp_path / "fake_server.py"
    f.write_text(FAKE, encoding="utf-8")
    code = ("import sys,time\nfrom oneview import subtrans\n"
            f"subtrans.SERVER.command=[sys.executable,{str(f)!r}]\nsubtrans.SERVER.ensure()\n"
            "print(subtrans.SERVER.proc.pid,flush=True)\n" + ("time.sleep(60)\n" if hard else ""))
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, env=dict(os.environ, PYTHONPATH=SRC))
    pid = int(p.stdout.readline())
    if hard:
        assert alive(pid)
        os.kill(p.pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
    p.wait(20)
    assert gone(pid)


# ---------------- 내려받기 ----------------
DATA = os.urandom(600_000)


@pytest.fixture
def web():
    log = {"ranges": [], "agents": [], "range_ok": True}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            rng = self.headers.get("Range")
            log["ranges"].append(rng)
            log["agents"].append(self.headers.get("User-Agent"))
            start = int(rng[6:-1]) if rng and log["range_ok"] else 0
            body = DATA[start:]
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    log["url"] = f"http://127.0.0.1:{s.server_address[1]}/m"
    yield log
    s.shutdown()


@pytest.mark.parametrize("range_ok", [True, False])
def test_download_resume_and_cancel(tmp_path, web, range_ok):
    web["range_ok"] = range_ok
    dest = tmp_path / "models" / "m.gguf"
    kw = dict(url=web["url"], sha256=hashlib.sha256(DATA).hexdigest(), size=len(DATA))
    cancel = threading.Event()
    with pytest.raises(subtrans.Cancelled):
        subtrans.download(dest, progress=lambda n, t: cancel.set(), cancel=cancel, **kw)
    part = dest.with_name("m.gguf.part")
    have = part.stat().st_size
    assert 0 < have < len(DATA) and not dest.exists()
    assert subtrans.download(dest, **kw) == dest and dest.read_bytes() == DATA and not part.exists()
    assert web["ranges"][1] == f"bytes={have}-" and set(web["agents"]) == {"model-downloader/1.0"}


def test_download_hash_mismatch_and_no_space(tmp_path, web, monkeypatch):
    dest = tmp_path / "m.gguf"
    with pytest.raises(subtrans.TransError) as e:
        subtrans.download(dest, url=web["url"], sha256="0" * 64, size=len(DATA))
    assert e.value.code == "hash" and not dest.exists() and not dest.with_name("m.gguf.part").exists()
    monkeypatch.setattr(subtrans.shutil, "disk_usage", lambda p: type("U", (), {"free": 1000})())
    with pytest.raises(subtrans.TransError) as e:
        subtrans.download(dest, url=web["url"], sha256="0" * 64, size=len(DATA))
    assert e.value.code == "space"


def test_embedded_extraction(tmp_path):
    """영상 안에 든 글자 자막을 별도 mpv 로 전부 꺼낸다(겹치는 줄 포함)"""
    import locale
    import shutil

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    locale.setlocale(locale.LC_NUMERIC, "C")
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:05,000\n<i>Hello</i>\nworld\n\n2\n00:00:02,000 --> 00:00:03,000\nOverlap\n\n"
                   + "".join(f"{i}\n00:00:{i:02d},000 --> 00:00:{i:02d},200\nline {i}\n\n" for i in range(6, 40)), encoding="utf-8")
    mkv = tmp_path / "v.mkv"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=size=64x64:rate=10:duration=40", "-i", str(srt),
                    "-c:v", "libx264", "-c:s", "srt", str(mkv)], check=True)
    got = subtrans.extract_embedded(mkv, 1, threading.Event())
    assert len(got) == 36 and got[0] == (1.0, 5.0, "Hello\nworld") and got[1][2] == "Overlap" and got[-1][2] == "line 39"
