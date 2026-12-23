"""「설정…」 창: 언어, 시퀀스 처리, 기본 fps, 슬롯 라벨 표시, 단축키 설정 열기. 바꾸면 바로 적용된다."""
from __future__ import annotations

import sys

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from . import actions as AC
from . import seqfps
from .. import seqcache
from . import i18n
from .i18n import tr

POLICIES = ("always", "ask", "never")


class SettingsDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(tr("set.title"))
        self.setMinimumWidth(460)
        T = AC.plain_tip

        self.lang = QComboBox()
        langs = ("auto", "ko", "en", "ja", "zh")
        for code in langs:
            self.lang.addItem(i18n.lang_name(code), code)
        self.lang.setCurrentIndex(langs.index(i18n.setting()))
        self.lang.setToolTip(T(tr("set.language"), tr("set.language.d")))

        self.policy = QComboBox()
        for k in POLICIES:
            self.policy.addItem(AC.BY_ID[f"policy_{k}"].name, k)
            self.policy.setItemData(self.policy.count() - 1, AC.tip(f"policy_{k}"), 3)
        self.policy.setCurrentIndex(POLICIES.index(win._seq_policy))
        self.policy.setToolTip(T(tr("set.policy"), tr("set.policy.d")))

        self.folder_open = QComboBox()
        for k in ("thumbs", "first"):
            self.folder_open.addItem(tr(f"set.folder_open.{k}"), k)
        self.folder_open.setCurrentIndex(("thumbs", "first").index(win.folder_open))
        self.folder_open.setToolTip(T(tr("set.folder_open"), tr("set.folder_open.d")))

        self.autoplay = QCheckBox(tr("set.autoplay"))
        self.autoplay.setChecked(win.open_autoplay)
        self.autoplay.setToolTip(T(tr("set.autoplay"), tr("set.autoplay.d")))

        self.fps = QDoubleSpinBox()
        self.fps.setRange(1, 120)
        self.fps.setDecimals(3)
        self.fps.setSuffix(" fps")
        self.fps.setValue(win.seq_fps_default)
        self.fps.setKeyboardTracking(False)
        self.fps.setToolTip(T(tr("set.fps"), tr("set.fps.d")))

        self.cache_mode = QComboBox()
        for k in seqcache.MODES:
            self.cache_mode.addItem(tr(f"set.seq_cache.{k}"), k)
        self.cache_mode.setCurrentIndex(seqcache.MODES.index(win.seqcache.mode))
        self.cache_mode.setToolTip(T(tr("set.seq_cache"), tr("set.seq_cache.d")))

        self.cache_limit = QDoubleSpinBox()
        self.cache_limit.setRange(0, 1024)
        self.cache_limit.setDecimals(1)
        self.cache_limit.setSingleStep(0.5)
        self.cache_limit.setSuffix(" GB")
        self.cache_limit.setSpecialValueText(tr("set.seq_cache_limit.auto"))   # 0 = 자동
        self.cache_limit.setValue(win.seqcache.limit_gb)
        self.cache_limit.setKeyboardTracking(False)
        self.cache_limit.setToolTip(T(tr("set.seq_cache_limit"), tr("set.seq_cache_limit.d")))

        self.mac_native_fs = QCheckBox(tr("set.mac_native_fs"))
        self.mac_native_fs.setChecked(win.mac_native_fs)
        self.mac_native_fs.setToolTip(T(tr("set.mac_native_fs"), tr("set.mac_native_fs.d")))

        self.labels = QCheckBox(AC.BY_ID["labels"].name)
        self.labels.setChecked(win.overlay.show_labels)
        self.labels.setToolTip(AC.tip("labels"))

        self.update_auto = QCheckBox(tr("set.update_auto"))
        self.update_auto.setChecked(win.updater.auto_enabled())
        self.update_auto.setToolTip(T(tr("set.update_auto"), tr("set.update_auto.d")))

        self.b_keys = QPushButton(AC.BY_ID["keysettings"].name)
        self.b_keys.setToolTip(AC.tip("keysettings"))
        self.b_close = QPushButton(tr("btn.close"))
        self.b_close.setToolTip(T(tr("btn.close"), tr("btn.close.d")))
        self.b_close.setDefault(True)

        form = QFormLayout()
        for text, desc, w in ((tr("set.language"), "set.language.d", self.lang),
                              (tr("set.folder_open"), "set.folder_open.d", self.folder_open),
                              (tr("set.policy"), "set.policy.d", self.policy),
                              (tr("set.fps"), "set.fps.d", self.fps),
                              (tr("set.seq_cache"), "set.seq_cache.d", self.cache_mode),
                              (tr("set.seq_cache_limit"), "set.seq_cache_limit.d", self.cache_limit)):
            l = QLabel(text)
            l.setToolTip(T(text, tr(desc)))
            form.addRow(l, w)
        form.addRow("", self.autoplay)
        if sys.platform == "darwin":
            form.addRow("", self.mac_native_fs)
        form.addRow("", self.labels)
        form.addRow("", self.update_auto)
        bottom = QHBoxLayout()
        bottom.addWidget(self.b_keys)
        bottom.addStretch(1)
        bottom.addWidget(self.b_close)
        v = QVBoxLayout(self)
        v.addLayout(form)
        v.addSpacing(8)
        v.addLayout(bottom)

        self.lang.activated.connect(self._lang)
        self.policy.activated.connect(lambda _i: win.set_policy(self.policy.currentData()))
        self.folder_open.activated.connect(lambda _i: win.set_folder_open(self.folder_open.currentData()))
        self.autoplay.toggled.connect(win.set_open_autoplay)
        self.mac_native_fs.toggled.connect(win.set_mac_native_fs)
        self.fps.editingFinished.connect(self._fps)
        self.cache_mode.activated.connect(lambda _i: win.seqcache.set_mode(self.cache_mode.currentData()))
        self.cache_limit.valueChanged.connect(win.seqcache.set_limit_gb)
        self.labels.toggled.connect(win.toggle_labels)
        self.update_auto.toggled.connect(win.updater.set_auto)
        self.b_keys.clicked.connect(win.show_key_settings)
        self.b_close.clicked.connect(self.accept)

    def _fps(self):
        """처음 여는 시퀀스의 기본 fps(열려 있는 시퀀스는 건드리지 않는다)"""
        self.win.seq_fps_default = seqfps.clamp(self.fps.value())

    def _lang(self, _i=None):
        self.win.set_language(self.lang.currentData())
        self.reopen_for_language()

    def reopen_for_language(self):
        """열려 있는 이 창도 새 언어로 다시 만든다."""
        self.done(0)
        QTimer.singleShot(0, self.win.show_settings)
