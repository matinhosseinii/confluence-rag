"""Linux-only bounded PDF parser subprocess. Never renders/extracts PDF content."""
import os
import resource
import sys


def main():
    # Apply limits before importing the parser. Input file itself is size-bounded.
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    from pypdf import PdfReader
    try:
        with open(sys.argv[1], 'rb') as stream:
            if not stream.read(16).startswith(b'%PDF-'):
                return 1
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 1024))
            if b'%%EOF' not in stream.read(1024):
                return 1
            stream.seek(0)
            reader = PdfReader(stream, strict=True)
            if reader.is_encrypted or '/Root' not in reader.trailer:
                return 1
            count = len(reader.pages)
            if count < 1 or count > 10000:
                return 1
            for page in reader.pages:
                # Resolve page dictionaries without decompressing content streams.
                if page.get('/Type') != '/Page' or page.mediabox.width <= 0 or page.mediabox.height <= 0:
                    return 1
        return 0
    except Exception:
        return 1


if __name__ == '__main__':
    sys.exit(main())
