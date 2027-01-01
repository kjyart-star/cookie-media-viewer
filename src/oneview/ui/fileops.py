"""파인더식 파일 작업: 이름 바꾸기·휴지통·새 폴더·경로 복사. 썸네일 목록과 사이드바 우클릭 메뉴가 같이 쓴다.

- 삭제는 항상 `QFile.moveToTrash`(휴지통)만 쓰고 영구 삭제는 하지 않는다. 반드시 확인 대화상자를 거친다.
- 대화상자(ask_text·confirm)와 시스템 호출(trash·clip_set)은 모듈 함수라서 점검에서 바꿔 끼울 수 있다.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QFile
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QInputDialog, QMessageBox

from ..media import disp
from ..renaming import has_bad_chars
from . import places
from .i18n import tr


# ---------- 시스템 호출(점검에서 가짜로 바꾼다) ----------
def clip_set(text: str):
    QGuiApplication.clipboard().setText(text)


def trash(path):
    """휴지통으로. 실패면 False, 성공이면 휴지통 안의 경로(모르면 True)"""
    f = QFile(str(path))             # 인스턴스 함수는 성공하면 fileName 이 휴지통 안 경로로 바뀐다
    if not f.moveToTrash():
        return False
    at = f.fileName()
    return at if at and at != str(path) else True


def ask_text(parent, title: str, label: str, text: str = "") -> str | None:
    s, ok = QInputDialog.getText(parent, title, label, text=text)
    return s if ok else None


def confirm(parent, title: str, text: str, ok_text: str) -> bool:
    box = QMessageBox(QMessageBox.Warning, title, text, QMessageBox.NoButton, parent)
    yes = box.addButton(ok_text, QMessageBox.AcceptRole)
    no = box.addButton(tr("btn.cancel"), QMessageBox.RejectRole)
    box.setDefaultButton(no)
    box.exec()
    return box.clickedButton() is yes


def warn(parent, text: str):
    QMessageBox.warning(parent, tr("app.name"), text)


# ---------- 이름 ----------
def name_error(folder: Path, old: Path, new: str) -> str | None:
    """새 이름을 쓸 수 없으면 사유 문구, 괜찮으면 None"""
    if not new.strip() or new in (".", "..") or has_bad_chars(new, os.name == "nt"):
        return tr("fo.err.invalid")
    dst = folder / new
    if new != old.name and (dst.exists() or dst.is_symlink()):
        try:
            if not dst.samefile(old):          # 대소문자만 바꾸는 이름 바꾸기는 같은 파일이라 허용
                return tr("fo.err.exists", name=disp(new))
        except OSError:
            return tr("fo.err.exists", name=disp(new))
    return None


def rename_path(parent, path: Path) -> Path | None:
    """이름 입력을 받아 바꾼다. 같은 이름이 있으면 거절(경고). 바꾼 새 경로, 취소·실패면 None."""
    path = Path(path)
    ext = path.suffix if path.is_file() else ""
    label = tr("fo.rename.label_ext", ext=ext) if ext else tr("fo.rename.label")
    cur = disp(path.name)
    while True:
        new = ask_text(parent, tr("fo.rename.title"), label, cur)
        if new is None:
            return None
        new = new.strip()
        if new == path.name or new == disp(path.name):
            return None
        err = name_error(path.parent, path, new)
        if err:
            warn(parent, err)
            cur = new
            continue
        try:
            os.rename(path, path.parent / new)
        except OSError:
            warn(parent, tr("fo.err.fail", name=disp(path.name)))
            return None
        return path.parent / new


def new_folder(parent, folder: Path) -> Path | None:
    folder = Path(folder)
    base = tr("fo.newfolder.default")
    cur = base
    n = 2
    while (folder / cur).exists():
        cur = f"{base} {n}"
        n += 1
    while True:
        name = ask_text(parent, tr("fo.newfolder.title"), tr("fo.newfolder.label"), cur)
        if name is None:
            return None
        name = name.strip()
        err = name_error(folder, Path(name), name)
        if err:
            warn(parent, err)
            cur = name
            continue
        try:
            (folder / name).mkdir()
        except OSError:
            warn(parent, tr("fo.err.fail", name=disp(name)))
            return None
        return folder / name


# ---------- 휴지통 ----------
def trash_text(entries: list[tuple[str, int, bool]]) -> str:
    """확인 문구. entries = (표시 이름, 시퀀스면 프레임 수 아니면 0, 폴더 여부)"""
    if len(entries) == 1:
        name, frames, is_dir = entries[0]
        if frames:
            return tr("fo.trash.seq", name=name, n=frames)
        return tr("fo.trash.folder" if is_dir else "fo.trash.one", name=name)
    text = tr("fo.trash.n", n=len(entries))
    seqs = [f for _n, f, _d in entries if f]
    if seqs:
        text += "\n" + tr("fo.trash.n_seq", s=len(seqs), f=sum(seqs))
    if any(d for _n, _f, d in entries):
        text += "\n" + tr("fo.trash.n_dir")
    return text


closed_for_trash = False     # 마지막 trash_paths 가 옮기기 전에 열어 둔 파일을 닫았는가(실패 안내에 쓴다)
trashed_to: dict = {}        # 마지막 trash_paths: 원래 경로 -> 휴지통 안 경로(모르면 True)
# 앱에서 되돌리기: 윈도우($I 정보 파일)·리눅스(.trashinfo)는 파일만 옮기면 휴지통에 찌꺼기가 남아 맥에서만 한다
CAN_RESTORE = sys.platform == "darwin"


def note_undo(widget, groups: list[list[Path]]):
    """방금 휴지통으로 간 것을 그 창의 되돌리기 기록(ui/movectl)에 넣는다. groups = 항목별 원래 경로들"""
    mover = getattr(widget.window(), "mover", None)
    got = [[(p, trashed_to[p]) for p in g if p in trashed_to] for g in groups]
    got = [g for g in got if g]
    if mover is not None and got:
        mover.note_trash(got)


def trash_done_text(widget, n: int) -> str:
    text = tr("fo.trash.done", n=n)
    if not CAN_RESTORE:
        return text + " · " + tr("fo.trash.restore_os")
    from . import actions as AC

    # 뷰어 화면의 같은 키는 좌우 뒤집기라 썸네일 화면에서만 안내한다
    if getattr(widget.window(), "mode", None) == "browser" and (k := AC.KM.key_text("file_undo")):
        text += " · " + tr("mv.undo_hint", key=k)
    return text


def _release(folders: list[Path]) -> bool:
    """윈도우는 열린 파일이 든 폴더를 옮기지 못한다: 옮기기 전에 모든 창에서 그 안의 파일을 닫는다"""
    from . import windows

    return any([w.release_under(folders) for w in windows.all_windows()])


def _no_bin(path: Path) -> bool:
    """윈도우의 휴지통 없는 위치: 네트워크 경로·네트워크 드라이브·subst 드라이브"""
    if sys.platform != "win32":
        return False
    import ctypes

    s = os.path.abspath(str(path))
    if s.startswith("\\\\"):
        return True
    drive = os.path.splitdrive(s)[0]
    kernel = ctypes.windll.kernel32
    target = ctypes.create_unicode_buffer(1024)
    kernel.QueryDosDeviceW(drive, target, 1024)
    return kernel.GetDriveTypeW(drive + "\\") == 4 or target.value.startswith("\\??\\")


def fail_text(path: Path) -> str:
    """옮기지 못했다는 안내 + 짐작할 수 있는 까닭. 영구 삭제는 하지 않는다."""
    why = "nobin" if _no_bin(path) else "long" if sys.platform == "win32" and len(str(path)) >= 260 else "busy"
    text = tr("fo.trash.fail", name=disp(Path(path).name)) + " — " + tr(f"fo.trash.why.{why}")
    return text + " " + tr("fo.trash.closed") if closed_for_trash else text


def trash_paths(parent, paths: list[Path], text: str) -> tuple[list[Path], list[Path]]:
    """확인 뒤 휴지통으로 옮긴다. (옮긴 경로들, 못 옮긴 경로들). 취소하면 둘 다 빈 목록."""
    global closed_for_trash
    paths = [Path(p) for p in paths]
    if not paths or not confirm(parent, tr("fo.trash.title"), text, tr("fo.trash.ok")):
        return [], []
    folders = [p for p in paths if p.is_dir()]
    closed_for_trash = bool(folders) and sys.platform == "win32" and _release(folders)
    ok, bad = [], []
    trashed_to.clear()
    for p in paths:
        at = trash(p)
        if at:
            ok.append(p)
            trashed_to[p] = at
        else:
            bad.append(p)
    return ok, bad


# ---------- 경로 복사 ----------
def copy_paths(paths) -> None:
    clip_set("\n".join(str(p) for p in paths))


# ---------- 즐겨찾기·최근에 반영 ----------
def _under(p: str, base: str) -> bool:
    b = base.rstrip("/\\")   # 윈도우는 저장된 경로에 / 와 \ 가 섞일 수 있어 둘 다 구분자로 본다
    return p == base or (p.startswith(b) and p[len(b):len(b) + 1] in ("/", "\\"))


def places_follow(cfg, old, new=None):
    """폴더 old 가 new 로 바뀌었거나(new 있음) 없어졌을 때(new=None) 즐겨찾기·최근 폴더 목록을 맞춘다."""
    if cfg is None:
        return
    old = str(old)
    for key, get in ((places.FAV_KEY, places.favorites), (places.RECENT_KEY, places.recent_dirs)):
        cur, out, changed = get(cfg), [], False
        for x in cur:
            if _under(x, old):
                changed = True
                if new is not None:
                    out.append(str(new) + x[len(old):])
            else:
                out.append(x)
        if changed:
            cfg.setValue(key, out)
    places.hub.changed.emit()
