"""Shared number look for 帳號進度 / 目前持倉: the big numbers use Bahnschrift
SemiBold; the cents (with their dot) are smaller and grey, on the same baseline."""
from __future__ import annotations

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QFont, QFontMetricsF

NUMBER_FAMILY = "Bahnschrift"
CARD_BACKGROUND = "#121117"


def number_font(px: float, weight=QFont.Normal) -> QFont:
    font = QFont(NUMBER_FAMILY)
    font.setPixelSize(max(1, int(round(px))))
    font.setWeight(weight)
    return font


def faded(color, amount: float = 0.5, background: str = CARD_BACKGROUND) -> QColor:
    """``color`` mixed toward the card background (amount 1 = unchanged)."""
    a, b = QColor(color), QColor(background)
    return QColor(round(a.red() * amount + b.red() * (1 - amount)),
                  round(a.green() * amount + b.green() * (1 - amount)),
                  round(a.blue() * amount + b.blue() * (1 - amount)))


def _split(text: str) -> tuple[str, str]:
    i = text.rfind(".")
    return (text[:i], text[i + 1:]) if i > 0 else (text, "")


CENTS_RATIO = 0.62


def big_number_width(text: str, px: float) -> float:
    head, cents = _split(text)
    width = QFontMetricsF(number_font(px, QFont.DemiBold)).horizontalAdvance(head)
    if cents:
        width += QFontMetricsF(number_font(px * CENTS_RATIO, QFont.DemiBold)).horizontalAdvance("." + cents)
    return width


def draw_big_number(painter, x: float, top: float, height: float, text: str, color,
                    px: float, cents_color=None) -> float:
    """Draw 「50,301.95」 (「.95」 small and grey) vertically centred in
    (top, height); returns its width."""
    head, cents = _split(text)
    main, small = number_font(px, QFont.DemiBold), number_font(px * CENTS_RATIO, QFont.DemiBold)
    fm, fs = QFontMetricsF(main), QFontMetricsF(small)
    baseline = top + (height + fm.ascent() - fm.descent()) / 2
    painter.setFont(main)
    painter.setPen(QColor(color))
    painter.drawText(QPointF(x, baseline), head)
    width = fm.horizontalAdvance(head)
    if cents:
        painter.setFont(small)
        painter.setPen(QColor(cents_color) if cents_color is not None else faded(color))
        painter.drawText(QPointF(x + width, baseline), "." + cents)
        width += fs.horizontalAdvance("." + cents)
    return width
