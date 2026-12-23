"""Read documents locally and turn their contents into searchable passages."""

import io
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pymupdf
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph


SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".doc"}
CHUNK_SIZE = 180
CHUNK_OVERLAP = 35
WORKSPACE_TESSDATA = Path(__file__).resolve().parents[2] / "work" / "tessdata"
WORKSPACE_VISION_OCR = Path(__file__).resolve().parents[2] / "work" / "vision-ocr"
SERIAL_HEADERS = {"#", "no", "no.", "sl no", "s no", "sr no", "serial no", "serial number"}


class PDFPasswordRequired(ValueError):
    """The PDF needs a valid password before its text can be read."""


def split_chunks(text, source):
    """Split a section into overlapping passages, retaining its layout and lines."""
    words = list(re.finditer(r"\S+", text))
    chunks = []
    for start in range(0, len(words), CHUNK_SIZE - CHUNK_OVERLAP):
        end = min(start + CHUNK_SIZE, len(words))
        passage = text[words[start].start():words[end - 1].end()]
        chunks.append({"source": source, "text": passage})
        if start + CHUNK_SIZE >= len(words):
            break
    return chunks


def ocr_options():
    """Find the optional local OCR language files."""
    tessdata = os.environ.get("TESSDATA_PREFIX")
    if not tessdata and WORKSPACE_TESSDATA.is_dir():
        tessdata = str(WORKSPACE_TESSDATA)
    return {
        "language": os.environ.get("PDF_OCR_LANGUAGE", "eng"),
        "tessdata": tessdata,
    }


def scan_text(page):
    """Read a scanned page using macOS Vision when available, otherwise Tesseract."""
    vision = os.environ.get("DOCUMENT_QA_VISION_OCR", str(WORKSPACE_VISION_OCR))
    if Path(vision).is_file() and ocr_options()["language"] == "eng":
        try:
            with tempfile.TemporaryDirectory(prefix="document-qa-ocr-") as directory:
                image_path = Path(directory) / "scan.png"
                page.get_pixmap(dpi=180, alpha=False).save(image_path)
                result = subprocess.run(
                    [vision, str(image_path)],
                    capture_output=True,
                    check=False,
                    timeout=45,
                )
                recognized = result.stdout.decode("utf-8", errors="replace").strip()
                if result.returncode == 0 and recognized:
                    return recognized
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            pass

    recognized = page.get_textpage_ocr(dpi=200, full=True, **ocr_options())
    return page.get_text(textpage=recognized)


def pdf_text(page, table_rectangles=()):
    """Keep PDF text blocks together, including wrapped field values and titles."""
    blocks = [block for block in page.get_text("blocks", sort=False) if block[6] == 0]
    print_footer = any(
        block[1] > page.rect.height * 0.9
        and re.search(r"\bPage\s+\d+\s+of\s+\d+\b|\b\d+/\d+\b", block[4], re.IGNORECASE)
        and re.search(r"https?://|about:blank", block[4])
        for block in blocks
    )

    content = []
    previous = None
    for block in blocks:
        x0, y0, _, y1, raw, *_ = block
        rectangle = pymupdf.Rect(block[:4])
        area = rectangle.get_area()
        raw_words = set(re.findall(r"\w+", raw.casefold()))
        if area and any(
            (rectangle & table).get_area() / area >= 0.85 and raw_words <= covered_words
            for table, covered_words in table_rectangles
        ):
            continue
        # Browser-generated print headers and footers are separate from the document body.
        if print_footer and y0 < page.rect.height * 0.06:
            raw = re.sub(
                r"\d{1,2}/\d{1,2}/\d{2,4},\s*\d{1,2}:\d{2}\s*(?:AM|PM)?",
                "",
                raw,
                flags=re.IGNORECASE,
            )
        if print_footer and y0 > page.rect.height * 0.9 and re.search(r"https?://|about:blank", raw):
            continue

        text = " ".join(raw.split())
        text = "".join(character for character in text if not 0xE000 <= ord(character) <= 0xF8FF)
        if not text.strip():
            continue

        # If successive blocks wrap down the same narrow column, keep them together.
        if previous and abs(x0 - previous[0]) <= 8 and -2 <= y0 - previous[1] <= 8:
            content[-1] += " " + text
        else:
            content.append(text)
        previous = (x0, y1)

    return "\n".join(content)


def structured_table(rows, source, header=None, heading=""):
    """Keep table rows intact and include their labels and exact row count."""
    rows = [[" ".join((cell or "").split()) for cell in row] for row in rows]
    rows = [row for row in rows if any(row)]
    if not rows:
        return []

    if header:
        header = [" ".join((cell or "").split()) for cell in header]
        if rows[0] == header:
            rows = rows[1:]
    if not rows:
        return []

    columns = f"Columns: {' | '.join(header)}\n" if header else ""
    prefix = (f"Table heading: {heading}\n" if heading else "") + f"{columns}Total data rows: {len(rows)}\n"
    date_counts = {}
    if header:
        for column, label in enumerate(header):
            if "date" not in label.casefold():
                continue
            values = [row[column] for row in rows if column < len(row)]
            dated = sum(bool(re.search(
                r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b"
                r"|\b\d{1,2}\s+[A-Za-z]{3,}\s+\d{4}\b",
                value,
            )) for value in values)
            pending = sum(
                not value.strip() or bool(re.search(r"not announced|not scheduled|pending|\btbd\b", value, re.IGNORECASE))
                for value in values
            )
            if dated and dated + pending == len(rows):
                prefix += f"{label}: {dated} rows with a stated date, {pending} rows pending.\n"
                date_counts[label] = (dated, pending)
    table = {"columns": header or [], "rows": rows, "date_counts": date_counts, "heading": heading}
    chunks = []
    lines = [prefix]
    word_count = len(prefix.split())
    for number, row in enumerate(rows, start=1):
        if header:
            cells = [
                f"{header[column] if column < len(header) and header[column] else f'Column {column + 1}'}: {value}"
                for column, value in enumerate(row)
                if value
            ]
        else:
            cells = [f"Column {column + 1}: {value}" for column, value in enumerate(row) if value]
        line = f"Row {number}: {' | '.join(cells)}"
        if word_count + len(line.split()) > CHUNK_SIZE and len(lines) > 1:
            chunks.append({"source": source, "text": "\n".join(lines), "table": table})
            lines = [prefix]
            word_count = len(prefix.split())
        lines.append(line)
        word_count += len(line.split())

    chunks.append({"source": source, "text": "\n".join(lines), "table": table})
    return chunks


def embedded_table_header(row, following):
    """Recognize the heading of a nested data table within a larger PDF grid."""
    labels = [cell for cell in row if cell]
    if len(labels) < 3 or len(labels) < len(row) / 2 or not following:
        return False

    # Serial-number headings are especially strong evidence of a row-based subtable.
    first = row[0].casefold().strip()
    if first in SERIAL_HEADERS:
        return bool(re.fullmatch(r"\d+[.)]?", following[0].strip()))
    if first in {"date", "date/time", "date / time", "date and time", "slot", "slot no", "slot number"} and re.search(
        r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\s*\d{4})\b", following[0]
    ):
        return True

    label_count = sum(bool(re.fullmatch(
        r"(?:name|(?:passenger|student|customer|employee) name|age(?: gender)?|gender|"
        r"(?:booking|current|payment|exam) status|status|food choice|(?:exam|order|departure|arrival) date|"
        r"date|(?:course|product|item) (?:code|name|description)|description|"
        r"slot (?:no\.?|number)|(?:[\w&.-]+\s*-\s*)?subject|department|section|"
        r"(?:seat|coach|berth)(?: no\.?| number)?|quantity|amount|price|total|address|phone)",
        label.casefold(),
    )) for label in labels)
    return label_count >= 3 and label_count >= len(labels) * 0.6


def grid_table_chunks(rows, source, header=None, heading=""):
    """Split a compound PDF grid into sections with their own column headings."""
    rows = [[" ".join((cell or "").split()) for cell in row] for row in rows]
    rows = [row for row in rows if any(row)]
    if not rows:
        return []

    if header:
        header = [" ".join((cell or "").split()) for cell in header]
        nonempty = [label for label in header if label]
        two_column_header = len(header) == 2 and all(header) and (
            header[0].casefold() in {"id", "feature", "item", "parameter", "key", "field", "requirement", "name", "label", "test id"}
            and header[1].casefold() in {"requirement", "description", "value", "definition", "status", "details", "result", "remarks", "answer"}
        )
        # A sparse first row containing merged route/summary cells is not a header.
        if not two_column_header and (len(nonempty) < 3 or len(nonempty) < len(header) * 0.6):
            header = None
        elif rows[0] == header:
            rows = rows[1:]

    sections = []
    current_header = header
    current_heading = heading
    current_rows = []
    for index, row in enumerate(rows):
        following = rows[index + 1] if index + 1 < len(rows) else []
        if embedded_table_header(row, following):
            section_heading = current_heading
            if current_rows and sum(bool(cell) for cell in current_rows[-1]) == 1:
                section_heading = next(cell for cell in current_rows[-1] if cell)
            if current_rows:
                sections.append((current_header, current_rows, current_heading))
            current_header = row
            current_heading = section_heading
            current_rows = []
        else:
            # A merged, single-cell section title ends the preceding row table.
            if (
                current_header and row[0] and sum(bool(cell) for cell in row) == 1 and current_rows
                and (
                    (current_header[0].casefold() in SERIAL_HEADERS and not re.fullmatch(r"\d+[.)]?", row[0]))
                    or (following and index + 2 < len(rows) and embedded_table_header(following, rows[index + 2]))
                )
            ):
                sections.append((current_header, current_rows, current_heading))
                current_header = None
                current_heading = heading
                current_rows = []
            current_rows.append(row)
    if current_rows:
        sections.append((current_header, current_rows, current_heading))

    chunks = []
    for number, (labels, section_rows, section_heading) in enumerate(sections, start=1):
        section_source = f"{source}, Section {number}" if len(sections) > 1 else source
        chunks.extend(structured_table(section_rows, section_source, labels, section_heading))
    return chunks


def table_heading(page, rectangle):
    """Find a nearby heading above the table, which distinguishes similar tables."""
    candidates = []
    for block in page.get_text("blocks"):
        if block[6] != 0:
            continue
        gap = rectangle.y0 - block[3]
        text = " ".join(block[4].split())
        if 0 <= gap <= 55 and len(text) <= 180 and block[2] >= rectangle.x0 and block[0] <= rectangle.x1:
            candidates.append((gap, text))
    return min(candidates)[1] if candidates else ""


def expand_vertical_merges(table, rows):
    """Copy values from actual vertically merged cells into their continuation rows."""
    previous = {}
    for row_number, grid_row in enumerate(table.rows):
        if row_number >= len(rows):
            break
        for column, cell in enumerate(grid_row.cells):
            if column >= len(rows[row_number]):
                continue
            if cell is not None:
                previous[column] = (pymupdf.Rect(cell), rows[row_number][column])
            elif column in previous:
                rectangle, value = previous[column]
                if value and rectangle.y0 < grid_row.bbox[1] - 0.5 and rectangle.y1 >= grid_row.bbox[3] - 0.5:
                    rows[row_number][column] = value
    return rows


def pdf_tables(page, source):
    """Extract grid tables without duplicating the same text in the page body."""
    chunks = []
    rectangles = []
    if len(page.get_drawings()) < 6:
        return chunks, rectangles

    try:
        tables = page.find_tables(vertical_strategy="lines", horizontal_strategy="lines").tables
    except (RuntimeError, ValueError):
        return chunks, rectangles

    for number, table in enumerate(sorted(tables, key=lambda item: item.bbox[1]), start=1):
        rows = expand_vertical_merges(table, table.extract())
        if table.col_count < 2 or len(rows) < 2:
            continue
        # Two-column label/value tables do not necessarily have a header row.
        header = table.header.names if table.col_count >= 3 else None
        table_chunks = grid_table_chunks(
            rows, f"{source}, Table {number}", header, table_heading(page, pymupdf.Rect(table.bbox))
        )
        if table_chunks:
            chunks.extend(table_chunks)
            cell_text = " ".join(cell or "" for row in rows for cell in row)
            covered_words = set(re.findall(r"\w+", cell_text.casefold()))
            rectangles.append((pymupdf.Rect(table.bbox), covered_words))
    return chunks, rectangles


def pdf_image_text(page, image):
    """OCR a single embedded image, including small document headers and logos."""
    rectangle = pymupdf.Rect(image["bbox"]) & page.rect
    if rectangle.width < 40 or rectangle.height < 16:
        return ""

    pixmap = page.get_pixmap(dpi=300, clip=rectangle, alpha=False)
    with pymupdf.open("pdf", pixmap.pdfocr_tobytes(**ocr_options())) as recognized:
        recognized_page = recognized[0]
        if rectangle.width >= rectangle.height * 4:
            # Wide logos and banners often contain a symbol in one column and
            # a wrapped organization name in another. Keep aligned lines together.
            groups = []
            for block in recognized_page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    start = line["bbox"][0]
                    text = " ".join(" ".join(span["text"] for span in line["spans"]).split())
                    group = next((item for item in groups if abs(item["x"] - start) <= 10), None)
                    if group is None:
                        group = {"x": start, "lines": []}
                        groups.append(group)
                    group["lines"].append(text)
            text_groups = []
            for group in groups:
                line_text = " ".join(group["lines"])
                if len(re.findall(r"\b[A-Za-z]{4,}\b", line_text)) >= 2 or re.match(
                    r"^[A-Z]{2,4}\s+[A-Z]{4,}", line_text
                ):
                    text_groups.append(line_text)
            text = "\n".join(text_groups) or recognized_page.get_text()
        else:
            text = recognized_page.get_text()
    # A lone recognized word on a photo, icon, or signature is often OCR noise.
    if len(re.findall(r"\b[A-Za-z]{3,}\b", text)) < 2:
        return ""
    return text.strip()


def load_pdf(path, password, progress):
    chunks = []
    notices = []

    with pymupdf.open(path) as document:
        if document.needs_pass and not (password and document.authenticate(password)):
            raise PDFPasswordRequired("Enter the correct PDF password to open this file.")

        for page_number, page in enumerate(document, start=1):
            progress(f"Reading PDF page {page_number} of {len(document)}...")
            source = f"Page {page_number}"
            native_text = page.get_text()
            if not native_text.strip():
                try:
                    chunks.extend(split_chunks(scan_text(page), source))
                except (RuntimeError, ValueError) as error:
                    notices.append(f"Page {page_number}: image text could not be read ({error}).")
                continue

            for image_number, image in enumerate(page.get_image_info(), start=1):
                try:
                    text = pdf_image_text(page, image)
                    chunks.extend(split_chunks(text, f"{source}, Image {image_number}"))
                except (RuntimeError, ValueError) as error:
                    notices.append(f"{source}, Image {image_number}: text could not be read ({error}).")

            table_chunks, table_rectangles = pdf_tables(page, source)
            chunks.extend(table_chunks)
            chunks.extend(split_chunks(pdf_text(page, table_rectangles), source))

    return chunks, notices


def read_word(path):
    """Read modern DOCX files, or convert legacy DOC files locally on macOS."""
    if path.suffix.lower() == ".docx":
        return Document(path)

    converter = shutil.which("textutil")
    if not converter:
        raise ValueError("Legacy .doc files require macOS textutil. Save the file as .docx on other systems.")

    try:
        result = subprocess.run(
            [converter, "-convert", "docx", "-stdout", str(path)],
            capture_output=True,
            check=False,
            timeout=120,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("The legacy Word conversion took too long. Try saving the file as .docx.") from error
    if result.returncode or not result.stdout:
        raise ValueError("This legacy Word file could not be converted. Try saving it as .docx.")
    return Document(io.BytesIO(result.stdout))


def paragraph_chunks(group):
    if not group:
        return []
    first, last = group[0][0], group[-1][0]
    label = f"Paragraph {first}" if first == last else f"Paragraphs {first}–{last}"
    return split_chunks("\n".join(text for _, text in group), label)


def load_word(path, progress):
    progress("Reading Word document...")
    try:
        document = read_word(path)
    except (OSError, ValueError):
        raise
    except Exception as error:
        raise ValueError("This Word document could not be opened. It may be damaged or encrypted.") from error

    chunks = []
    notices = []
    group = []
    word_count = 0
    paragraph_number = 0
    table_number = 0
    preceding_text = ""
    for item in document.iter_inner_content():
        if isinstance(item, Paragraph):
            paragraph_number += 1
            if item.text.strip():
                preceding_text = item.text.strip()
                group.append((paragraph_number, item.text))
                word_count += len(item.text.split())
            if word_count >= CHUNK_SIZE:
                chunks.extend(paragraph_chunks(group))
                group = []
                word_count = 0
        elif isinstance(item, Table):
            chunks.extend(paragraph_chunks(group))
            group = []
            word_count = 0
            table_number += 1
            rows = [[cell.text for cell in row.cells] for row in item.rows]
            if rows:
                heading = preceding_text if len(preceding_text) <= 180 else ""
                chunks.extend(grid_table_chunks(rows, f"Table {table_number}", rows[0], heading))

    chunks.extend(paragraph_chunks(group))

    seen_text = set()
    for section_number, section in enumerate(document.sections, start=1):
        for label, container in (("Header", section.header), ("Footer", section.footer)):
            text = "\n".join(paragraph.text for paragraph in container.paragraphs).strip()
            if text and text not in seen_text:
                seen_text.add(text)
                chunks.extend(split_chunks(text, f"{label} {section_number}"))

    image_number = 0
    for item in document.part.related_parts.values():
        if not item.content_type.startswith("image/"):
            continue
        image_number += 1
        progress(f"Reading Word image {image_number}...")
        try:
            image = pymupdf.Pixmap(item.blob)
            if image.colorspace and image.colorspace.n != 3:
                image = pymupdf.Pixmap(pymupdf.csRGB, image)
            if image.alpha:
                image = pymupdf.Pixmap(image, 0)
            with pymupdf.open("pdf", image.pdfocr_tobytes(**ocr_options())) as recognized:
                text = recognized[0].get_text(sort=True)
            chunks.extend(split_chunks(text, f"Embedded image {image_number}"))
        except (RuntimeError, ValueError) as error:
            notices.append(f"Word image {image_number}: text could not be read ({error}).")

    return chunks, notices


def load_document(path, password=None, progress=lambda message: None):
    """Return local text passages and any extraction warnings."""
    path = Path(path).expanduser()
    if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError("Choose an existing PDF, DOCX, or DOC file.")

    if path.suffix.lower() == ".pdf":
        chunks, notices = load_pdf(path, password, progress)
    else:
        chunks, notices = load_word(path, progress)

    if not chunks:
        detail = f" {notices[0]}" if notices else ""
        raise ValueError("No readable document text was found." + detail)

    return chunks, notices
