"""Sphinx configuration for the Cloud Agent developer documentation.

No page uses autodoc, so nothing here imports the application, and a build makes
no network requests.

Pages link to repository files outside the site; the build rewrites those links
to GitHub. Some root-level guides are shown through `{include}` wrappers, and
links to them go to their site page. A link to a path that does not exist is
still a build error.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from docutils import nodes
from sphinx import addnodes
from sphinx.errors import ExtensionError
from sphinx.search.zh import SearchChinese
from sphinx.transforms import i18n as _sphinx_i18n
from sphinx.util import logging

project = "HybridInference Cloud Agent"
copyright = "2026, The HybridInference contributors"
author = "The HybridInference contributors"

REPOSITORY_URL = "https://github.com/HarvardMadSys/cloud-agent"
# The branch the published site is built from.
REPOSITORY_BRANCH = "dev"

# -- General configuration ---------------------------------------------------

extensions = [
    "myst_parser",
]

myst_enable_extensions = [
    "colon_fence",
    "deflist",
    "tasklist",
]

# Anchors for h1-h4 headings, so GitHub-style in-page links resolve.
myst_heading_anchors = 4

exclude_patterns = ["_build", "_search"]
templates_path = ["_templates"]

# -- Translations ------------------------------------------------------------
# Sphinx's gettext workflow; see translations.md. A changed English paragraph is
# a new `msgid`, so it falls back to English instead of showing a translation
# that no longer matches.
language = os.environ.get("DOCS_LANGUAGE", "en").strip() or "en"
locale_dirs = ["locale"]

# One catalog per page, not per directory.
gettext_compact = False

# Languages the published site offers, as `code:endonym` pairs in switcher
# order. The first is published at the site root, every other under its code.
# The list is here because the hosting project's one `sphinx-build` command line
# is not in this repository. `DOCS_LANGUAGES="en:English"` builds the root
# language alone.
_languages = []
for _entry in os.environ.get("DOCS_LANGUAGES", "en:English,zh_CN:简体中文").split(","):
    _code, _, _label = _entry.strip().partition(":")
    # A code reaches an href, so accept only the shape a locale code has.
    if _code.replace("_", "").isalnum() and _label.strip():
        _languages.append({"code": _code, "label": _label.strip()})
if len(_languages) < 2:
    # One language needs no switcher.
    _languages = []
_root_language = _languages[0]["code"] if _languages else language

# Sphinx copies each original link's attributes onto the translated link with
# the same target, and MyST keeps the anchor apart in `reftargetid`, so two
# links to different headings of one page would both get the last anchor. Keep
# the translation's own.
_sphinx_i18n.EXCLUDED_PENDING_XREF_ATTRIBUTES = (
    *_sphinx_i18n.EXCLUDED_PENDING_XREF_ATTRIBUTES,
    "reftargetid",
)

# Mermaid and dotenv blocks have no Pygments lexer.
suppress_warnings = ["misc.highlighting_failure"]

source_suffix = {
    ".md": "markdown",
}

# -- Options for HTML output -------------------------------------------------

html_theme = "sphinx_rtd_theme"
html_static_path = ["_static"]
html_css_files = ["custom.css"]
# The browser tab's suffix, per language, because config values are not in the
# gettext catalogs. `_localize_html_title` picks it once `-D language=...`
# applies.
html_title = "Cloud Agent documentation"
_HTML_TITLES = {"zh_CN": "Cloud Agent 文档"}

# The words before the footer's credit (_templates/footer.html), picked by
# `_localize_credit`.
_CREDIT_LEADS = {"en": "Built at", "zh_CN": "诞生于"}

html_context = {
    "doc_languages": _languages,
    "doc_root_language": _root_language,
    "doc_credit_lead": _CREDIT_LEADS["en"],
}

html_theme_options = {
    "navigation_depth": 4,
    "collapse_navigation": False,
    "sticky_navigation": True,
    "includehidden": True,
    "titles_only": False,
    # Harvard crimson, the web app's accent.
    "style_nav_header_background": "#A51C30",
}

# -- Repository files shown or linked from the site -------------------------

_SOURCE_DIR = Path(__file__).resolve().parent
_REPOSITORY_ROOT = _SOURCE_DIR.parent.parent

# Pages that `{include}` a Markdown file kept elsewhere in the repository. Links
# inside it are resolved from that file's directory.
INCLUDED_PAGES = {
    "configuration": "ENVIRONMENT.md",
    "local-stack": "deploy/local/README.md",
    "releases": "deploy/release/README.md",
    "security": "SECURITY.md",
    "contributing": "CONTRIBUTING.md",
}
_PAGE_FOR_SOURCE = {
    (_REPOSITORY_ROOT / source).resolve(): page for page, source in INCLUDED_PAGES.items()
}


def _repository_url(path: Path, anchor: str) -> str:
    relative = path.relative_to(_REPOSITORY_ROOT).as_posix()
    kind = "tree" if path.is_dir() else "blob"
    url = f"{REPOSITORY_URL}/{kind}/{REPOSITORY_BRANCH}/{relative}"
    return f"{url}#{anchor}" if anchor else url


def _classify(path: Path) -> tuple[str, str | Path] | None:
    """Say whether a linked repository path is a site page or a repository file.

    ``None`` is a path Sphinx should resolve and check itself, one that does not
    exist included.
    """
    path = path.resolve()
    if not path.is_relative_to(_REPOSITORY_ROOT) or not path.exists():
        return None
    if path in _PAGE_FOR_SOURCE:
        return "page", _PAGE_FOR_SOURCE[path]
    if path.is_relative_to(_SOURCE_DIR):
        if path.suffix == ".md" and path.parent == _SOURCE_DIR:
            return "page", path.stem
        return None
    return "repository", path


def _linked_path(node, base: Path) -> tuple[Path, str] | None:
    """Return the repository path and anchor a MyST link names."""
    if node.get("refdomain") == "doc":
        # A page inside the site is a plain docname; one outside it is an
        # absolute path without its suffix.
        target = Path(node.get("reftarget", ""))
        if not target.is_absolute():
            return None
        return target.with_name(target.name + ".md"), node.get("reftargetid") or ""
    path, _, anchor = node.get("reftarget", "").partition("#")
    return (base / path, anchor) if path else None


def _rewrite_repository_links(app, doctree):
    """Point links at site pages or, for other repository files, at GitHub."""
    docname = app.env.docname
    if docname in INCLUDED_PAGES:
        base = (_REPOSITORY_ROOT / INCLUDED_PAGES[docname]).parent
    else:
        base = Path(app.env.doc2path(docname)).parent

    links = [
        node for node in doctree.findall(addnodes.pending_xref) if node.get("reftype") == "myst"
    ]
    for node in links + list(doctree.findall(addnodes.download_reference)):
        if isinstance(node, addnodes.download_reference):
            target = node.get("reftarget", "")
            linked = (base / target, "") if target else None
        else:
            linked = _linked_path(node, base)
        classified = _classify(linked[0]) if linked else None
        if classified is None:
            continue
        kind, value = classified
        anchor = linked[1]
        if kind == "page":
            uri = app.builder.get_relative_uri(docname, value)
            reference = nodes.reference(
                "", "", refuri=f"{uri}#{anchor}" if anchor else uri, internal=True
            )
            if anchor:
                # Checked once every page has been read; see _check_anchors.
                reference[_ANCHOR_CHECK] = f"{value}#{anchor}"
        else:
            reference = nodes.reference(
                "", "", refuri=_repository_url(value, anchor), internal=False
            )
        reference += node.children
        node.replace_self(reference)


_ANCHOR_CHECK = "cloud_agent_anchor"


def _check_anchors(app, doctree, docname):
    """Fail the build for a rewritten link to a heading that does not exist.

    MyST checks only the links it resolves itself.
    """
    for node in doctree.findall(nodes.reference):
        target = node.get(_ANCHOR_CHECK)
        if not target:
            continue
        page, _, anchor = target.partition("#")
        if anchor not in app.env.metadata.get(page, {}).get("myst_slugs", {}):
            logging.getLogger(__name__).warning(
                "local id not found in doc %r: %r",
                page,
                anchor,
                location=node,
                type="myst",
                subtype="xref_missing",
            )


# Set in the child processes below, so a nested build does not nest again.
_NESTED_ENV = "DOCS_NESTED_BUILD"


def _build_nested_languages(app, exception):
    """Build every non-root language into ``<outdir>/<code>/``.

    Sphinx builds one language per invocation, and the published site gets only
    one. The children inherit ``-W``, and their doctrees go to a temporary
    directory.
    """
    if exception is not None or os.environ.get(_NESTED_ENV) == "1":
        return
    # A `-D language=zh_CN` build is a translator's, or the child below.
    if app.builder.name != "html" or app.config.language != _root_language:
        return
    nested = [entry["code"] for entry in _languages if entry["code"] != _root_language]
    if not nested:
        return

    env = {**os.environ, _NESTED_ENV: "1"}
    scratch = tempfile.mkdtemp(prefix="sphinx-i18n-")
    try:
        for code in nested:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "sphinx",
                    "-b",
                    "html",
                    str(app.srcdir),
                    os.path.join(str(app.outdir), code),
                    "-d",
                    os.path.join(scratch, code),
                    "-D",
                    f"language={code}",
                    "-W",
                    "--keep-going",
                    "-q",
                ],
                env=env,
                check=True,
            )
            print(f"  translated site: {os.path.join(str(app.outdir), code)}")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _require_chinese_segmenter(app):
    """Refuse to build a Chinese site whose search cannot find Chinese words.

    Without jieba, Sphinx indexes only the Latin-script words and still
    succeeds.
    """
    if app.builder.name != "html" or not app.config.language.lower().startswith("zh"):
        return
    try:
        import jieba
    except ImportError as error:
        raise ExtensionError(
            f"building the {app.config.language} docs needs jieba for the search index: "
            "install the `dev` dependency group (`uv sync --only-group dev`) or `pip install jieba`"
        ) from error
    jieba.setLogLevel(60)


class _SearchChinese(SearchChinese):
    """Sphinx's Chinese search, with a query splitter that segments Han text.

    The browser has no segmenter, so the query is split against the index's own
    words (`_search/zh_split_query.js`).
    """

    js_splitter_code = (_SOURCE_DIR / "_search" / "zh_split_query.js").read_text(encoding="utf-8")

    # Sphinx 9.1 would bind `ChineseStemmer`, which nothing defines, and the
    # search page would throw. Name the class that english-stemmer.js defines.
    language_name = "English"


# Cloudflare Pages serves the nearest `404.html` at the requested URL, so the
# page needs a base URL for its relative links: its own tree's root, which
# assumes the site is at the domain root.
NOT_FOUND_PAGE = "404"


def _not_found_base(app, pagename, templatename, context, doctree):
    if pagename != NOT_FOUND_PAGE:
        return
    language = app.config.language.replace("-", "_")
    nested = bool(_languages) and language.lower() != _root_language.lower()
    context["page_base_url"] = f"/{language}/" if nested else "/"


def _localize_html_title(app, config):
    config.html_title = _HTML_TITLES.get(config.language, config.html_title)


def _localize_credit(app, config):
    lead = _CREDIT_LEADS.get(config.language, _CREDIT_LEADS["en"])
    config.html_context["doc_credit_lead"] = lead


def setup(app):
    """Register the repository-link rewrite, its anchor check and translations."""
    app.connect("config-inited", _localize_html_title)
    app.connect("config-inited", _localize_credit)
    app.add_search_language(_SearchChinese)
    app.connect("builder-inited", _require_chinese_segmenter)
    app.connect("html-page-context", _not_found_base)
    # Before the download collector, or repository files become downloads.
    app.connect("doctree-read", _rewrite_repository_links, priority=400)
    app.connect("doctree-resolved", _check_anchors)
    app.connect("build-finished", _build_nested_languages)
    return {"parallel_read_safe": True, "parallel_write_safe": True}
