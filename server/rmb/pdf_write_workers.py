"""Small Windows spawn targets for BabelDOC 0.7.1's two PyMuPDF operations.

The parent writer still owns timeouts, cancellation, fallback and replacement.
Importing the complete layout and translation stack in these children adds cost
to every document, though the children only need the PDF library.
"""


def subset_fonts(pdf_path, output_path):
    import pymupdf

    with pymupdf.open(pdf_path) as document:
        document.subset_fonts(fallback=False)
        document.save(output_path)


def save_clean(pdf_path, output_path, garbage=1, deflate=True, clean=True, deflate_fonts=True, linear=False):
    import pymupdf

    with pymupdf.open(pdf_path) as document:
        document.save(output_path, garbage=garbage, deflate=deflate, clean=clean,
                      deflate_fonts=deflate_fonts, linear=linear)


def install():
    import os
    if os.name == "nt":
        from babeldoc.format.pdf.document_il.backend import pdf_creater

        pdf_creater._subset_fonts_process = subset_fonts
        pdf_creater._save_pdf_clean_process = save_clean
