"""Minimal, XSS-safe Markdown-to-HTML renderer for the living User Guide."""

from __future__ import annotations

import html
import re
from pathlib import Path

_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_CODE_INLINE_RE = re.compile(r"`([^`]+)`")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")
_ORDERED_RE = re.compile(r"^\d+\.\s+(.*)$")


def _safe_href(raw_url: str) -> str | None:
    url = raw_url.strip()
    if url.startswith(("/", "#", "http://", "https://")):
        return html.escape(url, quote=True)
    return None


def _render_inline(text: str) -> str:
    # Escape all raw HTML first so untrusted characters can never inject markup
    escaped = html.escape(text, quote=False)

    # Protect inline code spans before bold/italic replacements
    code_tokens: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        code_tokens.append(f"<code>{match.group(1)}</code>")
        return f"\x00CODE{len(code_tokens) - 1}\x00"

    escaped = _CODE_INLINE_RE.sub(_stash_code, escaped)

    def _replace_link(match: re.Match[str]) -> str:
        label = match.group(1)
        href = _safe_href(html.unescape(match.group(2)))
        if href is None:
            return label
        target = ' target="_blank" rel="noopener noreferrer"' if href.startswith(("http://", "https://")) else ""
        return f'<a href="{href}"{target}>{label}</a>'

    escaped = _LINK_RE.sub(_replace_link, escaped)
    escaped = _BOLD_RE.sub(r"<strong>\1</strong>", escaped)
    escaped = _ITALIC_RE.sub(r"<em>\1</em>", escaped)

    for idx, snippet in enumerate(code_tokens):
        escaped = escaped.replace(f"\x00CODE{idx}\x00", snippet)
    return escaped


def _slugify(heading: str) -> str:
    clean = re.sub(r"^\d+\.\s+", "", heading.strip())
    s = re.sub(r"[^a-z0-9\s-]", "", clean.lower()).strip()
    return re.sub(r"[\s-]+", "-", s)


def render_markdown_safe(md_text: str) -> str:
    """Convert common Markdown elements to clean, escaped HTML."""
    lines = md_text.splitlines()
    out: list[str] = []
    i = 0
    in_code = False
    code_buf: list[str] = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("```"):
            if in_code:
                out.append("<pre><code>" + html.escape("\n".join(code_buf)) + "</code></pre>")
                code_buf = []
                in_code = False
            else:
                in_code = True
            i += 1
            continue

        if in_code:
            code_buf.append(line)
            i += 1
            continue

        if not stripped:
            i += 1
            continue

        if stripped == "---":
            out.append("<hr />")
            i += 1
            continue

        # Headings
        if stripped.startswith("### "):
            txt = stripped[4:]
            out.append(f'<h3 id="{_slugify(txt)}">{_render_inline(txt)}</h3>')
            i += 1
            continue
        if stripped.startswith("## "):
            txt = stripped[3:]
            out.append(f'<h2 id="{_slugify(txt)}">{_render_inline(txt)}</h2>')
            i += 1
            continue
        if stripped.startswith("# "):
            txt = stripped[2:]
            out.append(f'<h1 id="{_slugify(txt)}">{_render_inline(txt)}</h1>')
            i += 1
            continue

        # Blockquote
        if stripped.startswith("> "):
            quote_lines = []
            while i < len(lines) and lines[i].strip().startswith("> "):
                quote_lines.append(lines[i].strip()[2:])
                i += 1
            out.append(f"<blockquote>{_render_inline(' '.join(quote_lines))}</blockquote>")
            continue

        # Table (| a | b |)
        if stripped.startswith("|") and i + 1 < len(lines) and lines[i + 1].strip().startswith("|") and "---" in lines[i + 1]:
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            thead = "<thead><tr>" + "".join(f"<th>{_render_inline(h)}</th>" for h in headers) + "</tr></thead>"
            tbody_rows = [
                "<tr>" + "".join(f"<td>{_render_inline(c)}</td>" for c in r) + "</tr>"
                for r in rows
            ]
            out.append(f'<div class="table-wrap"><table>{thead}<tbody>{"".join(tbody_rows)}</tbody></table></div>')
            continue

        # Unordered list
        if stripped.startswith("- ") or stripped.startswith("* "):
            items = []
            while i < len(lines) and lines[i].strip().startswith(("- ", "* ")):
                items.append(f"<li>{_render_inline(lines[i].strip()[2:])}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue

        # Ordered list
        om = _ORDERED_RE.match(stripped)
        if om:
            items = []
            while i < len(lines):
                m = _ORDERED_RE.match(lines[i].strip())
                if not m:
                    break
                items.append(f"<li>{_render_inline(m.group(1))}</li>")
                i += 1
            out.append("<ol>" + "".join(items) + "</ol>")
            continue

        # Paragraph
        para_lines = []
        while i < len(lines):
            nxt = lines[i].strip()
            if (
                not nxt
                or nxt.startswith(("#", "> ", "- ", "* ", "```", "|"))
                or nxt == "---"
                or _ORDERED_RE.match(nxt)
            ):
                break
            para_lines.append(nxt)
            i += 1
        out.append(f"<p>{_render_inline(' '.join(para_lines))}</p>")

    if in_code and code_buf:
        out.append("<pre><code>" + html.escape("\n".join(code_buf)) + "</code></pre>")

    return "\n".join(out)


def load_user_guide_html(guide_path: Path) -> str:
    if not guide_path.exists():
        return "<p>User guide file <code>docs/USER_GUIDE.md</code> was not found.</p>"
    return render_markdown_safe(guide_path.read_text(encoding="utf-8"))
