"""Timesheets as HTML and PDF."""

import functools
import glob
import shutil
from pathlib import Path

import jinja2
import pandas
from babel.dates import format_date

from ..i18n import _, babel_locale, use_language
from ..model import Timesheet, User
from .pdf import convert_html_to_pdf, document_environment, get_template_path


@functools.cache
def timesheet_template_env(template_name: str, language: str) -> jinja2.Environment:
    """Jinja environment for a timesheet template, cached like ``invoice_template_env``."""
    template_env = document_environment(get_template_path(template_name))
    # filters
    template_env.filters["as_hours"] = lambda td: td / pandas.Timedelta("1 hour")
    template_env.filters["date"] = lambda dt: format_date(dt, format="medium", locale=babel_locale()) if dt else ""
    template_env.filters["time"] = lambda dt: dt.strftime("%H:%M") if dt else ""
    template_env.filters["datetime"] = lambda dt: dt.strftime("%Y-%m-%d %H:%M") if dt else ""
    template_env.filters["hours_minutes"] = lambda td: (
        f"{int(td.total_seconds() // 3600)}:{int((td.total_seconds() % 3600) // 60):02d}" if td else ""
    )

    def _is_all_day(item) -> bool:
        """A calendar event is all-day if it starts at midnight and lasts a multiple of 24h."""
        if not item.begin or not item.end:
            return False
        if item.begin.hour or item.begin.minute or item.begin.second:
            return False
        total = (item.end - item.begin).total_seconds()
        return total > 0 and total % 86400 == 0

    def _time_range(item) -> str:
        if item.duration_only:
            return ""
        if _is_all_day(item):
            return _("All day")
        return f"{item.begin.strftime('%H:%M')} – {item.end.strftime('%H:%M')}"

    def _clean_title(item) -> str:
        """Calendar event title with the project tag stripped, falling back to description."""
        title = (item.title or "").replace(item.tag or "", "").strip(" -–·:|")
        if not title:
            return (item.description or "").strip()
        return title

    def _clean_notes(item) -> str:
        """Return description only when it adds information beyond the title."""
        desc = (item.description or "").strip()
        if not desc:
            return ""
        title_raw = (item.title or "").strip()
        title_clean = _clean_title(item)
        if desc == title_raw or desc == title_clean:
            return ""
        return desc

    template_env.filters["time_range"] = _time_range
    template_env.filters["clean_title"] = _clean_title
    template_env.filters["clean_notes"] = _clean_notes
    return template_env


def render_timesheet(
    user: User,
    timesheet: Timesheet,
    out_dir,
    document_format: str = "pdf",
    style: str = "anvil",
    only_final: bool = False,
    language: str = "en",
):
    """Render a timesheet using an HTML template.

    Args:
        user: The freelancer / app user.
        timesheet: The timesheet to render.
        out_dir: Output directory. If None, returns the raw HTML string.
        language: Language of labels and dates, a key of ``i18n.SUPPORTED``.
    """
    template_name = "timesheet-anvil"
    template_path = get_template_path(template_name)
    with use_language(language):
        timesheet_template = timesheet_template_env(template_name, language).get_template("timesheet.html")
        html = timesheet_template.render(user=user, timesheet=timesheet, style=style, lang=language)
    # output
    if out_dir is None:
        return html
    else:
        # write invoice html
        prefix = timesheet.prefix
        timesheet_dir = Path(out_dir) / Path(prefix)
        timesheet_dir.mkdir(parents=True, exist_ok=True)
        timesheet_path = timesheet_dir / Path(f"{prefix}.html")
        with open(timesheet_path, "w", encoding="utf-8") as timesheet_file:
            timesheet_file.write(html)
        # copy stylsheets
        if style:
            stylesheets = []
            stylesheet_folders = []
            if style == "anvil":
                stylesheets = ["timesheet.css"]
                stylesheet_folders = [
                    "web",
                ]
            for stylesheet_path in stylesheets:
                stylesheet_path = template_path / stylesheet_path
                shutil.copy(stylesheet_path, timesheet_dir)
            for stylesheet_folder_path in stylesheet_folders:
                full_stylesheet_folder_path = template_path / stylesheet_folder_path
                shutil.copytree(
                    full_stylesheet_folder_path,
                    timesheet_dir / stylesheet_folder_path,
                    dirs_exist_ok=True,
                )
        if document_format == "pdf":
            css_paths = [path for path in glob.glob(f"{timesheet_dir}/**/*.css", recursive=True)]
            convert_html_to_pdf(
                in_path=str(timesheet_path),
                css_paths=css_paths,
                out_path=timesheet_dir / Path(f"{prefix}.pdf"),
            )
        if only_final:
            final_output_path = out_dir / Path(f"{prefix}.{document_format}")
            if document_format == "pdf":
                shutil.move(timesheet_dir / Path(f"{prefix}.pdf"), final_output_path)
            else:
                shutil.move(timesheet_dir / Path(f"{prefix}.html"), final_output_path)
            shutil.rmtree(timesheet_dir)
    # finally set the rendered flag
    timesheet.rendered = True
