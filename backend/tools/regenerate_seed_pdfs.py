"""Optional offline fixture authoring; never imported by the application."""
import argparse
from html import escape
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.seed.dataset import PDFS

OUTPUT = Path(__file__).resolve().parents[1] / 'app' / 'seed' / 'fixtures' / 'pdfs'


def actual_text(document, xref, text, tag='Span'):
    """Give a content stream its logical Unicode replacement (PDF ActualText)."""
    import pymupdf
    replacement = pymupdf.get_pdf_str(text).encode('ascii')
    content = document.xref_stream(xref)
    document.update_stream(xref, b'/' + tag.encode('ascii') + b' <</ActualText '
                           + replacement + b'>> BDC\n' + content + b'\nEMC\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--font', type=Path, required=True)
    parser.add_argument('--font-license-confirmed', action='store_true', required=True,
                        help='Confirm embedding/redistribution rights; update the bundled notices')
    args = parser.parse_args()
    font = args.font.resolve()
    if not font.is_file() or font.stat().st_size > 20 * 1024 * 1024:
        parser.error('Provide a readable, openly licensed Persian-capable TTF (at most 20 MiB)')

    import pymupdf  # Only requirements-pdf.txt needs this dependency.

    OUTPUT.mkdir(parents=True, exist_ok=True)
    css = '''
        @font-face {font-family: SeedPersian; src: url("%s");}
        body {font-family: SeedPersian; font-size: 12pt; line-height: 23pt;
              direction: rtl; text-align: right; margin: 0;}
        p {margin: 0 0 14pt 0;}
    ''' % font.name
    for slug, _, _, title, lines in PDFS:
        with pymupdf.open() as document:
            page = document.new_page(width=595.2756, height=841.8898)
            html = '<div dir="rtl" lang="fa">' + ''.join(
                f'<p>{escape(text)}</p>' for text in (title, *lines)) + '</div>'
            spare, _ = page.insert_htmlbox(
                pymupdf.Rect(54, 54, page.rect.width - 54, page.rect.height - 54),
                html, css=css, archive=pymupdf.Archive(str(font.parent)), scale_low=1)
            if spare < 0:
                raise ValueError(f'Fixture does not fit on its page: {slug}')
            # The HTML writer's ToUnicode map omits some contextual Persian
            # glyphs and loses joining controls. Preserve that shaped rendering
            # as an artifact, with empty ActualText to suppress duplicate text.
            for xref in page.get_contents():
                actual_text(document, xref, '', tag='Artifact')
            # A separate invisible anchor per paragraph carries the exact source
            # Unicode. Using a neutral space avoids applying bidi a second time
            # to the replacement text. This also preserves ZWNJ and diacritics.
            for index, text in enumerate((title, *lines)):
                page.insert_text((54, 70 + index * 37), ' ', render_mode=3)
                actual_text(document, page.get_contents()[-1], text)
            document.set_metadata({'title': title, 'author': 'Mock KB synthetic fixtures'})
            document.subset_fonts()
            payload = document.tobytes(garbage=4, deflate=True, no_new_id=True)
        # Reject a broken regeneration before replacing a bundled fixture.
        with pymupdf.open(stream=payload, filetype='pdf') as result:
            extracted = ''.join(page.get_text() for page in result)
        if extracted != '\n'.join((title, *lines)) + '\n':
            raise ValueError(f'Fixture Unicode extraction differs from PDFS: {slug}')
        (OUTPUT / f'{slug}.pdf').write_bytes(payload)


if __name__ == '__main__':
    main()
