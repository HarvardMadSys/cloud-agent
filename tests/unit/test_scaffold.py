"""Scaffold smoke tests.

These assert that the control plane, the host agent, the shared package both
images ship, and the migrations never import gateway code. Rule 5 in AGENTS.md
is easy to violate by pasting a moved file that still references ``serving.*``;
this catches it in CI rather than at deploy time.
"""

from __future__ import annotations

import ast
import re
import unicodedata
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PACKAGE_ROOTS = (
    _REPO_ROOT / "apps" / "backend" / "cloud_agent",
    _REPO_ROOT / "apps" / "backend" / "cloud_agent_host",
    # Shipped in both images, so a gateway import here reaches the control
    # plane and every host alike.
    _REPO_ROOT / "apps" / "backend" / "cloud_agent_shared",
    _REPO_ROOT / "apps" / "backend" / "migrations",
)

# Matches `import serving...` and `from serving... import ...`, which would mean
# a moved file still reaches into the HybridInference gateway package.
_GATEWAY_IMPORT = re.compile(r"^\s*(?:from|import)\s+serving\b", re.MULTILINE)


def test_no_gateway_imports() -> None:
    sources = [path for root in _PACKAGE_ROOTS for path in root.rglob("*.py")]
    # The roots have moved once already (the src-layout flatten). Empty means
    # they are wrong again — and a guard that scans nothing passes forever.
    assert sources, f"no sources under {_PACKAGE_ROOTS}; update _PACKAGE_ROOTS"
    # Root by root as well: one stale root beside valid ones scans nothing too.
    empty = [
        str(root.relative_to(_REPO_ROOT)) for root in _PACKAGE_ROOTS if not any(root.rglob("*.py"))
    ]
    assert not empty, f"no sources under {empty}; update _PACKAGE_ROOTS"
    offenders = [
        path.relative_to(_REPO_ROOT)
        for path in sources
        if _GATEWAY_IMPORT.search(path.read_text(encoding="utf-8"))
    ]
    assert not offenders, (
        f"gateway imports found in {offenders}; the gateway is reachable over HTTP only "
        "(AGENTS.md rule 5)"
    )


# The gateway's signing roots, by name. This service must never hold either:
# control tokens are signed with AGENT_CONTROL_TOKEN_SECRET, and inference is
# authorized by grants the gateway mints and verifies.
_GATEWAY_SECRETS = ("API_KEY_SECRET", "JWT_SECRET_KEY")


def _names_and_executable_strings(tree: ast.AST) -> tuple[set[str], list[str]]:
    """Every name and attribute, and every string literal that is not a docstring.

    Docstrings are excluded because they legitimately *explain* what this
    service no longer uses, and losing that explanation would cost more than
    the guard is worth. Comments never appear in the AST at all, which is the
    right outcome for the same reason: neither can be a use.

    One walk of the tree: this reads every Python file in the repository.
    """
    names: set[str] = set()
    docstrings: set[str | None] = set()
    strings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            strings.append(node.value)
        elif isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            docstrings.add(ast.get_docstring(node, clean=False))
    return names, [text for text in strings if text not in docstrings]


#: An escape that can put a character into a string that its source does not
#: spell there: by its code or name, or a line break the string leaves out.
_ESCAPE = re.compile(r"\\[xuUN0-7\r\n]")


def _may_name(text: str, secret: str) -> bool:
    """Whether a name or string in the Python source ``text`` could hold ``secret``.

    Parsing every file takes seconds, and nearly none can. One that can either
    spells the secret whole, once its characters are normalized as Python does
    an identifier's; or escapes a character; or joins it from literals side by
    side. The first of those ends in a beginning of the secret and a quote, and
    the last starts with a quote and the rest of it.
    """
    if secret in text or _ESCAPE.search(text):
        return True
    if not text.isascii() and secret in unicodedata.normalize("NFKC", text):
        return True
    cuts = range(1, len(secret))
    return any(secret[:cut] + quote in text for cut in cuts for quote in "\"'") and any(
        quote + secret[cut:] in text for cut in cuts for quote in "\"'"
    )


@pytest.mark.parametrize(
    "source",
    [
        "API_KEY_SECRET",
        "settings.API_KEY_SECRET",
        "x = 'the API_KEY_SECRET here'",
        "x = 'the API_KEY' '_SECRET here'",
        'x = (\'API_\' # one\n"KEY" """_SEC""" r\'RET\')',
        "x = 'A' 'P' 'I_KEY_SECRE' 'T'",
        "x = f'{y}API_KEY_' f'SECRET{y}'",
        "x = 'API_KEY\\x5fSECRET'",
        "x = 'API_KEY\\137SECRET'",
        "x = 'API_KEY\\N{LOW LINE}SECRET'",
        "x = 'API_KEY_\\\nSECRET'",
        "x.\uff21PI_KEY_SECRET",
    ],
)
def test_no_way_to_write_a_secret_escapes_the_check(source: str) -> None:
    secret = _GATEWAY_SECRETS[0]
    names, literals = _names_and_executable_strings(ast.parse(source))
    assert secret in names or any(secret in text for text in literals)
    assert _may_name(source, secret)


def test_no_source_file_reads_a_gateway_signing_secret() -> None:
    """AGENTS.md rule 4, enforced rather than asserted in prose.

    A reference creeping back in — via a later move, a copied fixture — is
    exactly the coupling the split exists to remove.
    """
    offenders: list[str] = []
    for root in (*_PACKAGE_ROOTS, _REPO_ROOT / "tests"):
        for path in root.rglob("*.py"):
            if path.name == Path(__file__).name:
                continue
            text = path.read_text(encoding="utf-8")
            possible = [secret for secret in _GATEWAY_SECRETS if _may_name(text, secret)]
            if not possible:
                continue
            names, literals = _names_and_executable_strings(ast.parse(text))
            for secret in possible:
                if secret in names or any(secret in literal for literal in literals):
                    offenders.append(f"{path.relative_to(_REPO_ROOT)} -> {secret}")
    assert not offenders, f"gateway signing secret used in {offenders}"


def test_no_deployment_file_sets_a_gateway_signing_secret() -> None:
    """The same rule, on the files that actually configure a machine.

    Python was only ever half of it. A compose file, a Dockerfile or an env
    example is where this rule is most easily broken — by someone debugging at
    2am who has both repositories open — and a gateway signing secret present
    on this side would let the control plane mint gateway credentials for
    itself, which is precisely the coupling the split removes.

    Assignments only. These files are also where the rule gets *explained*, and
    a prohibition that cannot name what it prohibits is not much of one.

    Lives here, beside the Python check, so ``_GATEWAY_SECRETS`` has exactly
    one definition in the repository. A second copy in a deploy-specific test
    would be a list that can drift from the one the guard enforces — and would
    itself trip the check above.
    """
    assignment = re.compile(
        rf"^[^#\n]*\b(?:{'|'.join(_GATEWAY_SECRETS)})\s*[:=]",
        re.MULTILINE,
    )
    offenders: list[str] = []
    for path in (_REPO_ROOT / "deploy").rglob("*"):
        if not path.is_file() or path.suffix not in {".yml", ".yaml", ".sh", ".env", ""}:
            continue
        if path.name.startswith("Dockerfile") or path.suffix in {".yml", ".yaml", ".sh", ".env"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            if assignment.search(text):
                offenders.append(str(path.relative_to(_REPO_ROOT)))
    assert not offenders, (
        f"a deployment file sets a gateway signing secret: {offenders}. "
        "The gateway's keys stay with the gateway (AGENTS.md rule 4)."
    )
