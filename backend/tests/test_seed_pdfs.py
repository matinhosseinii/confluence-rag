"""Pure layout regressions; rendering and logical extraction need separate review."""
from unittest.mock import Mock
import pytest
from app.seed.pdfs import reshape, visual_line, wrap_logical


def test_persian_joining_and_zwnj():
    joined = reshape('میروم')
    separated = reshape('می\u200cروم')
    assert joined != separated  # A non-joining boundary must change contextual glyphs.
    assert any('\ufb50' <= c <= '\ufeff' for c in separated)
    wrapped = wrap_logical('ما می\u200cرویم و می\u200cنویسیم', 12, len)
    assert 'می\u200cرویم' in ' '.join(wrapped)
    assert 'می\u200cنویسیم' in ' '.join(wrapped)
    assert all(len(line) <= 12 for line in wrapped)


def test_mixed_english_numbers_and_punctuation():
    text = 'نسخه FastAPI 3.12، شناسه ۱۲۳ و 456 (آزمایش).'
    visual = visual_line(text)
    assert 'FastAPI' in visual and '3.12' in visual
    assert '۱۲۳' in visual and '456' in visual
    assert '،' in visual and '(' in visual and ')' in visual and '.' in visual
    assert 'IPAtsaF' not in visual and '21.3' not in visual
    assert visual != text


def test_wrapping_uses_logical_text_before_bidi(monkeypatch):
    from app.seed import pdfs
    bidi = Mock(side_effect=lambda value, **kwargs: value[::-1])
    monkeypatch.setattr('bidi.algorithm.get_display', bidi)
    calls = []
    def measure(line):
        calls.append(line)
        return len(line)
    source = 'متن فارسی FastAPI 3.12 و می\u200cرویم'
    logical = pdfs.wrap_logical(source, 14, measure)
    assert ' '.join(logical) == source
    assert all(len(line) <= 14 for line in logical)
    assert 'FastAPI' in calls and '3.12' in calls
    bidi.assert_not_called()  # Line selection must not reorder the paragraph first.
    for line in logical:
        pdfs.visual_line(line)
    assert bidi.call_count == len(logical)
    assert all(call.kwargs == {'base_dir': 'R'} for call in bidi.call_args_list)


def test_long_tokens_fail_instead_of_splitting_joining_sequences():
    with pytest.raises(ValueError, match='printable line width'):
        wrap_logical('می\u200cنویسیم', 3, len)
    assert wrap_logical('الف\n\nب', 10, len) == ['الف', '', 'ب']


def test_renderer_uses_final_visual_lines_without_native_shaping(tmp_path, monkeypatch):
    from app.seed.pdfs import generate_pdf
    from reportlab.pdfbase import pdfmetrics, ttfonts
    from reportlab.pdfgen import canvas
    from reportlab.lib import pagesizes
    font = tmp_path / 'operator-font.ttf'
    font.write_bytes(b'test-only font stub')
    registration = Mock(face=Mock(charToGlyph=range(0x110000)))
    font_constructor = Mock(return_value=registration)
    monkeypatch.setattr(ttfonts, 'TTFont', font_constructor)
    monkeypatch.setattr(pdfmetrics, 'registerFont', Mock())
    monkeypatch.setattr(pdfmetrics, 'stringWidth', lambda value, name, size: len(value) * 5)
    monkeypatch.setattr(pagesizes, 'A4', (240, 400))
    output = Mock()
    monkeypatch.setattr(canvas, 'Canvas', Mock(return_value=output))
    title = 'راهنمای فارسی'
    lines = ('می\u200cرویم؛ FastAPI 3.12 و عدد ۱۲۳ (آزمون).',)
    generate_pdf(tmp_path / 'review.pdf', title, lines, font)
    font_constructor.assert_called_once_with('SeedPersian', str(font), shapable=False)
    logical = [part for text in (title, *lines) for part in wrap_logical(
        text, 132, lambda value: len(reshape(value)) * 5)]
    assert [call.args[2] for call in output.drawRightString.call_args_list] == [visual_line(line) for line in logical]
    assert all(call.args[0] == 186 and call.kwargs == {'shaping': False}
               for call in output.drawRightString.call_args_list)
    output.save.assert_called_once()
