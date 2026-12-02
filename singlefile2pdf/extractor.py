"""Estrazione dei blocchi di contenuto da un file HTML SingleFile."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, NavigableString, Tag
from PIL import Image

SKIP_TAGS = {
    "script", "style", "noscript", "svg", "canvas", "iframe",
    "button", "select", "option", "input", "textarea", "form", "video", "audio",
    "label", "head",
}

STRUCTURAL_NOISE_TAGS = {"nav", "header", "footer", "aside", "menu"}

NOISE_CLASSES = re.compile(
    r"(nav|menu|breadcrumb|sidebar|footer|header[-_ ]?banner|advert|\bads?\b|ads[-_ ]|banner|"
    r"comment|share|social|subscribe|newsletter|cookie|popup|modal|related[-_ ]?"
    r"(posts|articles)?|recommend|pager|pagination|skip-link|screen-reader|zmnavi|sf-hidden)",
    re.I,
)

DISPLAY_MATH_CLASSES = re.compile(r"(ltximg|katex-display|math-display|equation)", re.I)

NOISE_TEXT_PATTERNS = re.compile(
    r"^(tags?\b|ultima modifica|ultima revisione|condividi|seguici|iscriviti|"
    r"newsletter|accetta i cookie|privacy policy|torna su|leggi anche:?\s*$)",
    re.I,
)

MIN_IMG_BYTES = 100


@dataclass
class ExtractedImage:
    index: int
    data: bytes
    format: str
    width: int
    height: int
    alt: str
    sha: str
    role: str = "formula"  # formula | content

    @property
    def slug(self) -> str:
        return f"img{self.index:03d}_{self.sha}.{self.format}"


@dataclass
class Segment:
    kind: str  # text | image
    text: str = ""
    image: ExtractedImage | None = None


@dataclass
class Block:
    bid: str
    kind: str  # heading | paragraph | display_formula | figure | list_item | table | blockquote
    level: int = 0
    segments: list[Segment] = field(default_factory=list)
    align: str = ""

    @property
    def text(self) -> str:
        return " ".join(" ".join(s.text.split()) for s in self.segments if s.kind == "text").strip()

    @property
    def images(self) -> list[ExtractedImage]:
        return [s.image for s in self.segments if s.kind == "image" and s.image is not None]

    def plain_text(self) -> str:
        parts = []
        for seg in self.segments:
            if seg.kind == "text":
                parts.append(re.sub(r"<[^>]+>", "", seg.text))
            elif seg.image is not None:
                alt = seg.image.alt or "formula"
                parts.append(f"[formula: {alt}]" if seg.image.role == "formula" else f"[immagine: {alt}]")
        return " ".join(" ".join(p.split()) for p in parts).strip()

    def describe(self, max_chars: int = 300) -> str:
        text = self.plain_text()
        if len(text) > max_chars:
            text = text[:max_chars] + " [...]"
        if self.kind == "heading":
            return f"[{self.bid}] TITOLO H{self.level}: {text}"
        if self.kind == "display_formula":
            return f"[{self.bid}] FORMULA: {text}"
        if self.kind == "figure":
            return f"[{self.bid}] IMMAGINE: {text}"
        if self.kind == "list_item":
            return f"[{self.bid}] VOCE ELENCO: {text}"
        if self.kind == "table":
            return f"[{self.bid}] TABELLA: {text}"
        if self.kind == "blockquote":
            return f"[{self.bid}] CITAZIONE: {text}"
        return f"[{self.bid}] PARAGRAFO: {text}"


def _decode_data_uri(uri: str) -> bytes | None:
    m = re.match(r"data:image[^;,]*;base64,(.*)", uri.strip(), re.S)
    if not m:
        return None
    try:
        return base64.b64decode(m.group(1), validate=False)
    except (binascii.Error, ValueError):
        return None


class ImageResolver:
    """Risolve le immagini di un file SingleFile, incluse quelle
    memorizzate come variabili CSS (--sf-img-N) nel background di un <img>."""

    def __init__(self, soup: BeautifulSoup):
        self.css_vars: dict[str, str] = {}
        for style in soup.find_all("style"):
            css = style.string or style.get_text() or ""
            for m in re.finditer(r"(--[\w-]+)\s*:\s*url\(\s*[\"']?data:image/[^;]+;base64,([^\"')]+)", css):
                self.css_vars[m.group(1)] = "data:image;base64," + m.group(2).strip()
        self.images: list[ExtractedImage] = []

    def resolve(self, img: Tag) -> ExtractedImage | None:
        data = None
        src = img.get("src") or ""
        if src.startswith("data:image"):
            data = _decode_data_uri(src)
        if data is None:
            style = img.get("style") or ""
            for m in re.finditer(r"var\((--[\w-]+)\)", style):
                uri = self.css_vars.get(m.group(1))
                if uri:
                    data = _decode_data_uri(uri)
                    if data is not None:
                        break
        if data is None:
            return None
        return self._build(data, img.get("alt") or "")

    def _build(self, data: bytes, alt: str) -> ExtractedImage | None:
        if not data or len(data) < MIN_IMG_BYTES:
            return None
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
        except Exception:
            return None
        if im.width < 8 or im.height < 8:
            return None
        fmt = (im.format or "PNG").lower()
        extracted = ExtractedImage(
            index=len(self.images),
            data=data,
            format=fmt,
            width=im.width,
            height=im.height,
            alt=alt.strip(),
            sha=hashlib.sha1(data).hexdigest()[:12],
        )
        self.images.append(extracted)
        return extracted


def _is_noise(tag: Tag) -> bool:
    if tag.name in STRUCTURAL_NOISE_TAGS:
        return True
    cls = " ".join(tag.get("class", []))
    ident = tag.get("id") or ""
    if NOISE_CLASSES.search(cls) or NOISE_CLASSES.search(ident):
        return True
    if tag.get("aria-hidden") == "true" or tag.get("role") in {"navigation", "banner", "complementary"}:
        return True
    return False


def _in_noise(tag: Tag) -> bool:
    node: Tag | None = tag
    while node is not None and isinstance(node, Tag):
        if _is_noise(node):
            return True
        node = node.parent if isinstance(node.parent, Tag) else None
    return False


INLINE_FORMAT_TAGS = {"strong", "b", "em", "i", "u", "sup", "sub", "br"}


def _serialize_inline(node, resolver: ImageResolver) -> list[Segment]:
    if isinstance(node, NavigableString):
        text = str(node)
        if not text.strip():
            if text and not text.isspace():
                return [Segment(kind="text", text=" ")]
            return []
        escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return [Segment(kind="text", text=re.sub(r"\s+", " ", escaped))]

    if not isinstance(node, Tag):
        return []

    if node.name == "img":
        if _in_noise(node):
            return []
        image = resolver.resolve(node)
        if image is None:
            return []
        image.role = "formula" if DISPLAY_MATH_CLASSES.search(" ".join(node.get("class", []))) else "content"
        return [Segment(kind="image", image=image)]

    if node.name in SKIP_TAGS:
        return []

    if node.name == "br":
        return [Segment(kind="text", text="<br/>")]

    inner: list[Segment] = []
    for child in node.children:
        inner.extend(_serialize_inline(child, resolver))

    if node.name in ("strong", "b") and inner:
        return _wrap(inner, "<b>", "</b>")
    if node.name in ("em", "i") and inner:
        return _wrap(inner, "<i>", "</i>")
    if node.name == "u" and inner:
        return _wrap(inner, "<u>", "</u>")
    if node.name == "sup" and inner:
        return _wrap(inner, "<super>", "</super>")
    if node.name == "sub" and inner:
        return _wrap(inner, "<sub>", "</sub>")
    return inner


def _wrap(segments: list[Segment], open_tag: str, close_tag: str) -> list[Segment]:
    out: list[Segment] = []
    for seg in segments:
        if seg.kind == "text" and seg.text.strip():
            out.append(Segment(kind="text", text=open_tag + seg.text.strip() + close_tag))
        else:
            out.append(seg)
    return out


def _merge_text_segments(segments: list[Segment]) -> list[Segment]:
    merged: list[Segment] = []
    for seg in segments:
        if seg.kind == "text" and merged and merged[-1].kind == "text":
            merged[-1] = Segment(kind="text", text=merged[-1].text + seg.text)
        else:
            merged.append(seg)
    for seg in merged:
        if seg.kind == "text":
            seg.text = re.sub(r" +", " ", seg.text).strip()
    return [s for s in merged if s.kind != "text" or s.text]


def _looks_like_noise_text(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and bool(NOISE_TEXT_PATTERNS.match(stripped))


def extract_blocks(html: str) -> tuple[list[Block], list[ExtractedImage]]:
    soup = BeautifulSoup(html, "lxml")
    resolver = ImageResolver(soup)

    for el in soup.find_all(list(SKIP_TAGS)):
        if el.name != "head":
            el.decompose()

    blocks: list[Block] = []
    counter = 0
    body = soup.body or soup

    for el in body.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "figcaption", "table", "blockquote", "figure"]):
        if not isinstance(el, Tag):
            continue
        if el.find_parent(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "figcaption", "table", "figure"]):
            continue
        if _in_noise(el):
            continue

        if el.name == "figure":
            segments = _merge_text_segments(_serialize_inline(el, resolver))
            if segments:
                counter += 1
                blocks.append(Block(bid=f"b{counter:03d}", kind="figure", segments=segments))
            continue

        if el.name == "table":
            for skip in el.find_all(list(SKIP_TAGS)):
                skip.decompose()
            text = el.get_text(" ", strip=True)
            if text:
                counter += 1
                blocks.append(Block(bid=f"b{counter:03d}", kind="table", segments=[Segment(kind="text", text=text)]))
            continue

        if el.name == "li":
            parent_list = el.find_parent(["ul", "ol"])
            ordered = parent_list is not None and parent_list.name == "ol"
            prefix = ""
            if ordered:
                siblings = [li for li in parent_list.find_all("li", recursive=False)]
                prefix = f"{siblings.index(el) + 1}. " if el in siblings else ""
            else:
                prefix = "• "
            segments = _merge_text_segments(_serialize_inline(el, resolver))
            if segments:
                counter += 1
                blocks.append(Block(bid=f"b{counter:03d}", kind="list_item",
                                    segments=[Segment(kind="text", text=prefix)] + segments))
            continue

        if el.name == "blockquote":
            segments = _merge_text_segments(_serialize_inline(el, resolver))
            if segments:
                counter += 1
                blocks.append(Block(bid=f"b{counter:03d}", kind="blockquote", segments=segments))
            continue

        if el.name.startswith("h"):
            text = el.get_text(" ", strip=True)
            if text:
                counter += 1
                blocks.append(Block(bid=f"b{counter:03d}", kind="heading",
                                    level=int(el.name[1]), segments=[Segment(kind="text", text=text)]))
            continue

        if el.name == "figcaption":
            segments = _merge_text_segments(_serialize_inline(el, resolver))
            if segments:
                counter += 1
                blocks.append(Block(bid=f"b{counter:03d}", kind="paragraph", segments=segments))
            continue

        segments = _merge_text_segments(_serialize_inline(el, resolver))
        if not segments:
            continue

        plain = Block("", "paragraph", segments=list(segments)).plain_text()
        if _looks_like_noise_text(plain):
            continue

        images = [s.image for s in segments if s.kind == "image" and s.image is not None]
        text_only = " ".join(s.text for s in segments if s.kind == "text").strip()
        align = ""
        style = el.get("style") or ""
        m = re.search(r"text-align\s*:\s*(\w+)", style)
        if m:
            align = m.group(1).lower()

        if images and len(text_only) <= 2 and align == "center":
            counter += 1
            blocks.append(Block(bid=f"b{counter:03d}", kind="display_formula", segments=segments, align="center"))
        else:
            counter += 1
            blocks.append(Block(bid=f"b{counter:03d}", kind="paragraph", segments=segments, align=align))

    return blocks, resolver.images


def parse_singlefile_comment(html: str) -> dict[str, str]:
    info: dict[str, str] = {}
    m = re.search(r"Page saved with SingleFile\s*\n?\s*url:\s*(\S+)", html)
    if m:
        info["url"] = m.group(1).strip()
        host = re.sub(r"^https?://(www\.)?", "", info["url"]).split("/")[0]
        if host:
            info["source"] = host
    m = re.search(r"saved date:\s*([^*\n>-]+)", html)
    if m:
        info["saved_date"] = m.group(1).strip()
    return info


def extract_metadata(html: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "lxml")
    meta: dict[str, str] = {}

    title_tag = soup.find("title")
    if title_tag:
        meta["title"] = title_tag.get_text(strip=True)

    for name in ("author", "citation_author", "dc.creator"):
        tag = soup.find("meta", attrs={"name": re.compile(rf"^{name}$", re.I)})
        if tag and tag.get("content"):
            meta["authors"] = tag["content"].strip()
            break

    for name in ("citation_publication_date", "date", "dc.date", "citation_journal_title"):
        tag = soup.find("meta", attrs={"name": re.compile(rf"^{re.escape(name)}$", re.I)})
        if tag and tag.get("content"):
            meta["date"] = tag["content"].strip()
            break

    for prop in ("article:published_time", "article:modified_time", "og:updated_time"):
        tag = soup.find("meta", attrs={"property": prop})
        if tag and tag.get("content"):
            meta.setdefault("modified", tag["content"].strip())
            break

    time_tag = soup.find("time", attrs={"datetime": True})
    if time_tag:
        meta["modified"] = time_tag["datetime"].strip()

    canonical = soup.find("link", attrs={"rel": re.compile("canonical", re.I)})
    if canonical and canonical.get("href"):
        meta["url"] = canonical["href"].strip()

    site = soup.find("meta", attrs={"property": "og:site_name"})
    if site and site.get("content"):
        meta["source"] = site["content"].strip()

    meta.update({k: v for k, v in parse_singlefile_comment(html).items() if k not in meta or k in ("url", "source")})
    return meta


def extract_all(html: str) -> tuple[dict[str, str], list[Block], list[ExtractedImage]]:
    meta = extract_metadata(html)
    blocks, images = extract_blocks(html)
    return meta, blocks, images
