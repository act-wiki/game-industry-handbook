#!/usr/bin/env python3
"""Static site self-check script using Python standard library only."""

from html.parser import HTMLParser
from pathlib import Path
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
SITE_BASE = "/game-industry-handbook"  # GitHub Pages 项目页路径；404 用绝对路径引用资源
VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


class PageParser(HTMLParser):
    """Collect structural signals from a single HTML document."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[tuple[str, list[str]]] = []
        self.nav_sections: list[str] = []
        self.main_sections: list[str] = []
        self.links: list[str] = []
        self.has_sources = False
        self.h1_count = 0
        self.errors: list[str] = []
        self._style_chunks: list[str] = []
        self._in_style = False
        self._in_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = attr_map.get("class", "").split()

        if tag_l == "script" and "src" in attr_map:
            self.errors.append(f"external <script src={attr_map['src']!r}>")
        if tag_l == "link":
            rel_tokens = attr_map.get("rel", "").lower().split()
            if "stylesheet" in rel_tokens:
                self.errors.append(f"external <link rel='stylesheet' href={attr_map.get('href', '')!r}>")
        if tag_l == "img" and attr_map.get("src", "").strip().lower().startswith("http"):
            self.errors.append(f"external <img src={attr_map['src']!r}>")

        if tag_l == "a" and "href" in attr_map:
            self.links.append(attr_map["href"])

        if tag_l == "h1":
            self.h1_count += 1

        if "sources" in classes:
            self.has_sources = True

        in_rail = any(t == "aside" and "rail" in c for t, c in self.stack)
        in_nav = any(t == "nav" for t, _ in self.stack)
        in_main = any(t == "main" for t, _ in self.stack)

        if tag_l == "a" and in_rail and in_nav and "data-section" in attr_map:
            self.nav_sections.append(attr_map["data-section"])

        if in_main and "content-section" in classes:
            sec_id = attr_map.get("id", "")
            if not sec_id:
                self.errors.append(f"<{tag_l} class='content-section'> missing id")
            else:
                self.main_sections.append(sec_id)

        if tag_l == "style":
            self._in_style = True
        elif tag_l == "script":
            self._in_script = True

        if tag_l not in VOID_TAGS:
            self.stack.append((tag_l, classes))

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "style":
            self._in_style = False
        elif tag_l == "script":
            self._in_script = False

        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag_l:
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self._style_chunks.append(data)

    @property
    def css_text(self) -> str:
        return "\n".join(self._style_chunks)


def check_links(page_path: Path, raw: str) -> list[str]:
    """Every site-relative href must resolve to an existing file or directory."""
    errors: list[str] = []
    for href in re.findall(r'href="([^"]+)"', raw):
        if href.startswith(("http://", "https://", "mailto:", "#", "//")):
            continue
        target = href.split("#")[0].split("?")[0]
        if not target:
            continue
        if target.startswith("/"):
            if not (target == SITE_BASE or target.startswith(SITE_BASE + "/")):
                errors.append(f"absolute link outside site base: {href}")
                continue
            target = target[len(SITE_BASE) :] or "/"
            resolved = (ROOT / target.lstrip("/")).resolve()
        else:
            resolved = (page_path.parent / target).resolve()
        if target.endswith("/") or resolved.is_dir():
            resolved = resolved / "index.html"
        if not resolved.exists():
            errors.append(f"broken link: {href}")
    return errors


def check_page(path: Path, is_article: bool) -> tuple[PageParser, list[str]]:
    raw = path.read_text(encoding="utf-8")
    parser = PageParser()
    parser.feed(raw)
    parser.close()

    errors = list(parser.errors)

    if parser.h1_count != 1:
        errors.append(f"expected exactly one <h1>, found {parser.h1_count}")

    for number, body in enumerate(re.findall(r"(?s)<table>(.*?)</table>", raw), start=1):
        if "<caption>" not in body:
            errors.append(f"table #{number} missing <caption>")

    errors.extend(check_links(path, raw))

    css = parser.css_text
    if re.search(r"@import\b", css, re.I):
        errors.append("CSS contains @import")
    if re.search(r"url\(\s*['\"]?\s*https?:", css, re.I):
        errors.append("CSS contains external url(http...)")

    stripped = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", raw, flags=re.I | re.S)
    m = re.search(r"<(?=\d)[^\s<]{0,12}", stripped)
    if m:
        errors.append(f"unescaped '<' before digit: {m.group(0)!r}")

    if is_article:
        if not parser.nav_sections:
            errors.append("missing .rail nav a[data-section]")
        if not parser.main_sections:
            errors.append("missing <main> .content-section elements")
        if parser.nav_sections != parser.main_sections:
            errors.append(
                f"nav/section mismatch: nav={parser.nav_sections} vs main={parser.main_sections}"
            )
        expected = ["introduction", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12"]
        if parser.main_sections and parser.main_sections != expected[: len(parser.main_sections)]:
            errors.append(f"section ids not sequential from s1: {parser.main_sections}")
        if not parser.has_sources:
            errors.append("missing element with class='sources'")

    return parser, errors


def main() -> int:
    index_path = ROOT / "index.html"
    not_found_path = ROOT / "404.html"
    articles_dir = ROOT / "articles"
    article_dirs = sorted(p for p in articles_dir.iterdir() if p.is_dir()) if articles_dir.exists() else []

    all_errors: list[str] = []

    index_parser, idx_errs = check_page(index_path, is_article=False)
    if idx_errs:
        print(f"FAIL index.html: {'; '.join(idx_errs)}")
        all_errors.extend(idx_errs)
    else:
        print("PASS index.html")

    _, nf_errs = check_page(not_found_path, is_article=False)
    if nf_errs:
        print(f"FAIL 404.html: {'; '.join(nf_errs)}")
        all_errors.extend(nf_errs)
    else:
        print("PASS 404.html")

    index_hrefs = set(index_parser.links)
    for d in article_dirs:
        slug = d.name
        art_path = d / "index.html"
        rel = f"articles/{slug}/index.html"
        if not art_path.exists():
            msg = f"missing {rel}"
            print(f"FAIL {rel}: {msg}")
            all_errors.append(msg)
            continue

        _, art_errs = check_page(art_path, is_article=True)
        expected_href = f"articles/{slug}/"
        if expected_href not in index_hrefs:
            art_errs.append(f"index.html missing href={expected_href!r}")

        if art_errs:
            print(f"FAIL {rel}: {'; '.join(art_errs)}")
            all_errors.extend(art_errs)
        else:
            print(f"PASS {rel}")

    if all_errors:
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
