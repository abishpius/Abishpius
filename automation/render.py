"""Turn untrusted article Markdown into sanitized HTML."""
from __future__ import annotations

import html
import re

import markdown
import nh3
from latex2mathml.converter import convert as latex_to_mathml
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

from .validation import CITATION, DIAGRAM, split_fences

TAGS = {"p", "h2", "h3", "h4", "ul", "ol", "li", "strong", "em", "code", "pre", "blockquote", "a", "table", "thead",
        "tbody", "tr", "th", "td", "hr", "br", "sup", "sub", "del"}
ATTRIBUTES = {"a": {"href", "title"}, "h2": {"id"}, "h3": {"id"}, "h4": {"id"}, "th": {"align"}, "td": {"align"},
              "ol": {"start"}}
MATH_TAGS = {"math", "mrow", "mi", "mn", "mo", "ms", "mtext", "mspace", "mfrac", "msqrt", "mroot", "msub", "msup", "msubsup",
             "munder", "mover", "munderover", "mtable", "mtr", "mtd", "mstyle", "mpadded", "mphantom", "menclose"}
MATH_ATTRIBUTES = {"xmlns", "display", "stretchy", "fence", "form", "separator", "accent", "mathvariant", "minsize", "maxsize",
                   "lspace", "rspace", "linethickness", "width", "columnalign", "displaystyle", "scriptlevel", "movablelimits"}
# Backtick spans are matched first so that math inside inline code stays untouched.
MATH = re.compile(r"(`+[^`]*`+)|\$\$(.+?)\$\$|\\\((.+?)\\\)", re.S)


def sanitize(content: str) -> str:
    return nh3.clean(content, tags=TAGS, attributes=ATTRIBUTES, url_schemes={"http", "https", "mailto"},
                     link_rel="noopener noreferrer", set_tag_attribute_values={"a": {"target": "_blank"}})


def code_block(info: str, code: str) -> str:
    words = info.split()
    language = words[0] if words else "text"
    if language == "output":
        return f'<div class="code-output"><span>Output</span><pre tabindex="0"><code>{html.escape(code.rstrip())}</code></pre></div>'
    try:
        lexer = get_lexer_by_name(language)
    except ClassNotFound:
        lexer = get_lexer_by_name("text")
    body = highlight(code.rstrip("\n"), lexer, HtmlFormatter(nowrap=True))
    note = ""
    if language in ("python", "py"):
        note = "Executed during review" if "executed" in words else "Syntax checked, not executed"
    note_html = f'<span class="code-note">{note}</span>' if note else ""
    return (f'<div class="code-block"><div class="code-head"><span>{html.escape(language)}</span>{note_html}'
            f'<button type="button" class="copy-code">Copy</button></div>'
            f'<pre tabindex="0"><code>{body}</code></pre></div>')


def math(source: str, display: bool) -> str:
    try:
        converted = latex_to_mathml(source.strip(), display="block" if display else "inline")
    except Exception:  # the converter raises many types; show the source instead of failing
        return f"<code>{html.escape(source.strip())}</code>"
    # The converter does not escape HTML inside \\text{}, so its output is sanitized as well.
    return nh3.clean(converted, tags=MATH_TAGS, attributes={"*": MATH_ATTRIBUTES}, link_rel=None)


def render_markdown(body: str, diagram_html: str = "") -> tuple[str, list[dict]]:
    """Return (html, table of contents). Everything model-written passes through the sanitizer;
    only markup produced here (code, math, diagrams) is inserted afterwards."""
    held: list[str] = []
    while (mark := f"zq{len(held)}hold") in body:  # never collide with article text
        held.append("")

    def hold(content: str) -> str:
        held.append(content)
        return f"zq{len(held) - 1}hold"

    parts = []
    for kind, info, text in split_fences(body):
        if kind == "code":
            parts.append(f"\n\n{hold(code_block(info, text))}\n\n")
            continue

        def swap(match: re.Match) -> str:
            if match.group(1):
                return match.group(1)
            if match.group(2):
                return f"\n\n{hold(math(match.group(2), True))}\n\n"
            return hold(math(match.group(3), False))

        text = MATH.sub(swap, text)
        parts.append(text.replace(DIAGRAM, f"\n\n{hold(diagram_html)}\n\n"))

    converter = markdown.Markdown(extensions=["tables", "sane_lists", "toc"],
                                  extension_configs={"toc": {"slugify": lambda v, s: "section-" + (
                                      re.sub(r"[^a-z0-9]+", "-", v.lower()).strip("-") or "part")}})
    # Raw HTML in the Markdown is shown as text rather than interpreted.
    converter.preprocessors.deregister("html_block")
    converter.inlinePatterns.deregister("html")
    content = sanitize(converter.convert("".join(parts)))
    content = CITATION.sub(lambda m: '<sup class="cite">' + "".join(
        f'<a href="#ref-{n}" aria-label="Reference {n}">[{n}]</a>' for n in re.findall(r"S(\d+)", m.group(1))) + "</sup>", content)
    content = content.replace("<table>", '<div class="table-wrap" tabindex="0"><table>').replace("</table>", "</table></div>")
    content = re.sub(r"<p>\s*zq(\d+)hold\s*</p>", lambda m: held[int(m.group(1))], content)
    content = re.sub(r"zq(\d+)hold", lambda m: held[int(m.group(1))], content)
    toc = [{"id": h["id"], "name": re.sub(r"\s*\[S\d+[^\]]*\]|zq\d+hold", "", html.unescape(h["name"]))}
           for h in converter.toc_tokens if h["level"] == 2]
    return content, toc
