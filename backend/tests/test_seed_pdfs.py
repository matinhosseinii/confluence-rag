"""Bundled PDF regressions; no external fonts, storage or database."""
from contextlib import contextmanager
import sys
import unicodedata
from unittest.mock import Mock

import pytest
import pymupdf
from pypdf import PdfReader

from app.seed.dataset import PDFS
from app.seed.runner import PDF_DIRECTORY
from app.services.attachments import validate_pdf


def logical_text(value):
    # Extractors may omit nonprinting joiners or introduce layout whitespace.
    return ''.join(unicodedata.normalize('NFKC', value).replace('\u200c', '').split())


def test_complete_bundled_pdf_inventory():
    assert {path.stem for path in PDF_DIRECTORY.glob('*.pdf')} == {spec[0] for spec in PDFS}
    assert (PDF_DIRECTORY / 'OFL.txt').is_file()


@pytest.mark.parametrize('spec', PDFS, ids=[spec[0] for spec in PDFS])
def test_bundled_persian_text_and_metadata(spec):
    slug, _, _, title, lines = spec
    path = PDF_DIRECTORY / f'{slug}.pdf'
    validate_pdf(str(path))
    reader = PdfReader(path, strict=True)
    assert not reader.is_encrypted
    assert reader.metadata.title == title
    assert reader.metadata.author == 'Mock KB synthetic fixtures'
    with pymupdf.open(path) as document:
        raw = ''.join(page.get_text() for page in document)
    # No normalization: preserve spaces, Persian ی/ک, ZWNJ, diacritics, digits,
    # punctuation and logical order exactly, with no duplicate visual-layer text.
    assert raw == '\n'.join((title, *lines)) + '\n'
    extracted = logical_text(raw)
    # Compare every source paragraph, including the PDF-only facts and numbers;
    # merely finding an Arabic code point would miss reversed or garbled text.
    for text in (title, *lines):
        assert logical_text(text) in extracted


def test_apply_cli_needs_no_font_or_renderer(monkeypatch, capsys):
    from app.seed import __main__ as cli
    monkeypatch.setattr(sys, 'argv', ['app.seed', 'apply'])
    monkeypatch.setenv('SEED_PASSWORD', 'test-password-long-enough')
    monkeypatch.delenv('TEST_SEED_FONT', raising=False)
    for module in ('pymupdf', 'reportlab', 'arabic_reshaper', 'bidi'):
        monkeypatch.setitem(sys.modules, module, None)
    factory, client, settings = object(), object(), object()
    monkeypatch.setattr(cli, 'get_session_factory', lambda: factory)
    monkeypatch.setattr(cli, 'get_settings', lambda: settings)
    @contextmanager
    def storage():
        yield client
    monkeypatch.setattr(cli, 'storage', storage)
    apply = Mock(return_value='Fixture created')
    monkeypatch.setattr(cli, 'apply', apply)
    cli.main()
    apply.assert_called_once_with(factory, client, settings, 'test-password-long-enough')
    assert capsys.readouterr().out == 'Fixture created\n'
