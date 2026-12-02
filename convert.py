#!/usr/bin/env python3
"""Converte un file HTML salvato con SingleFile in un PDF con solo i contenuti importanti.

Uso:
    python convert.py articolo.html [-o articolo.pdf] [--model mistral-small-latest] [--no-llm]

Richiede la variabile d'ambiente MISTRAL_API_KEY per usare il modello Mistral;
senza chiave viene usata l'estrazione euristica di riserva.
"""

from __future__ import annotations

import argparse
import os
import sys

from singlefile2pdf.classifier import classify
from singlefile2pdf.extractor import extract_all
from singlefile2pdf.pdf import render_pdf


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="HTML SingleFile -> PDF con solo il contenuto importante."
    )
    parser.add_argument("input", help="file HTML salvato con SingleFile")
    parser.add_argument("-o", "--output", help="percorso del PDF di output (default: <input>.pdf)")
    parser.add_argument(
        "--model",
        default="mistral-small-latest",
        help="modello Mistral da usare (default: mistral-small-latest)",
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="disattiva il modello Mistral e usa solo l'estrazione euristica",
    )
    args = parser.parse_args(argv)

    input_path = args.input
    if not os.path.isfile(input_path):
        print(f"Errore: file non trovato: {input_path}", file=sys.stderr)
        return 1

    output_path = args.output or os.path.splitext(input_path)[0] + ".pdf"

    with open(input_path, encoding="utf-8", errors="replace") as fh:
        html = fh.read()

    meta, blocks, images = extract_all(html)
    print(f"Estratti {len(blocks)} blocchi e {len(images)} immagini da {os.path.basename(input_path)}")

    api_key = None
    if not args.no_llm:
        api_key = os.environ.get("MISTRAL_API_KEY")
        if not api_key:
            print(
                "Avviso: MISTRAL_API_KEY non impostata, uso l'estrazione euristica di riserva.",
                file=sys.stderr,
            )

    selection = classify(meta, blocks, api_key=api_key, model=args.model)
    mode = "LLM Mistral" if selection.used_llm else "euristica"
    print(f"Selezione contenuti con {mode}: {len(selection.keep)} blocchi mantenuti, "
          f"{len(selection.bibliography)} bibliografici.")

    render_pdf(meta, blocks, selection, output_path)
    print(f"PDF generato: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
