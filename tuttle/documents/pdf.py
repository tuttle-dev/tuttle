"""Fill the HTML templates of the documents and turn them into PDF files."""

import platform
from pathlib import Path
from typing import Optional

import jinja2
from loguru import logger

from ..i18n import _, ngettext

try:
    import plutoprint
except ImportError as ex:
    # plutoprint's macOS build needs macOS 14 or newer; on older systems its
    # native library fails to load. Keep the app usable and explain the
    # problem when a PDF is requested.
    logger.warning(f"PDF engine could not be loaded: {ex}")
    plutoprint = None


def document_environment(*template_dirs) -> jinja2.Environment:
    """Jinja environment for a client-facing document in the current language."""
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(template_dirs))
    env.globals.update(_=_, ngettext=ngettext)
    return env


def get_template_path(template_name) -> str:
    """Get the path to an HTML template by name"""
    app_dir = Path(__file__).resolve().parents[2]
    template_path = app_dir / Path(f"templates/{template_name}")
    logger.info(f"Template path: {template_path}")
    return template_path


def get_shared_template_path() -> Path:
    """Directory of partials and stylesheets every document template shares.

    Lets the templates import one definition of the parts that must not drift
    between skins — notably the deposit/final settlement layout, where the
    markup carries the legal statement of what has been deducted.
    """
    return Path(__file__).resolve().parents[2] / "templates" / "_shared"


class PdfEngineUnavailable(RuntimeError):
    """The PDF engine cannot run on this system. The message says what to do."""


def pdf_engine_unavailable_message() -> Optional[str]:
    """Why PDFs can't be created on this system, or None if they can."""
    if plutoprint is not None:
        return None
    mac_version = platform.mac_ver()[0]
    if mac_version and int(mac_version.split(".")[0]) < 14:
        return "Creating PDFs requires macOS 14 (Sonoma) or newer. Update macOS to create PDFs."
    return "The PDF engine could not be loaded. Reinstall Tuttle to create PDFs."


def convert_html_to_pdf(
    in_path,
    out_path,
    css_paths=[],
):
    """Convert an HTML file to PDF using plutoprint.

    CSS is resolved automatically from <link> tags in the HTML via
    the file:// URL.  The *css_paths* parameter is accepted for
    interface compatibility but ignored.
    """
    logger.info(f"converting html to pdf: {in_path} -> {out_path}")
    unavailable = pdf_engine_unavailable_message()
    if unavailable:
        raise PdfEngineUnavailable(unavailable)
    book = plutoprint.Book(plutoprint.PAGE_SIZE_A4)
    book.load_url(Path(in_path).resolve().as_uri())
    book.write_to_pdf(str(out_path))
