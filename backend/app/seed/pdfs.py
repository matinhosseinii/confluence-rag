"""Explicit Persian presentation shaping; no ReportLab bidi/shaping extras."""
from pathlib import Path


def reshape(text):
    from arabic_reshaper import ArabicReshaper
    # Preserve marks and intentional non-joining boundaries; the visual-order
    # algorithm runs separately, only after a final logical line is selected.
    return ArabicReshaper(configuration={
        'delete_harakat': False, 'shift_harakat_position': True,
        'support_ligatures': False,
    }).reshape(text)


def visual_line(logical):
    from bidi.algorithm import get_display
    return get_display(reshape(logical), base_dir='R')


def wrap_logical(text, max_width, measure):
    """Greedy word wrapping in logical order. measure never applies bidi.

    ZWNJ stays inside its word. Overlong tokens fail instead of breaking a
    joining sequence, cutting off a glyph, or silently overflowing the page.
    """
    result = []
    for paragraph in text.split('\n'):
        words = paragraph.split()
        if not words:
            result.append('')
            continue
        line = ''
        for word in words:
            if measure(word) > max_width:
                raise ValueError('A PDF word exceeds the printable line width')
            candidate = f'{line} {word}' if line else word
            if line and measure(candidate) > max_width:
                result.append(line)
                line = word
            else:
                line = candidate
        result.append(line)
    return result


def generate_pdf(path, title, lines, font_path):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.pagesizes import A4
    font = Path(font_path)
    if not font.is_file() or font.stat().st_size > 20 * 1024 * 1024:
        raise ValueError('A readable, openly licensed Persian-capable TTF font is required')
    # Presentation-form glyphs are already selected by arabic-reshaper.
    registered = TTFont('SeedPersian', str(font), shapable=False)
    required = set(''.join((title, *lines))) - set(' \n\u200c')
    if any(ord(char) not in registered.face.charToGlyph for char in required):
        raise ValueError('The supplied font does not cover the fixture characters')
    pdfmetrics.registerFont(registered)
    width, height = A4
    margin, size, leading = 54, 12, 23
    measure = lambda logical: pdfmetrics.stringWidth(reshape(logical), 'SeedPersian', size)
    paragraphs = [wrap_logical(line, width - 2 * margin, measure) for line in (title, *lines)]
    display = [[visual_line(line) for line in paragraph] for paragraph in paragraphs]
    # A font may cover base Persian characters but lack their presentation forms.
    if any(ord(char) not in registered.face.charToGlyph for paragraph in display
           for line in paragraph for char in line if not char.isspace() and char != '\u200c'):
        raise ValueError('The supplied font does not cover shaped Persian glyphs')
    canvas = Canvas(str(path), pagesize=A4, invariant=1, pageCompression=1)
    canvas.setTitle(title)
    canvas.setAuthor('Mock KB synthetic fixtures')
    canvas.setFont('SeedPersian', size)
    y = height - margin
    for paragraph in display:
        for line in paragraph:
            if y < margin + leading:
                canvas.showPage(); canvas.setFont('SeedPersian', size); y = height - margin
            # No RTL paragraph engine, HarfBuzz, or second shaping pass.
            canvas.drawRightString(width - margin, y, line, shaping=False)
            y -= leading
        y -= 14
    canvas.save()
