"""파인더식 파일 작업: 이름 바꾸기·휴지통·새 폴더·경로 복사. 썸네일 목록과 사이드바 우클릭 메뉴가 같이 쓴다.

- 삭제는 항상 `QFile.moveToTrash`(휴지통)만 쓰고 영구 삭제는 하지 않는다. 반드시 확인 대화상자를 거친다.
- 대화상자(ask_text·confirm)와 시스템 호출(trash·clip_set)은 모듈 함수라서 점검에서 바꿔 끼울 수 있다.
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QFile
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QInputDialog, QMessageBox

from ..media import disp
from . import places
from .i18n import tr


# ---------- 시스템 호출(점검에서 가짜로 바꾼다) ----------
def clip_set(text: str):
    QGuiApplication.clipboard().setText(text)


def trash(path) -> bool:
    return bool(QFile.moveToTrash(str(path)))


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
    if not new.strip() or new in (".", "..") or any(c in new for c in "/\\\0") or (os.name == "nt" and any(c in new for c in ':*?"<>|')):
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


def trash_paths(parent, paths: list[Path], text: str) -> tuple[list[Path], list[Path]]:
    """확인 뒤 휴지통으로 옮긴다. (옮긴 경로들, 못 옮긴 경로들). 취소하면 둘 다 빈 목록."""
    paths = [Path(p) for p in paths]
    if not paths or not confirm(parent, tr("fo.trash.title"), text, tr("fo.trash.ok")):
        return [], []
    ok, bad = [], []
    for p in paths:
        (ok if trash(p) else bad).append(p)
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
