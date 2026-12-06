"""Resume parsing: extract text, skills, languages, section text and unrecognised terms from a PDF."""
from __future__ import annotations

import io
import re
from pathlib import Path

import pdfplumber
import spacy
from rapidfuzz import fuzz, process

from modules.skill_dictionary import (
    SKILLS, ALIASES, CASE_SENSITIVE, LANGUAGES, LANGUAGE_ALIASES, build_matcher, extract_terms,
)

_FUZZY_CUTOFF = 88
_STRIP_BULLET = re.compile(r"^[-•*•\s]+")
_STRIP_LEADING = re.compile(
    r"^(the|a|an|our|your|their|this|that|any|"
    r"strong|good|solid|excellent|basic|advanced|proficient|working)\s+"
)
_COLLAPSE_WS = re.compile(r"\s+")

_nlp = spacy.load("en_core_web_sm", disable=["ner", "lemmatizer"])
_skill_matcher = build_matcher(_nlp, SKILLS, ALIASES, CASE_SENSITIVE)
_language_matcher = build_matcher(_nlp, LANGUAGES, LANGUAGE_ALIASES)

_SKILL_VOCAB = {**{s: s for s in SKILLS}, **ALIASES}
_LANGUAGE_VOCAB = {**{l: l for l in LANGUAGES}, **LANGUAGE_ALIASES}

_SECTION_HEADINGS: dict[str, str | None] = {
    "education": "education",
    "academic background": "education",
    "educational background": "education",
    "qualifications": "education",
    "experience": "experience",
    "work experience": "experience",
    "work experiences": "experience",
    "professional experience": "experience",
    "employment history": "experience",
    "work history": "experience",
    "internship": "experience",
    "internships": "experience",
    "internship experience": "experience",
    "part-time experience": "experience",
    "projects": "projects",
    "academic projects": "projects",
    "personal projects": "projects",
    "project experience": "projects",
    "project experiences": "projects",
    "projects experiences": "projects",
    "summary": None,
    "objective": None,
    "objectives": None,
    "career objective": None,
    "profile": None,
    "professional profile": None,
    "skills": None,
    "technical skills": None,
    "core skills": None,
    "soft skills & tools": None,
    "tools": None,
    "certifications": None,
    "certificates": None,
    "license & certification": None,
    "awards": None,
    "achievements": None,
    "awards and achievements": None,
    "awards and certificate": None,
    "activities": None,
    "extracurricular activities": None,
    "leadership experiences": None,
    "references": None,
    "reference": None,
    "languages": None,
    "language": None,
    "contact": None,
    "socials": None,
    "personal information": None,
    "personal details": None,
    "interests": None,
    "hobbies": None,
    "publications": None,
    "volunteer experience": None,
    "volunteering": None,
    "volunteering experiences": None,
}
_HEADING_PATTERN = re.compile(
    r"^\s*(" + "|".join(re.escape(h) for h in sorted(_SECTION_HEADINGS, key=len, reverse=True)) + r")\s*:?\s*$",
    re.IGNORECASE,
)

_MONTH_YEAR = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}"
_DATE_RANGE_AT_END = re.compile(
    rf"{_MONTH_YEAR}\s*(?:-|–|—|to)\s*(?:{_MONTH_YEAR}|Present|Current)\s*$", re.IGNORECASE,
)


def _starts_new_entry(line: str) -> bool:
    """True if `line` ends with a date range -- catches entries with no blank line between them."""
    return bool(_DATE_RANGE_AT_END.search(line.strip()))


def _extract_text(pdf_bytes_or_path: str | Path | bytes) -> str:
    """Any failure to open or read the PDF is raised as ValueError, same as the "no text" case."""
    source = io.BytesIO(pdf_bytes_or_path) if isinstance(pdf_bytes_or_path, bytes) else pdf_bytes_or_path
    try:
        with pdfplumber.open(source) as pdf:
            pages = [page.extract_text() or "" for page in pdf.pages]
    except ValueError:
        raise
    except Exception as e:
        raise ValueError("This PDF could not be read.") from e
    return "\n".join(pages).strip()


def _extract_sections(text: str) -> dict[str, list[str]]:
    """Split text into {"education": [...], "experience": [...], "projects": [...]} entry blocks
    by section heading, with a new entry starting at a blank line or a date-range line."""
    sections: dict[str, list[str]] = {"education": [], "experience": [], "projects": []}
    current: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        if current and buffer:
            block = "\n".join(buffer).strip()
            if block:
                sections[current].append(block)

    for line in text.splitlines():
        m = _HEADING_PATTERN.match(line)
        if m:
            flush()
            current = _SECTION_HEADINGS[m.group(1).lower()]
            buffer = []
            continue
        if not line.strip():
            flush()
            buffer = []
            continue
        if buffer and _starts_new_entry(line):
            flush()
            buffer = []
        buffer.append(line)
    flush()
    return sections


def _fuzzy_match(term: str) -> tuple[str, str] | None:
    """(canonical_term, "skill"|"language"), or None if nothing scores above the cutoff."""
    for vocab, kind in ((_SKILL_VOCAB, "skill"), (_LANGUAGE_VOCAB, "language")):
        # fuzz.ratio, not WRatio: WRatio false-positived "malaysia" against "malaysian labor laws".
        match = process.extractOne(term, vocab.keys(), scorer=fuzz.ratio, score_cutoff=_FUZZY_CUTOFF)
        if match:
            return vocab[match[0]], kind
    return None


def _noun_chunks(doc) -> set[str]:
    """Normalised, deduplicated noun chunks: lowercase, bullets/determiners stripped, whitespace
    collapsed, short ones dropped."""
    chunks = set()
    for chunk in doc.noun_chunks:
        text = _COLLAPSE_WS.sub(" ", chunk.text.strip().lower())
        text = _STRIP_LEADING.sub("", _STRIP_BULLET.sub("", text))
        if len(text) > 2:
            chunks.add(text)
    return chunks


def _parse_text(text: str) -> dict:
    """parse_resume()'s text-analysis half, testable directly against strings without a PDF."""
    skills = set(extract_terms(text, _nlp, _skill_matcher))
    languages = set(extract_terms(text, _nlp, _language_matcher))

    chunk_doc = _nlp(text.replace("\n", ". \n"))

    unrecognised_terms = set()
    for chunk in _noun_chunks(chunk_doc):
        if chunk in skills or chunk in languages:
            continue
        match = _fuzzy_match(chunk)
        if match:
            canonical, kind = match
            (skills if kind == "skill" else languages).add(canonical)
        else:
            unrecognised_terms.add(chunk)

    sections = _extract_sections(text)

    return {
        "text": text,
        "skills": sorted(skills),
        "languages": sorted(languages),
        "education": sections["education"],
        "experience": sections["experience"],
        "projects": sections["projects"],
        "unrecognised_terms": sorted(unrecognised_terms),
    }


def parse_resume(pdf_bytes_or_path: str | Path | bytes) -> dict:
    """Raises ValueError only if no text could be extracted at all (e.g. a scanned PDF)."""
    text = _extract_text(pdf_bytes_or_path)
    if not text:
        raise ValueError(
            "No text could be extracted from this PDF. It may be a scanned image without "
            "a text layer, which this parser cannot read."
        )
    return _parse_text(text)