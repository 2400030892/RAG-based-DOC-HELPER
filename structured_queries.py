"""Exact lookups and counts over the extracted document structure."""

import re

from retrieval import date_keys, time_keys


def phrase(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def words(text):
    # Singular/plural headings such as "general holidays" and "general holiday".
    return {word[:-1] if len(word) > 4 and word.endswith("s") else word for word in phrase(text).split()}


def unique_tables(chunks):
    tables = {}
    for passage in chunks:
        if "table" in passage:
            tables.setdefault(passage["source"], {"table": passage["table"], "passages": []})["passages"].append(passage)
    return list(tables.values())


def heading_matches(question, chunks):
    question_words = words(question)
    matches = []
    for entry in unique_tables(chunks):
        heading = re.sub(r"^\s*\d+(?:\.\d+)*[.)]?\s+", "", entry["table"].get("heading", ""))
        heading_words = words(heading)
        if 2 <= len(heading_words) <= 8 and heading_words <= question_words:
            matches.append(entry)
    return matches


def answer_heading_table(question, chunks):
    """Use a named table's rows for explicit entry-count or dated-list questions."""
    entries = heading_matches(question, chunks)
    if not entries:
        return None
    text = question.casefold()
    passages = [passage for entry in entries for passage in entry["passages"]]
    if re.search(r"\b(?:how many|number of|count)\b", text) and (
        re.search(r"\b(?:entries|rows|records|items)\b", text)
        or ("listed" in text and not re.search(r"\b(?:days|hours|minutes)\b", text))
    ):
        total = sum(len(entry["table"]["rows"]) for entry in entries)
        return f"{total} entries are listed.", passages

    if re.search(r"\b(?:list|what are)\b", text) and re.search(r"\bdates?\b", text):
        output = []
        for entry in entries:
            table = entry["table"]
            if not any("date" in label.casefold() for label in table["columns"]):
                return None
            for row in table["rows"]:
                fields = [
                    f"{label}: {value}" for label, value in zip(table["columns"], row)
                    if value and phrase(label) not in {"sl no", "s no", "no", "serial number"}
                ]
                output.append(" | ".join(fields))
        if output:
            return "\n".join(f"{number}. {line}" for number, line in enumerate(output, start=1)), passages
    return None


def year_label(text):
    """Match a program year (I Year, IV Year, 2nd Year) in timetable headings."""
    match = re.search(r"\b([ivx]+|\d+)(?:st|nd|rd|th)?\s+year\b", text, re.IGNORECASE)
    if not match:
        return None
    value = match.group(1).upper()
    return {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5"}.get(value, value)


def answer_dated_column(question, chunks):
    """Return the actual cells for a dated row and an explicitly named column."""
    dates = date_keys(question)
    times = time_keys(question)
    if not dates or "column" not in question.casefold():
        return None

    query_phrase = f" {phrase(question)} "
    requested_year = year_label(question)
    results = []
    passages = []
    for entry in unique_tables(chunks):
        table = entry["table"]
        table_year = year_label(table.get("heading", ""))
        if requested_year and requested_year != table_year:
            continue
        for column, label in enumerate(table["columns"]):
            short_label = re.split(r"\s+-\s+", label, maxsplit=1)[0]
            names = [phrase(label), phrase(short_label)]
            if not any(name and f" {name} " in query_phrase for name in names):
                continue
            for row in table["rows"]:
                row_text = " ".join(row)
                if not dates <= date_keys(row_text) or (times and not times & time_keys(row_text)):
                    continue
                if column < len(row) and row[column] and not re.fullmatch(r"\*+|[-–]+", row[column]):
                    results.append(row[column])
                    passages.extend(entry["passages"])

    results = list(dict.fromkeys(results))
    if results:
        return "\n".join(f"{number}. {value}" for number, value in enumerate(results, start=1)), passages
    return None


def answer_numbered_count(question, chunks):
    """Count a sequentially numbered list only when its heading can be identified."""
    match = re.search(r"\bhow many\s+(.+?)\s+(?:are listed|are there|are included)\b", question, re.IGNORECASE)
    if not match:
        return None
    requested_heading = phrase(match.group(1))
    start = next((
        (position, line_start)
        for position, passage in enumerate(chunks)
        for line_start, line in enumerate(passage["text"].splitlines())
        if phrase(line) == requested_heading
    ), None)
    if start is None:
        return None

    first, heading_line = start
    last = 0
    passages = []
    for position, passage in enumerate(chunks[first:], start=first):
        text = passage["text"]
        if position == first:
            text = "\n".join(text.splitlines()[heading_line + 1:])
        numbers = list(re.finditer(r"(?<![\w.])(\d{1,3})[.)]\s+", text))
        advanced = False
        for index, item in enumerate(numbers):
            number = int(item.group(1))
            if number == last + 1:
                last = number
                advanced = True
            elif number == 1 and last >= 2 and (advanced or index > 0):
                # A new numbered section began. Earlier duplicate rows can be
                # caused by overlapping retrieval chunks.
                if advanced:
                    passages.append(passage)
                return (f"{last} {requested_heading} are listed.", passages) if passages else None
            elif number > last + 1:
                return (f"{last} {requested_heading} are listed.", passages) if last >= 2 and passages else None
        if advanced:
            passages.append(passage)
        elif last >= 2:
            break
    return (f"{last} {requested_heading} are listed.", passages) if last >= 2 and passages else None


def answer_heading_identifier(question, chunks):
    """Read an isolated acronym-number label such as CO3 from a document heading."""
    match = re.search(r"\b([A-Za-z]{2,5})\s+(?:number|label)\b", question)
    if not match or "heading" not in question.casefold():
        return None
    identifier = match.group(1).upper()
    found = {}
    for passage in chunks:
        for number in re.findall(rf"(?im)^\s*{re.escape(identifier)}\s*(\d{{1,3}})\s*$", passage["text"]):
            found.setdefault(f"{identifier}{number}", []).append(passage)
    if len(found) == 1:
        value, passages = next(iter(found.items()))
        return value, passages
    return None


def answer_literal_endpoint(question, chunks):
    """Return a uniquely matched HTTP request exactly as printed in the document."""
    if not re.search(r"\bexact\b", question, re.I) or not re.search(r"\b(?:endpoint|url|route)\b", question, re.I):
        return None
    if re.search(r"\b(?:all|every|each|list)\b", question, re.I):
        return None

    named_method = re.search(r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b", question)
    method = named_method.group(1) if named_method else None
    if method is None and re.search(r"\bdelete\b", question, re.I):
        method = "DELETE"
    query_words = words(question) - {
        "what", "which", "is", "the", "exact", "http", "method", "full", "endpoint",
        "url", "route", "get", "post", "put", "patch", "delete", "download", "for", "to",
    }

    candidates = {}
    for passage in chunks:
        for match in re.finditer(r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(https?://[^\s<>]+|/[^\s<>]+)", passage["text"]):
            verb, url = match.groups()
            if method and verb != method:
                continue
            url = url.rstrip(".,;")
            path = re.sub(r"^https?://[^/]+", "", url)
            score = len(query_words & words(path))
            if score:
                candidates[(verb, url)] = (score, passage)

    if not candidates:
        return None
    best_score = max(score for score, _ in candidates.values())
    matches = [(request, passage) for request, (score, passage) in candidates.items() if score == best_score]
    if len(matches) == 1:
        (verb, url), passage = matches[0]
        return f"{verb} {url}", [passage]
    return None


def answer_config_port(question, chunks):
    """Read an explicitly configured port when the named service is unambiguous."""
    if not re.search(r"\b(?:source code|configuration|properties)\b", question, re.I):
        return None
    subject = re.search(
        r"\bport\b.*?\b(?:for|of)\s+(?:the\s+)?(.+?)(?:\s+(?:in|from)\b|[?!.]|$)",
        question,
        re.I,
    )
    if not subject:
        return None
    entity = phrase(subject.group(1))
    if not entity:
        return None

    ports = {}
    for passage in chunks:
        for match in re.finditer(r"\bserver\s*[.\s]*port\s*[:=]\s*(\d{2,5})\b", passage["text"], re.I):
            preceding = phrase(passage["text"][max(0, match.start() - 250):match.start()])
            if f" {entity} " in f" {preceding} ":
                ports[match.group(1)] = passage

    if len(ports) == 1:
        value, passage = next(iter(ports.items()))
        return f"{subject.group(1).strip()} is configured on port {value}.", [passage]
    return None
