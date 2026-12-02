"""Selezione dei contenuti importanti: LLM Mistral con fallback euristico."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .extractor import Block

MAX_PROMPT_BLOCKS = 400

SYSTEM_PROMPT = """Sei un assistente che seleziona i contenuti importanti di una pagina web \
salvata con l'estensione SingleFile. Ti vengono forniti i metadati della pagina e un elenco \
numerato di blocchi (paragrafi, titoli, formule, immagini, elenchi, tabelle).

Il tuo compito:
1. Selezionare i blocchi che appartengono al contenuto principale del documento \
(testo dell'articolo/lezione, definizioni, teoremi, esempi, formule, immagini nel corpo del testo, \
tabelle di contenuto, bibliografia/riferimenti).
2. Scartare il rumore: menu di navigazione, breadcrumb, link di navigazione (es. "lezione precedente/successiva"), \
pubblicità, commenti, tag, footer, note di copyright, frasi di congedo non informative, blocchi di puro collegamento.
3. Ricavare i metadati del documento: titolo, autori, data di pubblicazione/modifica, \
sito o rivista di provenienza.

Rispondi SOLO con un oggetto JSON valido con questo schema:
{
  "title": "titolo del documento",
  "authors": "autori se noti, altrimenti stringa vuota",
  "date": "data di pubblicazione o ultima modifica se nota, altrimenti stringa vuota",
  "source": "nome del sito/rivista se noto, altrimenti stringa vuota",
  "keep": ["b001", "b005", ...],
  "bibliography": ["b012", ...]
}

Regole:
- Includi in "keep" tutti i blocchi del contenuto principale, nell'ordine dell'elenco.
- Includi in "bibliography" i blocchi bibliografici/riferimenti (verranno spostati in coda al PDF).
- Un blocco bibliografico va incluso in "bibliography" e NON anche in "keep".
- Non inventare blocchi: usa solo gli ID forniti.
- Se un blocco è ambiguo, includilo."""


@dataclass
class Selection:
    title: str = ""
    authors: str = ""
    date: str = ""
    source: str = ""
    keep: list[str] = field(default_factory=list)
    bibliography: list[str] = field(default_factory=list)
    used_llm: bool = False


def _build_user_prompt(meta: dict[str, str], blocks: list[Block]) -> str:
    lines = ["METADATI DELLA PAGINA:"]
    for key in ("title", "og_title", "description", "authors", "date", "modified", "source", "url"):
        if meta.get(key):
            lines.append(f"- {key}: {meta[key]}")
    lines.append("")
    lines.append("BLOCCHI:")
    for block in blocks[:MAX_PROMPT_BLOCKS]:
        lines.append(block.describe())
    if len(blocks) > MAX_PROMPT_BLOCKS:
        lines.append(f"(altri {len(blocks) - MAX_PROMPT_BLOCKS} blocchi omessi)")
    lines.append("")
    lines.append("Seleziona i blocchi importanti e restituisci il JSON richiesto.")
    return "\n".join(lines)


def _parse_llm_json(raw: str, blocks: list[Block]) -> Selection:
    text = raw.strip()
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        text = m.group(0)
    data = json.loads(text)
    valid = {b.bid for b in blocks}
    return Selection(
        title=str(data.get("title", "")).strip(),
        authors=str(data.get("authors", "")).strip(),
        date=str(data.get("date", "")).strip(),
        source=str(data.get("source", "")).strip(),
        keep=[b for b in data.get("keep", []) if b in valid],
        bibliography=[b for b in data.get("bibliography", []) if b in valid],
        used_llm=True,
    )


def classify_with_llm(
    meta: dict[str, str],
    blocks: list[Block],
    api_key: str,
    model: str = "mistral-small-latest",
) -> Selection:
    try:
        from mistralai import Mistral  # type: ignore
    except ImportError:
        from mistralai.client import Mistral  # type: ignore

    client = Mistral(api_key=api_key)
    response = client.chat.complete(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(meta, blocks)},
        ],
        temperature=0.1,
        response_format={"type": "json_object"},
    )
    raw = response.choices[0].message.content or ""
    selection = _parse_llm_json(raw, blocks)
    return _fill_metadata_gaps(selection, meta)


def _fill_metadata_gaps(selection: Selection, meta: dict[str, str]) -> Selection:
    if not selection.title:
        selection.title = meta.get("title") or meta.get("og_title") or "Documento"
    if not selection.authors:
        selection.authors = meta.get("authors", "")
    if not selection.date:
        selection.date = meta.get("date") or meta.get("modified", "")
    if not selection.source:
        selection.source = meta.get("source", "")
    return selection


def classify_heuristic(meta: dict[str, str], blocks: list[Block]) -> Selection:
    keep: list[str] = []
    bibliography: list[str] = []
    in_refs = False

    for block in blocks:
        text = block.plain_text()
        if not text and not block.images:
            continue

        if re.match(r"^(bibliografia|riferimenti|references|bibliography)\b", text, re.I):
            in_refs = True
            keep.append(block.bid)
            continue

        if re.match(
            r"^\[?(b|ref|bib)\d+\]?\s|^\d{1,3}[\.\)]\s+[A-ZÀ-Ú].{20,}",
            text,
        ) and in_refs:
            bibliography.append(block.bid)
            continue

        if block.images:
            keep.append(block.bid)
            continue

        if NOISE_FALLBACK_PATTERNS.search(text):
            continue

        if not re.search(r"[a-zA-ZÀ-ú]", text):
            continue

        keep.append(block.bid)

    selection = Selection(keep=keep, bibliography=bibliography)
    return _fill_metadata_gaps(selection, meta)


NOISE_FALLBACK_PATTERNS = re.compile(
    r"^(tags?\b|ultima modifica|ultima revisione|condividi|seguici|iscriviti|"
    r"newsletter|accetta i cookie|privacy|torna su|commenta|lascia un commento|"
    r"lezione precedente|lezione successiva|articolo precedente|articolo successivo|"
    r"related post|potrebbe interessarti|leggi anche:?\s*$)",
    re.I,
)


def classify(
    meta: dict[str, str],
    blocks: list[Block],
    api_key: str | None = None,
    model: str = "mistral-small-latest",
) -> Selection:
    if api_key:
        return classify_with_llm(meta, blocks, api_key, model)
    return classify_heuristic(meta, blocks)
