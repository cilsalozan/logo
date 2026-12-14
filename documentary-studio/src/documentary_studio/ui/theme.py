"""Dark 'production suite' theme."""

ACCENT = "#E8A33D"  # warm amber, documentary/film feel
OK = "#3FB27F"
WARN = "#E8A33D"
BAD = "#E05D5D"
MUTED = "#8B93A1"

STATE_COLORS = {"done": OK, "in_progress": WARN, "not_started": "#4A5160"}

STYLESHEET = f"""
QWidget {{ background: #15181E; color: #E6E8EC; font-size: 10pt; }}
QMainWindow::separator {{ background: #232833; }}
#Sidebar {{ background: #0F1115; border-right: 1px solid #232833; }}
#Sidebar QListWidget {{ background: transparent; border: none; outline: none; }}
#Sidebar QListWidget::item {{ padding: 10px 14px; border-radius: 6px; margin: 2px 8px; color: #C9CDD4; }}
#Sidebar QListWidget::item:selected {{ background: #262B36; color: {ACCENT}; }}
#Sidebar QListWidget::item:hover:!selected {{ background: #1B1F27; }}
#Brand {{ font-size: 13pt; font-weight: 600; padding: 18px 16px 6px 16px; color: #FFFFFF; background: transparent; }}
#BrandSub {{ color: {MUTED}; padding: 0 16px 14px 16px; font-size: 8.5pt; background: transparent; }}
#TopBar {{ background: #12151A; border-bottom: 1px solid #232833; }}
#TopBar QLabel {{ background: transparent; }}
#PageTitle {{ font-size: 16pt; font-weight: 600; }}
#Muted, QLabel[muted="true"] {{ color: {MUTED}; }}
#Card {{ background: #1C2028; border: 1px solid #262B36; border-radius: 10px; }}
#Card QLabel, #Card QCheckBox, #Card QRadioButton {{ background: transparent; }}
#CardTitle {{ font-size: 11pt; font-weight: 600; }}
QPushButton {{ background: #262B36; border: 1px solid #323846; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ background: #2E3441; }}
QPushButton:disabled {{ color: #5C6370; background: #1C2028; }}
QPushButton[primary="true"] {{ background: {ACCENT}; color: #15181E; border: none; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: #F0B456; }}
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QComboBox {{
    background: #0F1115; border: 1px solid #2C3240; border-radius: 6px; padding: 5px 7px;
    selection-background-color: {ACCENT}; selection-color: #15181E; }}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QTableWidget {{ background: #1C2028; border: 1px solid #262B36; border-radius: 8px; gridline-color: #262B36;
    selection-background-color: #2E3441; selection-color: #FFFFFF; }}
QHeaderView::section {{ background: #1C2028; color: {MUTED}; border: none; border-bottom: 1px solid #262B36;
    padding: 6px; }}
QProgressBar {{ background: #0F1115; border: 1px solid #262B36; border-radius: 4px; height: 8px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QPushButton[primary="true"]:disabled {{ background: #4A3E28; color: #8F8A80; }}
QListWidget {{ background: #1C2028; border: 1px solid #262B36; border-radius: 8px; outline: none; }}
QListWidget::item {{ padding: 4px 6px; border-radius: 4px; }}
QListWidget::item:selected {{ background: #2E3441; color: #FFFFFF; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid #4A5160; border-radius: 3px;
    background: #0F1115; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QListWidget::indicator {{ width: 14px; height: 14px; border: 1px solid #4A5160; border-radius: 3px;
    background: #0F1115; }}
QListWidget::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: #3A4150; border-radius: 4px; min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: #4A5160; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
QComboBox QAbstractItemView {{ background: #1C2028; border: 1px solid #2C3240;
    selection-background-color: #2E3441; }}
QStatusBar {{ background: #0F1115; color: {MUTED}; }}
QScrollArea {{ border: none; }}
QToolTip {{ background: #262B36; color: #E6E8EC; border: 1px solid #323846; }}
"""
