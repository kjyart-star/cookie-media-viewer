"""「기본 앱으로 등록」: 순서·건너뛰기·거절·오류·중지(가짜 호출). 실제 setDefaultApplication 은 절대 부르지 않는다."""
import plistlib
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from oneview import macshell, testmode
from oneview.ui import actions as AC
from oneview.ui import defaultapp as DA
from oneview.ui import i18n

UTIS = {"mp4": "public.mpeg-4", "m4v": "public.mpeg-4", "mkv": "org.matroska.mkv", "mov": "com.apple.quicktime-movie",
        "ts": "public.mpeg-2-transport-stream", "jpg": "public.jpeg", "jpeg": "public.jpeg", "blend": "org.blender.blend"}


def bundle(tmp_path, name, ident):
    app = tmp_path / f"{name}.app"
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": ident}))
    return str(app)


class Fake:
    def __init__(self, current=None, answers=None, later=False):
        self.current, self.answers, self.later = dict(current or {}), answers or {}, later
        self.calls, self.pending = [], []

    def content_type(self, ext):
        return UTIS.get(ext)

    def default_app(self, uti):
        return self.current.get(uti, "")

    def can_set_default(self):
        return True

    def set_default_app(self, app, uti, done):
        self.calls.append(uti)
        answer = self.answers.get(uti)
        if isinstance(answer, Exception):
            raise answer

        def finish():
            if answer is None:
                self.current[uti] = app
            done(answer)

        self.pending.append(finish) if self.later else finish()


@pytest.fixture
def ours(tmp_path):
    return bundle(tmp_path, "ours", DA.APP_ID)


def run(job):
    while job.step():
        pass


def test_one_at_a_time_in_order(ours):
    api, seen = Fake(later=True), []
    job = DA.Registration(api, ours, ["a", "b", "c"], lambda *r: seen.append(r))
    assert job.step() and api.calls == ["a"] and job.left == 3
    assert job.step() and api.calls == ["a"]          # 답이 오기 전에는 다음을 부르지 않는다
    api.pending.pop()()
    assert job.step() and api.calls == ["a", "b"] and job.left == 2
    api.pending.pop()()
    job.step()
    api.pending.pop()()
    assert not job.step() and job.left == 0
    assert seen == [("a", "done", ""), ("b", "done", ""), ("c", "done", "")]


def test_skip_declined_error(ours, tmp_path):
    other = bundle(tmp_path, "other", "com.example.other")
    api = Fake(current={"a": ours, "b": other},
               answers={"b": ("NSCocoaErrorDomain", 3072, "x"), "c": ("NSOSStatusErrorDomain", -54, "nope"),
                        "d": OSError("boom"), "e": ("NSOSStatusErrorDomain", -128, "x")})
    seen = []
    run(DA.Registration(api, ours, list("abcdef"), lambda *r: seen.append(r)))
    assert api.calls == list("bcdef")
    assert seen == [("a", "ours", ""), ("b", "declined", ""), ("c", "error", "nope (NSOSStatusErrorDomain -54)"),
                    ("d", "error", "boom"), ("e", "declined", ""), ("f", "done", "")]


def test_cancel_stops_the_rest(ours):
    api, seen = Fake(later=True), []
    job = DA.Registration(api, ours, ["a", "b", "c"], lambda *r: seen.append(r))
    job.step()
    job.cancel()
    assert seen == [("b", "cancelled", ""), ("c", "cancelled", "")] and job.step()
    api.pending.pop()()
    assert not job.step() and api.calls == ["a"] and seen[-1] == ("a", "done", "")


def test_formats_group_and_default_selection():
    rows = {tuple(f.exts): f for f in DA.formats(Fake())}
    assert rows[("m4v", "mp4")].preselected and rows[("mkv",)].preselected
    assert not rows[("ts",)].preselected and not rows[("blend",)].preselected
    assert not rows[("jpeg", "jpg")].preselected                              # 영상만 기본 선택
    assert rows[("avi",)].uti is None and not rows[("avi",)].preselected      # 모르는 확장자


def test_bundle_state():
    exe = "/Contents/MacOS/CookieMediaViewer"
    assert DA.bundle_state("/usr/bin/python3", False) == ("", "defapp.why.dev")
    assert DA.bundle_state("/Applications/X.app" + exe, False)[1] == "defapp.why.dev"
    assert DA.bundle_state("/Volumes/dmg/X.app" + exe, True) == ("/Volumes/dmg/X.app", "defapp.why.place")
    assert DA.bundle_state("/Applications/X.app" + exe, True) == ("/Applications/X.app", "")


def test_menu_is_mac_only():
    assert ("default_app" in AC.BY_ID) == (sys.platform == "darwin")
    if sys.platform == "darwin":
        assert AC.KM.default_keys("default_app") == []                        # 기본 키 없음, 단축키 설정에는 나온다
        assert AC.BY_ID["default_app"].cb is not None and not AC.BY_ID["default_app"].fixed


@pytest.fixture(scope="module")
def qapp():
    testmode.force_hide()
    app = QApplication.instance() or QApplication([])
    testmode.install(app)
    i18n.set_language("ko")
    return app


def test_dialog_register_flow(qapp, ours, tmp_path):
    other = bundle(tmp_path, "other", "com.example.other")
    api = Fake(current={"org.matroska.mkv": other, "com.apple.quicktime-movie": ours},
               answers={"public.mpeg-4": ("NSCocoaErrorDomain", 3072, "x")}, later=True)
    d = DA.DefaultAppDialog(api=api, state=(ours, ""))
    assert d.selected() == ["public.mpeg-4", "org.matroska.mkv", "com.apple.quicktime-movie"]
    assert d.rows["org.matroska.mkv"].text(1) == "other" and d.b_register.isEnabled()
    d.register()
    assert api.calls == ["public.mpeg-4"] and not d.b_register.isEnabled() and "3" in d.status.text()
    api.pending.pop()()
    d.tick()
    assert api.calls == ["public.mpeg-4", "org.matroska.mkv"]
    api.pending.pop()()
    d.tick()                                                  # 마지막(mov)은 이미 우리 앱: 부르지 않는다
    assert d.job is None and len(api.calls) == 2
    assert d.rows["public.mpeg-4"].text(2) == "거절됨" and d.rows["org.matroska.mkv"].text(1) == "이 앱"
    assert d.rows["com.apple.quicktime-movie"].text(2) == "이미 이 앱"
    assert d.b_register.isEnabled()
    d.close()


def test_dialog_close_stops(qapp, ours):
    api = Fake(later=True)
    d = DA.DefaultAppDialog(api=api, state=(ours, ""))
    d.register()
    d.reject()
    api.pending.pop()()
    assert d.job is None and not d.timer.isActive() and len(api.calls) == 1


def test_dialog_category_boxes(qapp, ours):
    d = DA.DefaultAppDialog(api=Fake(), state=(ours, ""))
    assert d.boxes["video"].checkState() == Qt.PartiallyChecked             # ts 는 빠져 있다
    assert d.boxes["image"].checkState() == Qt.Unchecked
    d.boxes["image"].click()
    assert d.boxes["image"].checkState() == Qt.Checked and "public.jpeg" in d.selected()
    d.boxes["video"].click()
    assert "public.mpeg-2-transport-stream" in d.selected()                 # 종류를 직접 고르면 ts 도
    d.boxes["video"].click()
    assert d.selected() == ["public.jpeg"]
    d.close()


def test_dialog_disabled_outside_applications(qapp):
    api = Fake()
    d = DA.DefaultAppDialog(api=api, state=("", "defapp.why.dev"))
    assert d.selected() and not d.b_register.isEnabled() and d.why_label.text() == i18n.tr("defapp.why.dev")
    d.register()
    assert not api.calls
    for it in d.rows.values():
        it.setCheckState(0, Qt.Unchecked)
    d.close()


# ---- 맥: 부르지 않고 확인할 수 있는 것만 ----
@pytest.mark.skipif(sys.platform != "darwin", reason="맥 전용")
def test_selectors_and_signatures():
    import ctypes

    assert macshell.can_set_default()
    objc, msg, _cls, _text, ws = macshell._workspace()

    def signature(sel):
        s = msg(ws, "methodSignatureForSelector:", objc.sel_registerName(sel.encode()))
        n = msg(s, "numberOfArguments", res=ctypes.c_ulong)
        kinds = [msg(s, "getArgumentTypeAtIndex:", i, types=[ctypes.c_ulong], res=ctypes.c_char_p) for i in range(n)]
        return msg(s, "methodReturnType", res=ctypes.c_char_p), kinds

    assert signature(macshell.SET_DEFAULT_SEL) == (b"v", [b"@", b":", b"@", b"@", b"@?"])
    assert signature(macshell.GET_DEFAULT_SEL) == (b"@", [b"@", b":", b"@"])
    assert macshell.content_type("mp4") == "public.mpeg-4" and macshell.content_type("jpg") == "public.jpeg"
    assert macshell.content_type("zzqqxx") is None
    assert macshell.default_app("public.jpeg").endswith(".app")     # 읽기만


@pytest.mark.skipif(sys.platform != "darwin", reason="맥 전용")
def test_block_reaches_python():
    import ctypes

    got = []
    block = macshell.error_block(got.append)
    invoke = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)(block.invoke)
    invoke(ctypes.addressof(block), None)
    invoke(ctypes.addressof(block), 1234)       # 포인터 값만 전달(읽지 않는다)
    assert got == [None, 1234]
    # objc 런타임이 블록으로 알아보고 copy/release 해도 그대로(전역 블록)
    objc, msg, _cls, _text, _ws = macshell._workspace()
    assert msg(ctypes.addressof(block), "copy") == ctypes.addressof(block)
