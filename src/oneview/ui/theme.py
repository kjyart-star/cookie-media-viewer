"""색·글꼴·QSS. 어두운 단색 + 강조색 하나. 맥·윈도우 동일 모양을 위해 모든 위젯을 QSS 로 칠한다."""
from __future__ import annotations

ACCENT = "#e8a33d"
SELECT_LINE = "#d1a768"   # 「선택됨」 테두리 선 전용(채도를 낮춘 강조색). 단추·글자·강조 바탕은 ACCENT 그대로
BG0 = "#0f0f11"   # 창 바탕·메뉴 막대
BG1 = "#17171a"   # 패널
BG2 = "#1f1f23"   # 입력·버튼 바탕
BG3 = "#2a2a2f"   # 호버
LINE = "#2d2d33"
FG = "#cfcfd4"
FG_DIM = "#85858d"
FG_OFF = "#4a4a50"
HIDDEN_OPACITY = 0.6       # 「숨김 보기」로 보이는 숨김 항목
CANVAS_BG = "#1a1a1a"  # canvas.BG(0.10) 와 같은 값

QSS = f"""
QMainWindow, QDialog {{ background: {BG0}; }}
QWidget {{ color: {FG}; font-size: 12px; }}
QLabel {{ background: transparent; }}
QToolTip {{ background: {BG2}; color: {FG}; border: 1px solid {FG_OFF}; padding: 5px 8px; font-size: 12px; opacity: 255; }}

QMenuBar {{ background: {BG0}; border-bottom: 1px solid {LINE}; padding: 0 4px; }}
QMenuBar::item {{ background: transparent; padding: 4px 10px; border-radius: 3px; }}
QMenuBar::item:selected {{ background: {BG3}; }}
QMenu {{ background: {BG1}; border: 1px solid {LINE}; padding: 4px 0; }}
QMenu::item {{ padding: 5px 28px 5px 24px; }}
QMenu::item:selected {{ background: {BG3}; color: {ACCENT}; }}
QMenu::item:disabled {{ color: {FG_OFF}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}
QMenu::indicator {{ width: 12px; height: 12px; left: 6px; }}

#controlbar, #statusbar, #panel {{ background: {BG1}; }}
#controlbar {{ border-top: 1px solid {LINE}; }}
#controlbar[floating="true"] {{ background: rgba(20, 20, 23, 232); border-top: none; }}
#statusbar {{ border-top: 1px solid {LINE}; }}
#panel {{ border-right: 1px solid {LINE}; }}
#statusbar QLabel {{ color: {FG_DIM}; font-size: 11px; }}
#panelhead {{ color: {FG_DIM}; font-size: 11px; padding: 0 8px; }}

QToolButton {{ background: transparent; border: none; border-radius: 3px; padding: 0; }}
QToolButton:hover {{ background: {BG3}; }}
QToolButton:checked {{ background: {BG2}; }}
QToolButton:pressed {{ background: {LINE}; }}
QToolButton:disabled {{ background: transparent; }}
QToolButton::menu-indicator {{ subcontrol-origin: padding; subcontrol-position: right center; right: 5px; width: 9px; height: 9px; }}
QToolButton[popupMode="2"] {{ padding-right: 20px; }}
QToolButton#textbtn {{ padding: 0 8px; color: {FG}; }}
QToolButton#textbtn[popupMode="2"] {{ padding-right: 20px; }}
QToolButton#textbtn:checked {{ color: {ACCENT}; }}
QToolButton#kindbtn {{ padding: 0 9px; background: {BG2}; border: 1px solid {LINE}; border-radius: 0; }}
QToolButton#kindbtn[seg="first"] {{ border-right: none; border-top-left-radius: 4px; border-bottom-left-radius: 4px; }}
QToolButton#kindbtn[seg="mid2"] {{ border-left: none; }}
QToolButton#kindbtn[seg="last"] {{ border-left: none; border-top-right-radius: 4px; border-bottom-right-radius: 4px; }}
QToolButton#kindbtn:hover {{ background: {BG3}; }}
QToolButton#kindbtn:checked {{ background: {ACCENT}; color: #1a1a1a; border-color: {ACCENT}; }}
#modebar {{ background: {BG1}; border-bottom: 1px solid {LINE}; }}
QToolButton#modebtn {{ padding: 0 18px; color: {FG_DIM}; font-size: 13px; border: 1px solid {LINE}; border-radius: 4px; }}
QToolButton#modebtn:hover {{ background: {BG3}; color: {FG}; }}
QToolButton#modebtn:checked {{ background: {ACCENT}; color: #1a1a1a; font-weight: 600; border-color: {ACCENT}; }}
QToolButton#textbtn:disabled {{ color: {FG_OFF}; }}
QToolButton#textbtn[ready="true"]:enabled {{ background: {ACCENT}; color: #1a1a1a; font-weight: 600; }}
QToolButton#textbtn[ready="true"]:enabled:hover {{ background: #f0b559; }}

QPushButton {{ background: {BG2}; border: 1px solid {LINE}; border-radius: 3px; padding: 4px 12px; }}
QPushButton:hover {{ background: {BG3}; }}
QPushButton:default {{ border-color: {ACCENT}; }}

QComboBox {{ background: {BG2}; border: 1px solid {LINE}; border-radius: 3px; padding: 1px 6px; min-height: 20px; }}
QComboBox:hover {{ background: {BG3}; }}
QComboBox:disabled {{ color: {FG_OFF}; }}
QComboBox::drop-down {{ border: none; width: 14px; }}
QComboBox QAbstractItemView {{ background: {BG1}; border: 1px solid {LINE}; selection-background-color: {BG3};
  selection-color: {ACCENT}; outline: none; }}

QSpinBox, QDoubleSpinBox {{ background: {BG2}; border: 1px solid {LINE}; border-radius: 3px; padding: 1px 4px;
  min-height: 20px; selection-background-color: {ACCENT}; selection-color: #000; }}
QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {FG_OFF}; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; }}


QListWidget {{ background: {BG1}; border: none; outline: none; }}
QListWidget::item {{ padding: 4px 8px; border: none; }}
QListWidget::item:hover {{ background: {BG2}; }}
QListWidget::item:selected {{ background: {BG3}; color: {FG}; }}

QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {FG_OFF}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; }}
QScrollBar::handle:horizontal {{ background: {LINE}; border-radius: 4px; min-width: 24px; }}

QSplitter::handle {{ background: {LINE}; }}
QTableView, QTreeWidget, QPlainTextEdit {{ background: {BG1}; }}
QTableWidget {{ background: {BG1}; border: 1px solid {LINE}; gridline-color: {LINE}; }}
QTableWidget::item:selected {{ background: {BG3}; color: {ACCENT}; }}
QHeaderView::section {{ background: {BG2}; color: {FG_DIM}; border: none; padding: 4px 8px; }}
QCheckBox {{ spacing: 6px; }}
QLineEdit {{ background: {BG2}; border: 1px solid {LINE}; border-radius: 3px; padding: 2px 6px; min-height: 20px;
  selection-background-color: {ACCENT}; selection-color: #000; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
#browser {{ background: {BG0}; }}
#browser QListView, #panelbrowser QListView {{ background: {BG0}; border: none; outline: none; }}
#sidebar {{ background: {BG1}; border-right: 1px solid {LINE}; }}
#sidebar[hot="true"] {{ border: 1px solid {ACCENT}; }}
#browser QListWidget#sblist {{ background: {BG1}; border: none; outline: none; }}
#browser QListWidget#sblist::item {{ padding: 2px 6px; margin: 0 6px; border-radius: 4px; }}
#browser QListWidget#sblist::item:hover {{ background: {BG2}; }}
#browser QListWidget#sblist::item:selected {{ background: {BG3}; color: {ACCENT}; }}
#browser QListWidget#sblist::item:disabled {{ color: {FG_OFF}; }}
#browser QTreeView#sbtree {{ background: {BG1}; border: none; outline: none; border-top: 1px solid {LINE}; }}
#browser QTreeView#sbtree::item {{ padding: 2px 0; }}
#browser QTreeView#sbtree::item:hover {{ background: {BG2}; }}
#browser QTreeView#sbtree::item:selected {{ background: {BG3}; color: {ACCENT}; }}
#brtray {{ background: {BG1}; border-top: 1px solid {LINE}; }}
#brcount {{ color: {FG_DIM}; font-size: 11px; }}
#brempty {{ color: {FG_DIM}; font-size: 13px; background: transparent; }}
QToolButton#navbtn {{ color: {FG}; font-size: 14px; }}
QToolButton#navbtn:disabled {{ color: {FG_OFF}; }}
QToolButton#crumb {{ color: {FG_DIM}; padding: 0 6px; }}
QToolButton#crumb::menu-indicator {{ image: none; width: 0; }}
QToolButton#crumb_last {{ color: {FG}; padding: 0 6px; font-weight: bold; }}
QLabel#crumbsep {{ color: {FG_OFF}; padding: 0 1px; }}
QLabel#slotdrop {{ background: {BG2}; border: 1px dashed {FG_OFF}; border-radius: 4px; padding: 0 8px; color: {FG_DIM}; }}
QLabel#slotdrop[full="true"] {{ color: {FG}; border-style: solid; border-color: {LINE}; }}
QLabel#slotdrop[hot="true"] {{ border: 1px solid {ACCENT}; color: {ACCENT}; }}
QSlider::groove:horizontal {{ background: {LINE}; height: 3px; border-radius: 1px; }}
QSlider::handle:horizontal {{ background: {FG}; width: 12px; height: 12px; margin: -5px 0; border-radius: 6px; }}
QSlider::sub-page:horizontal {{ background: {FG_DIM}; border-radius: 1px; }}
#brstatus {{ border-top: 1px solid {LINE}; }}
#brtabs {{ background: transparent; }}
QTabBar#brtabbar {{ background: transparent; }}
QTabBar#brtabbar::tab {{ background: {BG2}; color: {FG_DIM}; padding: 0 8px; height: 24px; min-width: 90px; max-width: 220px;
  border-radius: 5px; margin: 0 3px 0 0; }}
QTabBar#brtabbar::tab:hover {{ background: {BG3}; }}
QTabBar#brtabbar::tab:selected {{ background: rgba(232,163,61,56); color: {ACCENT}; }}
QToolButton#tabclose {{ color: {FG_DIM}; font-size: 13px; border-radius: 8px; }}
QToolButton#tabclose:hover {{ background: {BG3}; color: {FG}; }}
#brhdr QHeaderView::section {{ background: {BG0}; color: {FG_DIM}; border: none; border-bottom: 1px solid {LINE};
  border-right: 1px solid {LINE}; padding: 0 8px; font-size: 11px; }}
QLineEdit#pathedit[bad="true"] {{ border-color: #e0675a; }}
QFrame#popup {{ background: {BG1}; border: 1px solid {LINE}; }}
"""


def fmt_tc(frame: int, fps: float) -> str:
    """프레임 번호 -> HH:MM:SS:FF"""
    base = max(1, round(fps))
    frame = max(0, int(frame))
    s, f = divmod(frame, base)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"
