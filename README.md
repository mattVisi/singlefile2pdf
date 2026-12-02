# singlefile2pdf

Converte un file HTML salvato con l'estensione [SingleFile](https://addons.mozilla.org/it/firefox/addon/single-file/)
in un PDF A4 leggibile contenente **solo le informazioni importanti**: testo dell'articolo,
formule (mantenute come immagini), immagini del corpo del testo e bibliografia.
Menu, breadcrumb, pubblicità, commenti e navigazione vengono eliminati.

## Com'è fatto

1. **Estrattore** (`singlefile2pdf/extractor.py`): analizza l'HTML e lo spezza in blocchi
   (titoli, paragrafi, formule, figure, elenchi, tabelle). Gestisce le peculiarità di SingleFile:
   - immagini incorporate come `data:` URI;
   - immagini reali memorizzate in variabili CSS (`--sf-img-N`) nel background di `<img>` placeholder SVG;
   - formule `ltximg`/LaTeX con testo `alt`;
   - filtro del rumore strutturale (nav, header, footer, sidebar, elementi nascosti).
2. **Classificatore** (`singlefile2pdf/classifier.py`): decide quali blocchi tenere.
   - Con `MISTRAL_API_KEY`: il modello Mistral (default `mistral-small-latest`) riceve i metadati
     e l'elenco dei blocchi e restituisce JSON con i blocchi da mantenere, la bibliografia
     e i metadati (titolo, autore, data, fonte).
   - Senza chiave (o con `--no-llm`): estrazione euristica di riserva basata su regole.
3. **PDF** (`singlefile2pdf/pdf.py`): rendering con reportlab — prima pagina con metadati
   (titolo, autore, data, fonte, URL, data di estrazione), poi il contenuto in colonna
   singola su A4 con formule allineate o in linea e bibliografia in coda.

## Requisiti

- Python 3.10+
- (opzionale) chiave API Mistral nella variabile `MISTRAL_API_KEY`

## Installazione

Su Debian/Ubuntu e derive, `pip` rifiuta l'installazione system-wide
(`error: externally-managed-environment`, PEP 668). Usa un ambiente virtuale:

```bash
git clone https://github.com/mattVisi/singlefile2pdf
cd singlefile2pdf

python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Alle esecuzioni successive basta riattivare il venv con `source .venv/bin/activate`
prima di lanciare `convert.py`. In alternativa:

- **Windows (PowerShell)**: `python -m venv .venv; .venv\Scripts\Activate.ps1`
- **pipx** (per strumenti a riga di comando): `pipx install --editable .` richiede
  un `pyproject.toml`; per questo progetto il venv è la via più semplice
- **sconsigliato** `pip install --break-system-packages`: rischia di rompere i
  pacchetti Python del sistema

## Uso

```bash
python convert.py "Confronto tra infinitesimi per successioni.html"
# -> Confronto tra infinitesimi per successioni.pdf

python convert.py articolo.html -o output/articolo.pdf
python convert.py articolo.html --model mistral-large-latest   # modello più capace
python convert.py articolo.html --no-llm                       # solo euristica, senza API
```

## Note

- Il fallback euristico è conservativo: mantiene quasi tutto il testo già filtrato
  dal rumore strutturale. Per la selezione "intelligente" serve la chiave Mistral.
- Le formule restano immagini GIF/PNG esattamente come nell'articolo originale
  (nessuna conversione in LaTeX).
