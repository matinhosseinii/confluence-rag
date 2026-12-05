# Bundled Persian seed PDFs

These five synthetic PDFs are loaded directly by `python -m app.seed apply`.
The backend Docker build already copies this directory. No external font,
renderer, font installation or font volume is needed to seed.

`app/seed/dataset.py::PDFS` remains the source of truth for each slug, stable
UUID5 attachment ID, parent page, public filename, title and Persian paragraphs.
Files here use the internal slug (`onboarding`, `benefits`, `runbook`, `joint`,
`alpha`); the attachment's original Persian filename is assigned by the runner.
The PDFs contain embedded font subsets and shaped text, not images.
Title and author metadata retain the original seed values.

The HTML writer omits Unicode mappings for some contextual Persian glyphs.
PDF `ActualText` supplies the exact logical Unicode from PDFS on invisible
paragraph anchors; the visible shaped content has empty `ActualText` to prevent
duplicate extraction. PyMuPDF extraction therefore preserves spaces, Persian
ی/ک, ZWNJ, diacritics, digits and punctuation without normalization. Readers
that ignore `ActualText` may still extract incorrect glyph codes or lose joining
controls; those readers are not covered by the extraction guarantee. Selection
geometry follows paragraph anchors rather than individual visible glyphs.

## Font attribution

Embedded font: **Vazirmatn Regular, version 33.003**, by Saber Rastikerdar.
Copyright 2015 The Vazirmatn Project Authors
(https://github.com/rastikerdar/vazirmatn).
Licensed under the **SIL Open Font License 1.1**; see [OFL.txt](OFL.txt).
This license permits embedding and redistribution. The original TTF is not
bundled; keep this copyright notice and the license with these PDFs.
The copyright, version and license were read from the supplied TTF's name table.
Source TTF SHA-256: `b69fd4c680b8f3f225feabcc655a2c585d97627b8f5f5c0f9985e894069f3a56`.

## Optional developer regeneration

Normal application requirements do not include a PDF renderer. To regenerate
fixtures deliberately, install `backend/requirements-pdf.txt` in a separate
developer environment and supply a licensed Persian-capable static TTF:

```bash
python -m pip install -r backend/requirements-pdf.txt
python backend/tools/regenerate_seed_pdfs.py --font /path/to/Vazirmatn-Regular.ttf --font-license-confirmed
```

The tool uses PyMuPDF 1.28.2 to shape the original logical Persian text and
embed a font subset. It only writes fixture files; it never opens the database
or object store. If changing fonts, update these notices, the source hash and
license as appropriate. Review the resulting PDF changes and Persian appearance,
and compare extracted paragraphs and PDF-only facts with PDFS before committing.
The generator checks exact extraction after serialization before replacing each
fixture. The extraction regressions use PyMuPDF; normal requirements retain only pypdf
for the application's existing structural validation. PyMuPDF is installed only
with developer/test requirements or the optional regeneration requirements.

Verified with PyMuPDF 1.28.2: all seven focused tests pass, including exact
Unicode equality for all five PDFs. Rendered pixels match the prior fixtures
at 120 DPI, and the rendered pages were visually inspected.

Verification commands from `backend/`:

```bash
python -m pytest tests/test_seed_pdfs.py -v
# TEST_DATABASE_URL must point to a dedicated disposable PostgreSQL database.
python -m pytest tests/test_seed.py tests/test_security_seed.py -v -rs
```

Existing owned seed installations retain their original object bytes and
recorded hashes on apply/reset/reactivation; bundled files are only used for
initial creation. Regenerating files does not update existing attachments.
