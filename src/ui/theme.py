"""Refined cold-white modern QSS design system for ShengJian (声笺).

Palette:
  Canvas      #F4F6FA    Card        #FFFFFF    Secondary   #EEF2F7
  Primary     #2459C4    Hover       #1D49A6    Listening   #B45309 (copper)
  Success     #15803D    Danger      #B91C1C    Border      #E2E8F0

Typography: 19px brand / 13px card title / 12px form label / 13px control
Radius:     4px badge / 8px control / 12px card
"""

from __future__ import annotations

from src.ui.icons import ensure_qss_icons


def build_panel_qss() -> str:
    check_icon, chevron_icon = ensure_qss_icons()
    return f"""
QMainWindow, QWidget#rootPage {{
    background: #F4F6FA;
    color: #0F172A;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}}

/* Header bar */
QWidget#headerBar {{
    background: #FFFFFF;
    border-bottom: 1px solid #EEF2F7;
}}
QLabel#appTitle {{
    font-size: 19px;
    font-weight: 600;
    color: #0F172A;
    letter-spacing: 0.5px;
}}
QLabel#appSubtitle {{
    font-size: 12px;
    color: #64748B;
    font-weight: 500;
}}
QLabel#statusPill {{
    background: #EEF2F7;
    color: #475569;
    border-radius: 11px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#statusPill[state="running"] {{
    background: #FEF3C7;
    color: #B45309;
}}
QLabel#statusPill[state="local"] {{
    background: #DCFCE7;
    color: #15803D;
}}
QLabel#statusPill[state="starting"] {{
    background: #E0E7FF;
    color: #2459C4;
}}

/* Full-width white tab strip */
QFrame#tabStrip {{
    background: #FFFFFF;
    border: none;
    border-bottom: 1px solid #E2E8F0;
}}
QPushButton#topTabBtn {{
    background: transparent;
    color: #64748B;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 9px 18px 8px 18px;
    min-height: 20px;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#topTabBtn:hover {{
    color: #0F172A;
}}
QPushButton#topTabBtn:checked {{
    color: #2459C4;
    border-bottom: 2px solid #2459C4;
}}

/* Cards (unbroken rounded frame, inner title) */
QFrame#card {{
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
}}
QFrame#card[active="true"] {{
    background: #FFFFFF;
    border: 1.5px solid #2459C4;
}}
QLabel#cardTitle {{
    color: #0F172A;
    font-size: 13px;
    font-weight: 700;
    background: transparent;
}}
QLabel#cardTitle[active="true"] {{
    color: #2459C4;
}}

/* Segmented backend switcher */
QFrame#modeSwitchBox {{
    background: #E8EDF5;
    border-radius: 8px;
    padding: 3px;
}}
QRadioButton#segBtn {{
    spacing: 0px;
    color: #475569;
    font-weight: 600;
    font-size: 13px;
    padding: 7px 14px;
    border-radius: 6px;
    background: transparent;
}}
QRadioButton#segBtn::indicator {{
    width: 0px;
    height: 0px;
    border: none;
    background: transparent;
}}
QRadioButton#segBtn:hover {{
    color: #0F172A;
}}
QRadioButton#segBtn:focus {{
    outline: none;
}}
QRadioButton#segBtn:checked {{
    background: #FFFFFF;
    color: #2459C4;
    border: 1px solid #DDE5F0;
}}

/* Labels */
QLabel {{
    color: #1E293B;
    background: transparent;
}}
QLabel#formLabel {{
    color: #475569;
    font-size: 12px;
    font-weight: 500;
}}
QLabel#mutedHint {{
    color: #64748B;
    font-size: 12px;
}}
QLabel#valueTag {{
    color: #2459C4;
    font-size: 12px;
    font-weight: 700;
    min-width: 44px;
}}
QLabel#keycap {{
    background: #EEF2F7;
    color: #475569;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    padding: 1px 6px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#statusDot {{
    border-radius: 4px;
}}

/* Inputs */
QLineEdit, QComboBox {{
    background: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    padding: 5px 10px;
    min-height: 24px;
    color: #0F172A;
    font-size: 13px;
    selection-background-color: #DBEAFE;
    selection-color: #0F172A;
}}
QLineEdit[mono="true"], QComboBox[mono="true"] {{
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: 12px;
}}
QLineEdit:hover, QComboBox:hover {{
    border-color: #94A3B8;
}}
QLineEdit:focus, QComboBox:focus {{
    border: 1.5px solid #2459C4;
}}
QLineEdit:disabled, QComboBox:disabled {{
    background: #F1F5F9;
    color: #64748B;
    border-color: #E2E8F0;
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 26px;
    border: none;
    background: transparent;
}}
QComboBox::down-arrow {{
    image: url("{chevron_icon}");
    width: 12px;
    height: 12px;
}}
QComboBox QAbstractItemView {{
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    padding: 4px;
    selection-background-color: #EEF2FF;
    selection-color: #2459C4;
    outline: none;
}}

/* Buttons */
QPushButton {{
    background: #FFFFFF;
    color: #1E293B;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    padding: 5px 14px;
    min-height: 24px;
    font-size: 13px;
    font-weight: 500;
}}
QPushButton:hover {{
    background: #EEF2F7;
    border-color: #94A3B8;
}}
QPushButton:pressed {{
    background: #E2E8F0;
}}
QPushButton:disabled {{
    background: #F1F5F9;
    color: #94A3B8;
    border-color: #E2E8F0;
}}
QPushButton#primaryBtn {{
    background: #2459C4;
    color: #FFFFFF;
    border: 1px solid #2459C4;
    font-weight: 600;
    padding: 7px 18px;
    min-height: 26px;
}}
QPushButton#primaryBtn:hover {{
    background: #1D49A6;
    border-color: #1D49A6;
}}
QPushButton#primaryBtn:disabled {{
    background: #CBD5E1;
    color: #FFFFFF;
    border-color: #CBD5E1;
}}
QPushButton#primaryBtn[running="true"] {{
    background: #B45309;
    border-color: #B45309;
}}
QPushButton#primaryBtn[running="true"]:hover {{
    background: #92400E;
    border-color: #92400E;
}}
QPushButton#ghostBtn {{
    background: transparent;
    border: none;
    color: #475569;
    padding: 2px 8px;
    min-height: 18px;
    font-size: 12px;
    font-weight: 600;
    border-radius: 4px;
}}
QPushButton#ghostBtn:hover {{
    color: #0F172A;
    background: #EEF2F7;
}}
QPushButton#dangerGhostBtn {{
    background: transparent;
    border: 1px solid transparent;
    color: #B91C1C;
    font-weight: 500;
    padding: 5px 12px;
}}
QPushButton#dangerGhostBtn:hover {{
    background: #FEE2E2;
    border-color: #FECACA;
}}

/* Sliders (mathematically centered round thumb, zero bottom clipping) */
QSlider {{
    min-height: 24px;
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: #E2E8F0;
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: #2459C4;
    border-radius: 2px;
}}
QSlider::add-page:horizontal {{
    background: #E2E8F0;
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    border: 2px solid #2459C4;
    width: 12px;
    height: 12px;
    margin: -6px 0;
    border-radius: 8px;
}}
QSlider::handle:horizontal:hover {{
    background: #EEF2FF;
    border-color: #1D49A6;
}}

/* Checkbox with crisp PNG check mark */
QCheckBox {{
    spacing: 8px;
    color: #1E293B;
    font-size: 13px;
    min-height: 24px;
    padding: 2px 0px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1.5px solid #94A3B8;
    background: #FFFFFF;
}}
QCheckBox::indicator:hover {{
    border-color: #2459C4;
}}
QCheckBox::indicator:checked {{
    background: #2459C4;
    border-color: #2459C4;
    image: url("{check_icon}");
}}

/* Indeterminate progress bar */
QProgressBar {{
    background: #EEF2F7;
    border: none;
    border-radius: 3px;
    height: 6px;
    text-align: center;
}}
QProgressBar::chunk {{
    background: #2459C4;
    border-radius: 3px;
}}

/* Transcript & log boxes */
QTextEdit {{
    background: #EEF2F7;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    padding: 8px;
    color: #0F172A;
    font-size: 13px;
}}
QTextEdit#logBox {{
    background: #F8FAFC;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: 12px;
    color: #334155;
}}

/* Fixed bottom action bar */
QFrame#bottomBar {{
    background: #FFFFFF;
    border-top: 1px solid #E2E8F0;
}}

/* Slim modern scrollbars */
QScrollArea {{
    border: none;
    background: #F4F6FA;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 0;
}}
QScrollBar::handle:vertical {{
    background: #CBD5E1;
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: #94A3B8;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}
"""


PANEL_QSS = build_panel_qss()
