"""Find relevant passages using local semantic search and keyword matching."""

import math
import os
import re
import calendar
from datetime import date
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding


EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
WORKSPACE_CACHE = Path(__file__).resolve().parents[2] / "work" / "embeddings"
TOP_K = 6
SHORT_DOCUMENT_WORDS = 1200

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "can", "do", "does", "explain",
    "for", "from", "how", "i", "in", "is", "it", "me", "of", "on", "or",
    "please", "tell", "that", "the", "this", "to", "was", "were", "what",
    "when", "where", "which", "who", "why", "will", "with", "you",
}


def date_keys(text):
    """Normalize numeric and written dates to the same searchable key."""
    months = {
        label.casefold(): number
        for number in range(1, 13)
        for label in (calendar.month_name[number], calendar.month_abbr[number])
    }
    keys = set()

    def add(year, month, day):
        try:
            keys.add(date(int(year), int(month), int(day)).isoformat())
        except (ValueError, TypeError):
            pass

    for year, month, day in re.findall(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b", text):
        add(year, month, day)
    for day, month, year in re.findall(r"\b(\d{1,2})[-/.](\d{1,2})[-/.]\s*(\d{4})\b", text):
        add(year, month, day)
    for day, month, year in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s*,?\s*(\d{4})\b", text, flags=re.I):
        add(year, months.get(month.casefold()), day)
    for month, day, year in re.findall(r"\b([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?\s*,?\s*(\d{4})\b", text, flags=re.I):
        add(year, months.get(month.casefold()), day)
    return keys


def time_keys(text):
    """Represent written times and digital clock times consistently."""
    keys = set()
    for hour, minute, period in re.findall(r"\b(\d{1,2})(?:[.:](\d{2}))?\s*(am|pm)\b", text, flags=re.I):
        hour = int(hour) % 12 + (12 if period.casefold() == "pm" else 0)
        keys.add(f"{hour:02d}:{int(minute or 0):02d}")
    for hour, minute in re.findall(r"\b(\d{2}):(\d{2})(?::\d{2})?\b(?!\s*(?:am|pm))", text, flags=re.I):
        if int(hour) < 24 and int(minute) < 60:
            keys.add(f"{int(hour):02d}:{int(minute):02d}")
    return keys


def keywords(text):
    words = set(re.findall(r"[^\W_]+", text.lower())) - STOP_WORDS
    words.update(f"date:{value}" for value in date_keys(text))
    words.update(f"time:{value}" for value in time_keys(text))
    return words


def overview_question(question):
    """Recognize a question about the whole document, including informal wording."""
    text = question.casefold().rstrip("?! .")
    return bool(
        re.search(r"\b(?:what is|what's) (?:this|the) (?:pdf|document|file|book) (?:about|abt)\b", text)
        or re.search(r"\bwhat (?:project|topic|subject|course) is (?:this|the)(?:\s+\w+){0,3}\s+(?:pdf|document|file|book|notes?)\s+(?:about|abt)\b", text)
        or re.search(r"\bwhat (?:project|topic|subject|course) is described in (?:this|the) (?:pdf|document|file|book|notes?)\b", text)
        or re.search(r"\btell me about (?:this|the) (?:pdf|document|file|book)\b", text)
        or text in {"summary", "summarize", "summarise", "overview", "what is this", "what's this", "whats this"}
        or re.search(r"\b(?:summary|overview) of (?:this|the) (?:pdf|document|file|book)\b", text)
        or re.search(r"\b(?:summarize|summarise) (?:this|the|entire) (?:pdf|document|file|book)\b", text)
    )


@lru_cache(maxsize=1)
def embedding_model():
    """Load the cached embedding model. No document text goes online."""
    cache_dir = os.environ.get("FASTEMBED_CACHE_PATH")
    if not cache_dir:
        cache_dir = str(WORKSPACE_CACHE if WORKSPACE_CACHE.is_dir() else Path(__file__).parent / ".embeddings")
    return TextEmbedding(
        EMBEDDING_MODEL,
        cache_dir=cache_dir,
        threads=2,
        local_files_only=True,
    )


class SearchIndex:
    def __init__(self, chunks, progress=lambda message: None):
        self.chunks = chunks
        self.words = [keywords(chunk["text"]) for chunk in chunks]
        self.document_frequency = Counter(word for words in self.words for word in words)
        self.warning = ""
        self.vectors = None

        progress(f"Indexing {len(chunks)} passages for semantic search...")
        try:
            self.vectors = np.array(
                list(embedding_model().embed([chunk["text"] for chunk in chunks])),
                dtype=np.float32,
            )
        except (OSError, ValueError, RuntimeError) as error:
            self.warning = f"Local embedding model unavailable. Keyword search only ({error})."

    def rank(self, question):
        """Combine semantic similarity and weighted keyword overlap."""
        question_words = keywords(question)
        weights = {
            word: 1 + math.log((len(self.words) + 1) / (self.document_frequency[word] + 1))
            for word in question_words
        }
        total_weight = sum(weights.values()) or 1

        lexical_scores = np.array([
            sum(weights[word] for word in question_words & words) / total_weight
            for words in self.words
        ])
        if self.vectors is None:
            scores = lexical_scores
            indices = np.argsort(-scores, kind="stable")
            return [self.chunks[index] for index in indices[:TOP_K] if scores[index] > 0]

        query_vector = next(embedding_model().query_embed(question))
        # FastEmbed supplies normalized vectors, so the dot product is cosine similarity.
        similarity = self.vectors @ query_vector
        scores = 0.7 * similarity + 0.3 * lexical_scores
        indices = np.argsort(-scores, kind="stable")
        return [self.chunks[index] for index in indices[:TOP_K]]

    def passages(self, question):
        """Use all text for a short document, or rank passages for a large one."""
        if sum(len(chunk["text"].split()) for chunk in self.chunks) <= SHORT_DOCUMENT_WORDS:
            return self.chunks

        broad_question = overview_question(question)
        if broad_question:
            # Keep the opening title and key data, then sample the remaining pages.
            first_count = min(TOP_K // 2, len(self.chunks))
            positions = list(range(first_count))
            remaining = len(self.chunks) - first_count
            if remaining:
                positions.extend(np.linspace(
                    first_count, len(self.chunks) - 1, min(TOP_K - first_count, remaining), dtype=int
                ))
            return [self.chunks[index] for index in positions]

        return self.rank(question)
