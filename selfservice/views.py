"""Small autoescaping template renderer; no runtime template evaluation or dependencies."""
import html
import re
from pathlib import Path
from string import Template
from .i18n import translate

ROOT = Path(__file__).parent / "templates"


class Markup(str):
    """Trusted output of project-owned templates only; never user or API input."""


def render(template_name, locale, **values):
    template = (ROOT / (template_name + ".html")).read_text(encoding="utf-8")
    for key in re.findall(r"\$\{t_([a-z0-9_]+)\}", template):
        values["t_" + key] = translate(locale, key)
    escaped = {key: str(value) if isinstance(value, Markup) else html.escape(str(value), quote=True)
               for key, value in values.items()}
    return Markup(Template(template).substitute(escaped))


def join(parts):
    return Markup("".join(parts))
