# Document Q&A Assistant

A local Python RAG application that answers questions about PDF and Word
documents. It extracts text, searches for relevant material, and generates an
answer using a Qwen language model running on your computer. There are no paid
API keys.

## Installation and usage

Clone or download this repository. Install Python with Tkinter support, then open a terminal in the project directory and create a virtual environment:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Download the embedding model once into a local cache. The application uses
this cached model during normal operation.

```sh
export FASTEMBED_CACHE_PATH="$PWD/.embeddings"
python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"
```

Install [Ollama](https://ollama.com/download) and open it. Download the local
language model:

```sh
ollama pull qwen2.5:3b
```

For scanned PDFs, download the relevant language data from the
[Tesseract language files](https://github.com/tesseract-ocr/tessdata_fast).
Set `TESSDATA_PREFIX` to the folder containing these files. For example,
use `eng.traineddata` for English. Set `PDF_OCR_LANGUAGE` to use other
installed languages.

On macOS with the Swift command-line tools installed, you can also compile the
optional offline OCR helper:

```sh
swiftc vision_ocr.swift -o .vision-ocr
export DOCUMENT_QA_VISION_OCR="$PWD/.vision-ocr"
```

With the local Ollama service running, open the desktop app:

```sh
python app.py --gui
```

You can also run a terminal demo using the included sample PDF:

```sh
python app.py sample-os.pdf
python app.py sample-os.pdf --question "What is deadlock?"
python app.py sample-os.pdf --search-only
```

On Windows, activate the virtual environment using
`.venv\Scripts\activate` rather than the macOS/Linux `source` command.

## Optional workspace launcher

The `run-local.sh` launcher supports the preconfigured local development workspace, where the Python environment, OCR files, and model downloads live in its surrounding `work/` folder. For a fresh Git clone, use the installation steps above.

Open this project folder in Terminal and run:

```sh
bash run-local.sh
```

A desktop window opens. Choose **Upload document**, select a PDF or Word
document, wait for indexing to complete, and enter your question. **View source
passages** shows the text supplied to the AI.

The launcher closes the local model process it starts when you exit the app.
For lower memory use, the earlier 1.5B model is still available:

```sh
DOCUMENT_QA_MODEL=qwen2.5:1.5b bash run-local.sh
```

To use the terminal version instead:

```sh
bash run-local.sh sample-os.pdf
bash run-local.sh "/path/to/your-document.docx"
bash run-local.sh sample-os.pdf --question "What is deadlock?"
```

To practise searching without generating answers:

```sh
bash run-local.sh sample-os.pdf --search-only
```

## Supported documents

| Format | What the application reads |
| --- | --- |
| PDF | Text, scanned pages, and readable text in substantial embedded images. PDF references use page numbers. |
| Password-protected PDF | Enter the correct password when prompted. |
| DOCX | Paragraphs, tables, headers, footers, and text in supported embedded images. Word references use paragraph, table, or image labels. |
| DOC | Older Word documents via macOS's local textutil converter. |

Word files use paragraph and table references because page numbers can change
with the Word layout and printer settings.

## How it works

1. PyMuPDF extracts PDF text and structured tables. Its integrated Tesseract
   OCR recognizes printed text in scanned pages and embedded images, including
   organization names printed in document headers. For printed web documents, PDF reading
   preserves wrapped titles and field values while excluding browser print
   timestamps and URL/page-number footers from the body.
   On this Mac, image-only pages also use Apple Vision's local OCR when available,
   with Tesseract as a fallback.
2. python-docx reads the text and tables from Word files, preserving their
   column headers and nearby section headings.
3. Python divides the document into small overlapping passages.
4. FastEmbed converts those passages into local numerical embeddings. It
   combines meaning-based similarity with weighted keyword matching.
5. The assistant sends relevant passages (or all passages in a short document)
   and the question to the local Qwen model.
6. The window displays the answer, the references reviewed, and the actual text
   passages for inspection. Recent questions and answers provide context for
   short follow-up questions such as requesting the exact date.
   Compound grids with multiple sections retain their own column labels, and
   every nonempty cell is preserved. Nearby headings and vertically merged cells
   help distinguish sections and dates. Exact counts, lists and dated column
   lookups use extracted data directly where possible. Requests for an exact
   API endpoint return the matching literal request from the source.

```text
Choose PDF / Word
       |
Extract text or OCR
       |
Split into passages
       |
Build semantic index
       |
Question -> Retrieve relevant passages
                           |
                    Local language model
                           |
                     Answer + references
```

## Source code guide

| File | Purpose |
| --- | --- |
| app.py | Prompts, local model API, and terminal interface. |
| documents.py | PDF, OCR, and Word extraction. |
| retrieval.py | Semantic embeddings, keyword search, and selecting passages. |
| structured_queries.py | Exact table lookups, counts of numbered lists, and heading labels. |
| desktop.py | Upload window and asynchronous question-answer interface. |
| vision_ocr.swift | Optional macOS offline OCR helper for scanned pages. |
| run-local.sh | Starts the local model and application. |

Start by understanding `load_document()`, then `SearchIndex.rank()`, then
`make_prompt()` and `generate_answer()`.

## Limitations

- The OCR and semantic search are configured for English. Other OCR languages
  need their corresponding language packs. Handwriting and poor-quality scans
  may contain recognition errors.
- Charts, complex mathematical equations, shapes, and image-only diagrams may
  require a vision model for complete interpretation.
- Password-protected PDFs require their password. Damaged or encrypted Word
  files may need to be repaired or unlocked in Word first.
- The local 3-billion-parameter language model can misunderstand passages.
  A whole-document summary for a large file samples passages across the file.
  Important answers should be verified against the source passages.
- The assistant considers recent questions in follow-ups. If several possible
  dates or subjects occur in a document, explicitly name the field for the most
  precise answer.

## Technologies

Python, Tkinter, PyMuPDF, Tesseract OCR, python-docx, FastEmbed and NumPy,
local Qwen2.5 via Ollama or llama.cpp.

See [EVALUATION.md](EVALUATION.md) for the local document benchmark, the
corrections made, and the remaining limitations.
