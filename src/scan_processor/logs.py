import logging


def configure() -> None:
    """The log format and levels for the service and the processes it starts."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # OCR libraries log every page and font subset at INFO, which buries the processor's own log.
    for noisy in ("ocrmypdf", "fontTools", "pikepdf", "PIL", "img2pdf", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # Tesseract's own messages per page, such as "Error during processing" when a page has too
    # little text to tell its orientation, or "lots of diacritics". OCRmyPDF recovers from those
    # and raises on real failures, which fail the batch and are logged there.
    logging.getLogger("ocrmypdf._exec.tesseract").setLevel(logging.CRITICAL)
