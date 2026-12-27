# Started as a copy of the author's web-clipping script from another project (2026-12-25).
# This copy is owned by rmsend; the original is left untouched.
"""Clip a web page into an Obsidian-ready Markdown note.

A command-line take on the Obsidian Web Clipper: fetch the page, find the
article in it, and write that as Markdown under the clipper's default
properties (title, source, author, published, created, description, tags).

    python webclip.py https://example.com/some-post
    python webclip.py URL [URL ...] -o ~/Vault/Clippings --download-images
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup, NavigableString, Tag, UnicodeDammit
from markdownify import ATX, MarkdownConverter
from readability import Document
from requests.utils import requote_uri

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/129.0 Safari/537.36"
)
DEFAULT_TAGS = ("clippings",)
LAZY_SRC_ATTRS = ("data-src", "data-lazy-src", "data-original", "data-url", "data-hi-res-src")
LAZY_SRCSET_ATTRS = ("data-srcset", "data-lazy-srcset")
PERMALINK_GLYPHS = {"", "#", "¶", "§", "🔗", "link", "permalink"}
MATH_WRAPPERS = {"katex-display", "katex", "mwe-math-element"}
# Containers that hold the article on common platforms, most specific first.
CONTENT_SELECTORS = (
    "[itemprop=articleBody]", ".mw-parser-output", ".markdown-body", ".entry-content",
    ".post-content", ".article-content", ".article-body", ".post-body", ".story-body",
    "#article-body",
)
# Class or id words that mark page furniture inside an article container.
FURNITURE = re.compile(
    r"(?:^|[\s_-])(?:share|sharing|social|comments?|related|newsletter|subscribe|promo|"
    r"advert(?:isement)?|ads?|sponsor(?:ed)?|sidebar|breadcrumbs?|pagination|cookie|popup|"
    r"modal|navbox|editsection|jump-link|noprint|ambox|byline|author-bio)(?:$|[\s_-])",
    re.I,
)
SPACER_IMG = re.compile(
    r"(?:^|[/_-])(?:spacer|blank|pixel|clear|placeholder|trans(?:parent)?[_-]?1x1|1x1)"
    r"\.(?:gif|png|svg)$", re.I)
# Inline <svg> handling (2026-10-28): markdownify cannot render inline SVG, so
# historically the whole tag was decomposed and every SVG diagram on a page
# was lost. Now a meaningful inline svg is serialized to a standalone .svg
# attachment (like --download-images does for <img>) and the tag is replaced
# by an <img> pointing at it. Filters keep icons, sprite sheets and 1x1
# spacers out: icon word in class/id, aria-hidden (decomposed earlier), a
# width:0/height:0 style (hidden <defs> sprite sheet), or a known size below
# the diagram threshold (icons are 12-24px; diagrams are 100px+).
SVG_ICON_LABEL = re.compile(
    r"(?:^|[\s_-])(?:icon|icons|logo|logos|spinner|loader|chevron|caret|arrow|close|"
    r"x-?mark|menu|hamburger|search|toggle|badge|dot|star|check|copy|external|theme|"
    r"sun|moon|github|twitter|linkedin|social|share|wordmark|logomark)(?:$|[\s_-])", re.I)
SVG_SPRITE_STYLE = re.compile(r"(?:width|height)\s*:\s*0(?:\.0+)?(?:px)?\b", re.I)
SVG_ICON_MAX = 64  # dominant size below this (px attrs, else viewBox units): icon
CODE_LANG_ALIASES = {
    "python3": "python", "py3": "python", "pycon": "python", "shell-session": "shell",
    "console": "shell", "default": "", "none": "", "text": "", "plain": "", "plaintext": "",
}


@dataclass
class Clip:
    url: str
    title: str
    body: str
    authors: list[str] = field(default_factory=list)
    published: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=lambda: list(DEFAULT_TAGS))
    created: str = field(default_factory=lambda: date.today().isoformat())


# --------------------------------------------------------------------------- fetch


def fetch(url: str, session: requests.Session, timeout: float = 30) -> tuple[str, str]:
    """Return (html, final url after redirects)."""
    resp = session.get(url, timeout=timeout)
    resp.raise_for_status()
    ctype = resp.headers.get("content-type", "").lower()
    if ctype and "html" not in ctype and "xml" not in ctype:
        raise ValueError(f"not an HTML page ({ctype.split(';')[0]})")
    # requests falls back to ISO-8859-1 when the header names no charset; let
    # the page's own <meta charset> decide instead.
    if "charset=" in ctype:
        html = resp.text
    else:
        html = UnicodeDammit(resp.content, is_html=True).unicode_markup
    return html, resp.url


def new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return s


# ------------------------------------------------------------------------ metadata


def _meta(soup: BeautifulSoup, *keys: str) -> str:
    """First non-empty <meta> content whose name/property/itemprop is in keys."""
    for key in keys:
        for attr in ("property", "name", "itemprop"):
            tag = soup.find("meta", attrs={attr: re.compile(f"^{re.escape(key)}$", re.I)})
            if tag and tag.get("content", "").strip():
                return tag["content"].strip()
    return ""


def _json_ld(soup: BeautifulSoup) -> list[dict]:
    """Every JSON-LD object on the page, with @graph containers flattened."""
    out: list[dict] = []

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            out.append(node)
            if "@graph" in node:
                walk(node["@graph"])

    for script in soup.find_all("script", type=re.compile("ld\\+json", re.I)):
        try:
            walk(json.loads(script.string or ""))
        except (json.JSONDecodeError, TypeError):
            continue
    return out


def _ld_article(objs: list[dict]) -> dict:
    """The JSON-LD object describing the page's main content, if any."""
    ranked = ("Article", "NewsArticle", "BlogPosting", "TechArticle", "ScholarlyArticle",
              "Report", "WebPage")
    for want in ranked:
        for obj in objs:
            types = obj.get("@type", [])
            types = types if isinstance(types, list) else [types]
            if want in types or any(str(t).endswith(want) for t in types):
                return obj
    return {}


def _ld_names(value) -> list[str]:
    if isinstance(value, list):
        return [n for v in value for n in _ld_names(v)]
    if isinstance(value, dict):
        return _ld_names(value.get("name", ""))
    return [str(value)] if value else []


def _clean_author(name: str) -> str:
    name = re.sub(r"^\s*by\s+", "", name, flags=re.I)
    name = re.sub(r"[\[\]|#^]", "", name)
    return " ".join(name.split())


def _split_authors(names: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for raw in names:
        if raw.startswith(("http://", "https://")):  # article:author is often a profile URL
            continue
        for part in re.split(r",\s*|\s+and\s+|\s*&\s*", raw):
            part = _clean_author(part)
            if part and len(part) < 80:
                seen.setdefault(part, None)
    return list(seen)


def _norm_date(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    m = re.search(r"\d{4}-\d{2}-\d{2}", raw)
    if m:
        return m.group(0)
    try:
        return parsedate_to_datetime(raw).date().isoformat()
    except (TypeError, ValueError):
        pass
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _strip_site_name(title: str, site: str, host: str) -> str:
    """'How X works | Example Blog' -> 'How X works' when the affix names the site."""
    labels = set(host.lower().removeprefix("www.").split(".")[:-1])

    def is_site(part: str) -> bool:
        part = part.strip().lower()
        return bool(part) and (part == site.strip().lower() or part.replace(" ", "") in labels)

    sep = r"\s+[|\-–—·•]\s+"
    parts = re.split(sep, title)
    if len(parts) > 1 and is_site(parts[-1]):
        return re.split(sep + re.escape(parts[-1]) + "$", title)[0].strip()
    if len(parts) > 1 and is_site(parts[0]):
        return re.sub("^" + re.escape(parts[0]) + sep, "", title).strip()
    return title


def extract_metadata(soup: BeautifulSoup, url: str) -> dict:
    ld = _ld_article(_json_ld(soup))
    publisher = ld.get("publisher") if isinstance(ld.get("publisher"), dict) else {}
    site = _meta(soup, "og:site_name", "application-name") or str(publisher.get("name", ""))

    title = (_meta(soup, "og:title", "twitter:title")
             or (ld.get("headline") if isinstance(ld.get("headline"), str) else "")
             or (soup.title.get_text() if soup.title else "")
             or (soup.h1.get_text() if soup.h1 else ""))
    host = urlparse(url).netloc
    title = _strip_site_name(" ".join(title.split()), site, host) or host

    authors = _ld_names(ld.get("author"))
    if not authors:
        authors = [_meta(soup, "author", "article:author", "parsely-author", "sailthru.author",
                         "dc.creator", "citation_author")]
    if not any(authors):
        link = soup.find(attrs={"rel": "author"}) or soup.find(class_=re.compile(r"\bauthor-?name\b"))
        authors = [link.get_text()] if link else []

    published = _norm_date(
        ld.get("datePublished", "")
        or _meta(soup, "article:published_time", "datePublished", "pubdate", "publishdate",
                 "date", "dc.date", "dc.date.issued", "citation_publication_date",
                 "parsely-pub-date", "og:published_time")
    )
    if not published:
        t = soup.find("time", attrs={"datetime": True})
        published = _norm_date(t["datetime"]) if t else ""

    description = _meta(soup, "description", "og:description", "twitter:description")
    if not description and isinstance(ld.get("description"), str):
        description = ld["description"]

    return {
        "title": title,
        "authors": _split_authors([a for a in authors if a]),
        "published": published,
        "description": " ".join(description.split()),
    }


# ------------------------------------------------------------------------- content


class _Stash:
    """Markdown that must reach the output untouched (LaTeX, video embeds).

    The element is swapped for an alphanumeric token, which survives both
    readability's pruning and markdownify's escaping, and is put back at the end.
    """

    def __init__(self):
        self.items: dict[str, str] = {}

    def put(self, soup: BeautifulSoup, el: Tag, markdown: str, block: bool) -> None:
        token = f"WEBCLIPSTASH{len(self.items):04d}X"
        self.items[token] = markdown
        if block:
            p = soup.new_tag("p")
            p.string = token
            el.replace_with(p)
        else:
            el.replace_with(NavigableString(token))

    def restore(self, text: str) -> str:
        for token, md in self.items.items():
            text = text.replace(token, md)
        return text


def _best_srcset(srcset: str) -> str:
    """The highest-resolution candidate in a srcset (URLs may contain commas)."""
    best, best_score, pos = "", -1.0, 0
    while pos < len(srcset):
        m = re.compile(r"[\s,]*(\S+)").match(srcset, pos)
        if not m or not m.group(1):
            break
        url, pos = m.group(1), m.end()
        desc = ""
        if url.endswith(","):
            url = url.rstrip(",")
        else:
            d = re.compile(r"[^,]*").match(srcset, pos)
            desc, pos = d.group(0).strip(), d.end() + 1
        num = re.match(r"([\d.]+)[wxh]$", desc)
        score = float(num.group(1)) if num else 1.0
        if url and score > best_score:
            best, best_score = url, score
    return best


def _absolute(base: str, url: str) -> str:
    url = url.strip()
    if not url or url.startswith(("data:", "mailto:", "tel:", "javascript:", "WEBCLIPSVG")):
        return url  # WEBCLIPSVG tokens resolve to local files in download_images
    return requote_uri(urljoin(base, url))


def _tex_of(math: Tag) -> str:
    ann = math.find("annotation", attrs={"encoding": re.compile("tex", re.I)})
    tex = ann.get_text() if ann else math.get("alttext", "")
    if not tex.strip() and math.get("data-mw"):
        # Wikipedia's Parsoid HTML (2026) keeps the source in a JSON attribute.
        try:
            tex = json.loads(math["data-mw"]).get("body", {}).get("extsrc", "")
        except (ValueError, AttributeError):
            tex = ""
    tex = tex.strip()
    m = re.fullmatch(r"\{\\displaystyle\s*(.*)\}", tex, flags=re.S)  # Wikipedia's wrapper
    return (m.group(1) if m else tex).strip()


def _stash_math(soup: BeautifulSoup, stash: _Stash) -> None:
    # MathJax 2 keeps the source in a script tag beside its rendering.
    for script in soup.find_all("script", type=re.compile(r"^math/tex", re.I)):
        tex = (script.string or "").strip()
        block = "mode=display" in script.get("type", "")
        for prev in script.find_previous_siblings(class_=re.compile(r"^MathJax")):
            prev.decompose()
        stash.put(soup, script, f"$$\n{tex}\n$$" if block else f"${tex}$", block)

    # KaTeX, Wikipedia and MathJax 3 all carry MathML with a TeX annotation or alttext.
    for math in soup.find_all("math"):
        if math.parent is None:  # already removed with an enclosing wrapper
            continue
        tex = _tex_of(math)
        if not tex:
            continue
        wrapper, node = math, math
        for _ in range(6):
            node = node.parent
            if node is None or not isinstance(node, Tag):
                break
            if node.name == "mjx-container" or MATH_WRAPPERS & set(node.get("class", [])):
                wrapper = node
                if "katex-display" in node.get("class", []):
                    break
        parent = wrapper.parent
        alone = (isinstance(parent, Tag) and parent.name in ("dd", "p", "div")
                 and not "".join(t for t in parent.find_all(string=True, recursive=False)).strip()
                 and len(parent.find_all(recursive=False)) == 1)
        block = (math.get("display") == "block"
                 or "mwe-math-element-block" in math.get("class", [])
                 or "katex-display" in wrapper.get("class", [])
                 or wrapper.get("display") == "true"
                 or bool(wrapper.find(class_=re.compile("fallback-image-display")))
                 or alone)
        stash.put(soup, wrapper, f"$$\n{tex}\n$$" if block else f"${tex}$", block)


def _video_embed(src: str) -> str:
    m = re.search(r"(?:youtube(?:-nocookie)?\.com/embed/|youtu\.be/)([\w-]{6,})", src)
    if m:
        return f"![](https://www.youtube.com/watch?v={m.group(1)})"
    m = re.search(r"player\.vimeo\.com/video/(\d+)", src)
    if m:
        return f"[Vimeo video](https://vimeo.com/{m.group(1)})"
    return ""


def _code_language(pre: Tag) -> str:
    for el in (pre, pre.find("code"), pre.parent, pre.parent.parent if pre.parent else None):
        if not isinstance(el, Tag):
            continue
        for attr in ("data-lang", "data-language"):
            if el.get(attr):
                return _alias(el[attr])
        for cls in el.get("class", []):
            m = re.match(r"^(?:language|lang|highlight-source|highlight-text|highlight)-([\w+#.-]+)$",
                         cls)
            if m:
                return _alias(m.group(1))
    m = re.search(r"brush:\s*([\w+#-]+)", " ".join(pre.get("class", [])))
    return _alias(m.group(1)) if m else ""


def _alias(lang: str) -> str:
    lang = lang.strip().lower()
    return CODE_LANG_ALIASES.get(lang, lang)


def _svg_dominant_size(el: Tag) -> float | None:
    """Dominant size in px (attributes or Tailwind size classes), else the
    viewBox extent; None when nothing is numeric (kept — err toward capture)."""
    def num(attr: str) -> float | None:
        raw = (el.get(attr) or "").strip()
        m = re.match(r"^(\d+(?:\.\d+)?)\s*(?:px|em)?$", raw)
        return float(m.group(1)) if m else None
    known = [v for v in (num("width"), num("height")) if v is not None]
    if not known:  # Tailwind: size-12 / md:w-48 / max-md:h-8 -> n * 4 px
        for c in el.get("class", []):
            m = re.match(r"^(?:(?:min-|max-)?[a-z0-9]+:)*(?:size|w|h)-(\d+(?:\.\d+)?)$", c)
            if m:
                known.append(float(m.group(1)) * 4)
    if known:
        return max(known)
    # bs4-lxml lowercases attribute names in the tree — check both cases
    vb = ((el.get("viewbox") or el.get("viewBox") or "")).split()
    if len(vb) == 4:
        try:
            return max(float(vb[2]), float(vb[3]))
        except ValueError:
            pass
    return None


# bs4's serializer lowercases attribute names (viewBox -> viewbox), which
# breaks SVG validity — restore the camelCase of the attributes renderers
# actually depend on, matched as " name=" so ids/text can't be touched.
SVG_CAMEL = {
    "viewbox": "viewBox", "preserveaspectratio": "preserveAspectRatio",
    "clippathunits": "clipPathUnits", "markerunits": "markerUnits",
    "markerwidth": "markerWidth", "markerheight": "markerHeight",
    "refx": "refX", "refy": "refY", "gradientunits": "gradientUnits",
    "gradienttransform": "gradientTransform",
    "patterncontentunits": "patternContentUnits", "patterntransform": "patternTransform",
    "maskcontentunits": "maskContentUnits", "maskunits": "maskUnits",
    "textlength": "textLength", "lengthadjust": "lengthAdjust",
    "imagewidth": "imageWidth", "imageheight": "imageHeight",
    "keytimes": "keyTimes", "keysplines": "keySplines", "calcmode": "calcMode",
    "attributename": "attributeName", "autoreverse": "autoReverse",
    "stddeviation": "stdDeviation", "tablevalues": "tableValues",
    "xchannelselector": "xChannelSelector", "ychannelselector": "yChannelSelector",
    "baseprofile": "baseProfile",
}
_SVG_CAMEL_RE = re.compile(r"(?<=\s)(" + "|".join(SVG_CAMEL) + r")=")


def _fix_svg_case(xml: bytes) -> bytes:
    s = xml.decode("utf-8", "replace")
    s = _SVG_CAMEL_RE.sub(lambda m: SVG_CAMEL[m.group(1)] + "=", s)
    return s.encode("utf-8")


def _svg_has_content(el: Tag) -> bool:
    """Does this svg carry content that renders WITHOUT the page's CSS?

    Decorative widgets (styling only via classes, rasters via <image> from
    external URLs) serialize to blank files — skip them. A figure is kept
    when it has text, shapes with explicit fill/stroke (attribute or inline
    style), or a self-contained data: image.
    """
    for t in el.find_all("text"):
        if t.get_text(strip=True):
            return True
    for shape in el.find_all(["path", "circle", "rect", "line", "polygon", "polyline", "ellipse"]):
        for attr in ("fill", "stroke"):
            v = (shape.get(attr) or "").strip()
            if not v:  # inline style="fill:..."
                m = re.search(attr + r"\s*:\s*([^;\s]+)", shape.get("style") or "")
                v = m.group(1).strip() if m else ""
            if v and v not in ("none", "transparent"):
                return True
    for img in el.find_all("image"):
        href = img.get("href") or img.get("xlink:href") or ""
        if href.startswith("data:"):
            return True
    return False


def _svg_stem(el: Tag) -> str:
    """A filename stem for the serialized svg: aria-label, inner <title>, id."""
    raw = (el.get("aria-label") or "").strip()
    if not raw:
        t = el.find("title")
        raw = t.get_text(strip=True) if t else ""
    if not raw:
        raw = el.get("id") or el.get("data-name") or "diagram"
    return re.sub(r"[^\w-]+", "-", raw)[:40].strip("-") or "diagram"


def _serialize_svs(soup: BeautifulSoup, svgs: dict[str, tuple[bytes, str]]) -> None:
    """Replace meaningful inline <svg> with <img src=WEBCLIPSVGnnnn> and record
    the serialized markup in `svgs` (download_images writes the files)."""
    for el in soup.find_all("svg"):
        if el.parent is None or el.find_parent("svg") is not None:
            continue  # detached, or nested in a svg handled elsewhere
        if el.find_parent(["footer", "header", "nav", "aside"]):
            continue  # page furniture (logos, nav icons), never article content
        label = " ".join(el.get("class", [])) + " " + (el.get("id") or "")
        if SVG_ICON_LABEL.search(label):
            continue
        if SVG_SPRITE_STYLE.search(el.get("style") or ""):
            continue
        size = _svg_dominant_size(el)
        if size is not None and size < SVG_ICON_MAX:
            continue  # an icon, not a diagram
        if not _svg_has_content(el):
            continue  # CSS-class-only widget — would serialize to blank
        el["xmlns"] = "http://www.w3.org/2000/svg"  # standalone validity
        xml = _fix_svg_case(str(el).encode("utf-8"))  # BEFORE detaching the tag
        token = f"WEBCLIPSVG{len(svgs):04d}"
        img = soup.new_tag("img")
        img["src"] = token
        img["alt"] = _svg_stem(el).replace("-", " ")
        el.replace_with(img)
        svgs[token] = (xml, _svg_stem(el))


def prepare(soup: BeautifulSoup, base: str, stash: _Stash,
            svgs: dict[str, tuple[bytes, str]] | None = None) -> None:
    """Normalise the raw page before content extraction."""
    if svgs is not None:
        _serialize_svs(soup, svgs)
    _stash_math(soup, stash)

    for iframe in soup.find_all("iframe"):
        embed = _video_embed(iframe.get("src", "") or iframe.get("data-src", ""))
        if embed:
            stash.put(soup, iframe, embed, block=True)

    # Images a lazy loader would have filled in, kept inside <noscript>.
    for ns in soup.find_all("noscript"):
        inner = BeautifulSoup(ns.decode_contents(), "lxml")
        imgs = inner.find_all("img")
        if imgs:
            for img in imgs:
                ns.insert_before(img)
        ns.decompose()

    for tag in soup.find_all(["script", "style", "template", "svg", "button", "input",
                              "select", "textarea", "dialog"]):
        tag.decompose()
    for tag in soup.find_all(attrs={"hidden": True}):
        tag.decompose()
    for tag in soup.find_all(attrs={"aria-hidden": "true"}):
        tag.decompose()

    # Heading permalinks: <h2>Title <a href="#title">#</a></h2>
    for h in soup.find_all(re.compile(r"^h[1-6]$")):
        for a in h.find_all("a", href=True):
            if a["href"].startswith("#") and a.get_text(strip=True).lower() in PERMALINK_GLYPHS:
                a.decompose()

    _unwrap_layout_tables(soup)

    for pre in soup.find_all("pre"):
        lang = _code_language(pre)
        if lang:
            pre["data-lang"] = lang

    for img in soup.find_all("img"):
        src = img.get("src", "")
        for attr in LAZY_SRC_ATTRS:
            if img.get(attr, "").strip() and not img[attr].startswith("data:"):
                src = img[attr]
                break
        srcset = next((img[a] for a in ("srcset", *LAZY_SRCSET_ATTRS) if img.get(a)), "")
        if not srcset and img.parent and img.parent.name == "picture":
            source = img.parent.find("source", attrs={"srcset": True})
            srcset = source["srcset"] if source else ""
        if srcset and (best := _best_srcset(srcset)):
            src = best
        if img.get("width") == "1" and img.get("height") == "1":
            img.decompose()
            continue
        img["src"] = _absolute(base, src)
        for attr in ("srcset", "sizes", *LAZY_SRC_ATTRS, *LAZY_SRCSET_ATTRS):
            img.attrs.pop(attr, None)

    for a in soup.find_all("a", href=True):
        a["href"] = _absolute(base, a["href"])
    for media in soup.find_all(["video", "audio", "source", "track"]):
        for attr in ("src", "poster"):
            if media.get(attr):
                media[attr] = _absolute(base, media[attr])


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text).strip().lower()


def _is_layout_table(table: Tag) -> bool:
    """Tables used for page layout (old sites, code gutters), not for data."""
    if table.get("role") in ("presentation", "none"):
        return True
    cells = [c for c in table.find_all(["td", "th"]) if c.find_parent("table") is table]
    return any(c.find(["table", "p", "div", "h1", "h2", "h3", "ul", "ol", "pre", "blockquote"])
               or len(c.find_all("br")) > 2
               or len(c.get_text(strip=True)) > 400 for c in cells)


def _unwrap_layout_tables(soup: BeautifulSoup) -> None:
    for gutter in soup.find_all("td", class_=re.compile(r"gutter|line-?numbers?|lineno")):
        gutter.decompose()
    # Innermost first, so a layout table's cells are final by the time it is judged.
    for table in reversed(soup.find_all("table")):
        if not _is_layout_table(table):
            continue
        box = soup.new_tag("div")
        for cell in [c for c in table.find_all(["td", "th"]) if c.find_parent("table") is table]:
            cell.name = "div"
            box.append(cell.extract())
        table.replace_with(box)
    # Rows left without their table (readability can return a tbody's children).
    for el in soup.find_all(["tr", "td", "th", "tbody", "thead", "tfoot"]):
        if not el.find_parent("table"):
            el.name = "div"


def tidy(soup: BeautifulSoup, title: str, keep_data_images: bool) -> None:
    """Clean the extracted article before it becomes Markdown."""
    _unwrap_layout_tables(soup)

    # The title lives in the note's properties and filename; don't repeat it.
    first = soup.find(re.compile(r"^h[1-3]$"))
    if first and _norm(first.get_text()) == _norm(title):
        first.decompose()

    seen_src = None
    for img in soup.find_all("img"):
        src = img.get("src", "")
        if (not src or (src.startswith("data:") and not keep_data_images)
                or (src.startswith("WEBCLIPSVG") and not keep_data_images)  # needs --download-images
                or SPACER_IMG.search(urlparse(src).path)
                or _norm(img.get("alt", "")) == _norm(title)):  # the title set as an image
            img.decompose()
            continue
        if src == seen_src:  # a lazy <img> followed by its <noscript> twin
            img.decompose()
            continue
        seen_src = src

    for a in soup.find_all("a"):
        if not a.get_text(strip=True) and not a.find("img"):
            a.decompose()
        elif not a.get("href"):
            a.unwrap()

    for fig in soup.find_all("figure"):
        fig.name = "div"
        for cap in fig.find_all("figcaption"):
            cap.name = "p"
    for pic in soup.find_all("picture"):
        pic.unwrap()


class _Readability(Document):
    """Readability's choice of article node, with a lighter final prune.

    Stock readability also deletes short lists, tables and link-heavy blocks
    inside the article, which takes real content with it - a three-item list,
    a table of references. Here a block is only removed when its class or id
    marks it as page furniture (share, comment, related, ...), and never when
    it holds an image, code or maths.
    """

    KEEP = re.compile(r"footnote|figure|caption|code|highlight", re.I)

    def sanitize(self, node, candidates, keep_all_images=False):
        for el in self.tags(node, "form", "textarea", "nav"):
            el.drop_tree()
        for h in self.tags(node, "h1", "h2", "h3", "h4", "h5", "h6"):
            if self.class_weight(h) < 0 and self.get_link_density(h) > 0.33:
                h.drop_tree()
        for el in self.reverse_tags(node, "table", "ul", "ol", "div", "aside", "header",
                                    "footer", "section"):
            score = candidates[el]["content_score"] if el in candidates else 0
            label = f"{el.get('class', '')} {el.get('id', '')}"
            if (self.class_weight(el) + score < 0 and not self.KEEP.search(label)
                    and not el.xpath(".//img | .//pre | .//math | .//table")):
                el.drop_tree()
        self.html = node
        return self.get_clean_html()


def _content_root(soup: BeautifulSoup) -> Tag | None:
    """The page's own article container, when it marks one up unambiguously."""
    for selector in CONTENT_SELECTORS:
        found = soup.select(selector)
        if found:
            best = max(found, key=lambda el: len(el.get_text()))
            if len(best.get_text(strip=True)) > 500:
                return best
    articles = [a for a in soup.find_all("article") if not a.find_parent("article")]
    if len(articles) == 1 and len(articles[0].get_text(strip=True)) > 500:
        return articles[0]
    return None


def _strip_furniture(root: Tag) -> None:
    total = len(root.get_text(strip=True)) or 1
    for el in root.find_all(True):
        if el.decomposed:
            continue
        label = " ".join(el.get("class", [])) + " " + el.get("id", "")
        # A wrapper that holds most of the article is never furniture, whatever its
        # name - some sites (ASP.NET) put the whole page inside one <form>.
        if ((el.name in ("nav", "form") or FURNITURE.search(label))
                and len(el.get_text(strip=True)) < total * 0.5):
            el.decompose()


def extract_content(soup: BeautifulSoup, full_page: bool) -> BeautifulSoup:
    if full_page:
        root = soup.find("article") or soup.find("main") or soup.body or soup
        for tag in root.find_all(["header", "footer", "aside"]):
            tag.decompose()
    elif (root := _content_root(soup)) is None:
        summary = _Readability(str(soup)).summary(html_partial=True, keep_all_images=True)
        root = BeautifulSoup(summary, "lxml")
    article = BeautifulSoup(str(root), "lxml")
    _strip_furniture(article)
    return article


class _Converter(MarkdownConverter):
    """Obsidian has no definition lists, and Wikipedia uses <dd> purely to indent."""

    def convert_dt(self, el, text, parent_tags):
        text = " ".join((text or "").split())
        if "_inline" in parent_tags or not text:
            return f" {text} " if text else ""
        return f"\n\n**{text}**\n\n"

    def convert_dd(self, el, text, parent_tags):
        text = (text or "").strip()
        if "_inline" in parent_tags or not text:
            return f" {text} " if text else ""
        return f"\n\n{text}\n\n"


def to_markdown(soup: BeautifulSoup) -> str:
    return _Converter(
        heading_style=ATX,
        bullets="-",
        code_language_callback=lambda el: el.get("data-lang") or None,
        keep_inline_images_in=["a", "td", "th", "span", "p", "li", "div", "figure"],
        table_infer_header=True,
        escape_misc=False,
    ).convert_soup(soup)


def tidy_markdown(md: str) -> str:
    """Collapse blank-line runs and stray whitespace outside code fences."""
    out: list[str] = []
    in_fence = False
    for line in md.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        if not in_fence:
            if not line.strip():
                if out and out[-1] == "":
                    continue
                line = ""
            # markdownify leaves "-   item"; Obsidian prefers "- item".
            line = re.sub(r"^(\s*)([-*+]|\d+\.)\s{2,}(?=\S)", r"\1\2 ", line)
        out.append(line)
    text = "\n".join(out).strip()
    # A <br> hard break at the end of a paragraph is just trailing spaces.
    return re.sub(r"[ \t]+\n(?=\n)", "\n", text) + "\n"


@dataclass
class Page:
    """A clipped page between extraction and rendering.

    The article is kept as HTML until finish() so that image downloading can
    rewrite its sources first. `svgs` maps WEBCLIPSVGnnnn tokens (set on img
    src by prepare) to (serialized bytes, filename stem) — download_images
    writes the .svg attachments and rewrites the srcs.
    """

    clip: Clip
    article: BeautifulSoup
    stash: _Stash
    svgs: dict[str, tuple[bytes, str]] = field(default_factory=dict)

    def finish(self) -> Clip:
        self.clip.body = tidy_markdown(self.stash.restore(to_markdown(self.article)))
        return self.clip


def parse_page(html: str, url: str, *, full_page: bool = False, tags: tuple[str, ...] = (),
               keep_data_images: bool = False) -> Page:
    soup = BeautifulSoup(html, "lxml")
    base = urljoin(url, soup.base["href"]) if soup.base and soup.base.get("href") else url
    meta = extract_metadata(soup, url)

    stash = _Stash()
    svgs: dict[str, tuple[bytes, str]] = {}
    prepare(soup, base, stash, svgs)
    article = extract_content(soup, full_page)
    tidy(article, meta["title"], keep_data_images)

    clip = Clip(
        url=url,
        title=meta["title"],
        body="",
        authors=meta["authors"],
        published=meta["published"],
        description=meta["description"],
        tags=list(dict.fromkeys([*DEFAULT_TAGS, *tags])),
    )
    return Page(clip, article, stash, svgs)


def clip_html(html: str, url: str, **kwargs) -> Clip:
    """HTML in, finished Clip out; no network access."""
    return parse_page(html, url, **kwargs).finish()


# -------------------------------------------------------------------------- images


def _image_ext(url: str, ctype: str) -> str:
    ctype = ctype.split(";")[0].strip().lower()
    if ctype == "image/svg+xml":
        return ".svg"
    if ctype == "image/jpeg":
        return ".jpg"
    ext = mimetypes.guess_extension(ctype) if ctype.startswith("image/") else None
    if ext:
        return ext
    suffix = Path(urlparse(url).path).suffix.lower()
    return suffix if re.fullmatch(r"\.\w{2,5}", suffix) else ".img"


def download_images(article: BeautifulSoup, page_url: str, attach_dir: Path, note_dir: Path,
                    session: requests.Session, timeout: float,
                    svgs: dict[str, tuple[bytes, str]] | None = None) -> int:
    """Save every image locally and point the article at the copies.

    `svgs` maps WEBCLIPSVGnnnn srcs (inline <svg> serialized by prepare) to
    (bytes, stem) — written straight to the attachments dir, no network.
    """
    attach_dir.mkdir(parents=True, exist_ok=True)
    saved: dict[str, str] = {}
    for img in article.find_all("img"):
        src = img.get("src", "")
        if src in saved:
            img["src"] = saved[src]
            continue
        if svgs is not None and src in svgs:
            data, stem = svgs[src]
            digest = hashlib.sha1(data).hexdigest()[:10]
            stem = re.sub(r"[^\w-]+", "-", stem)[:40].strip("-") or "diagram"
            target = attach_dir / f"{stem}-{digest}.svg"
            if not target.exists():
                target.write_bytes(data)
            img["src"] = requote_uri(Path(os.path.relpath(target, note_dir)).as_posix())
            saved[src] = img["src"]
            continue
        try:
            if src.startswith("data:"):
                header, _, payload = src.partition(",")
                data = base64.b64decode(payload) if ";base64" in header else unquote(payload).encode()
                ctype = header[5:].split(";")[0]
            else:
                resp = session.get(src, timeout=timeout, headers={"Referer": page_url})
                resp.raise_for_status()
                data, ctype = resp.content, resp.headers.get("content-type", "")
                if ctype and not ctype.startswith("image/"):
                    raise ValueError(f"got {ctype.split(';')[0]}")
        except (requests.RequestException, ValueError) as exc:
            print(f"  ! image skipped ({exc}): {src[:100]}", file=sys.stderr)
            continue

        digest = hashlib.sha1(data).hexdigest()[:10]
        stem = Path(unquote(urlparse(src).path)).stem
        if re.fullmatch(r"[0-9a-f]{24,}", stem):  # proxied (GitHub camo): the alt text says more
            stem = img.get("alt", "")
        stem = re.sub(r"[^\w-]+", "-", stem)[:40].strip("-")
        name = f"{stem or 'image'}-{digest}{_image_ext(src, ctype)}"
        target = attach_dir / name
        if not target.exists():
            target.write_bytes(data)
        rel = Path(os.path.relpath(target, note_dir)).as_posix()
        saved[src] = img["src"] = requote_uri(rel)
    return len(saved)


# -------------------------------------------------------------------------- output


def _yaml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # JSON strings are valid YAML


def render(clip: Clip) -> str:
    lines = ["---", f"title: {_yaml_str(clip.title)}", f"source: {_yaml_str(clip.url)}"]
    if clip.authors:
        lines.append("author:")
        lines += [f"  - {_yaml_str(f'[[{a}]]')}" for a in clip.authors]
    else:
        lines.append("author:")
    lines += [
        f"published: {clip.published}".rstrip(),
        f"created: {clip.created}",
        f"description: {_yaml_str(clip.description)}",
        "tags:",
        *[f"  - {_yaml_str(t)}" for t in clip.tags],
        "---",
        "",
    ]
    return "\n".join(lines) + clip.body


def note_filename(title: str, fallback: str) -> str:
    name = re.sub(r"\s*:\s*", " - ", title)
    name = re.sub(r'[\\/*?"<>|#^\[\]\x00-\x1f]', " ", name)
    name = " ".join(name.split()).strip(". ")[:180].rstrip(". ")
    return (name or fallback) + ".md"


def unique_path(path: Path) -> Path:
    n = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


def clip_url(url: str, args: argparse.Namespace, session: requests.Session) -> Path | None:
    html, final_url = fetch(url, session, args.timeout)
    page = parse_page(html, final_url, full_page=args.full_page, tags=tuple(args.tag),
                      keep_data_images=args.download_images)

    if args.stdout:
        sys.stdout.write(render(page.finish()))
        return None

    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / note_filename(page.clip.title, urlparse(final_url).netloc)
    if not args.overwrite:
        path = unique_path(path)

    if args.download_images:
        attach = Path(args.attachments).expanduser() if args.attachments else out_dir / "attachments"
        count = download_images(page.article, final_url, attach, path.parent, session,
                                args.timeout, page.svgs)
        if not args.quiet and count:
            print(f"  saved {count} image(s) to {attach}", file=sys.stderr)

    path.write_text(render(page.finish()), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Clip web pages into Obsidian-style Markdown notes.")
    p.add_argument("urls", nargs="+", metavar="URL")
    p.add_argument("-o", "--out", default="Clippings",
                   help="folder to write notes into, e.g. your vault's Clippings folder "
                        "(default: ./Clippings)")
    p.add_argument("-t", "--tag", action="append", default=[],
                   help="extra tag to add alongside 'clippings'; repeatable")
    p.add_argument("--download-images", action="store_true",
                   help="save images locally and link to the copies instead of the web")
    p.add_argument("--attachments", metavar="DIR",
                   help="where downloaded images go (default: <out>/attachments)")
    p.add_argument("--full-page", action="store_true",
                   help="convert the whole page rather than the detected article")
    p.add_argument("--stdout", action="store_true", help="print the note instead of saving it")
    p.add_argument("--overwrite", action="store_true",
                   help="replace a note with the same name instead of adding ' (2)'")
    p.add_argument("--timeout", type=float, default=30, help="seconds per request (default: 30)")
    p.add_argument("-q", "--quiet", action="store_true", help="print written paths only")
    args = p.parse_args(argv)

    if args.stdout and args.download_images:
        p.error("--download-images needs a note on disk; drop --stdout")

    session = new_session()
    failed = 0
    for url in args.urls:
        if not urlparse(url).scheme:
            url = "https://" + url
        try:
            path = clip_url(url, args, session)
        except (requests.RequestException, ValueError) as exc:
            print(f"error: {url}: {exc}", file=sys.stderr)
            failed += 1
            continue
        if path:
            print(path)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
