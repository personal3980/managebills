"""Pick a face before measuring and drawing, so wrapping uses the printed widths."""

import os
import re
from functools import lru_cache
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont


@lru_cache(maxsize=1)
def fallback():
    paths = [
        os.getenv("PDF_FALLBACK_FONT", ""),
        "/Library/Fonts/Arial Unicode.ttf",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/usr/share/fonts/truetype/unifont/unifont.ttf",
    ]
    for path in paths:
        if path and Path(path).is_file():
            pdfmetrics.registerFont(TTFont("LedgerUnicode", path))
            return "LedgerUnicode"
    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiMin-W3"))
    return "HeiseiMin-W3"


def face_for(text, face):
    if text.isascii():
        return face
    glyphs = getattr(pdfmetrics.getFont(face).face, "charToGlyph", {})
    if all(ord(c) < 128 or ord(c) in glyphs for c in text):
        return face
    return fallback()


def shape(text):
    return bool(re.search(r"[\u0900-\u0dff]", text))
