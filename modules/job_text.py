"""Shared job-embedding text logic: skill/language extraction and the embedding text format.

Imported by notebooks/encode_mpnet_lean.py and notebooks/02_embeddings.ipynb so the two can't
define this differently and silently drift apart -- a mismatch here once produced a cached
encoding built from a stale skill_dictionary.py that the notebook couldn't detect.
"""
import hashlib
import re

import pandas as pd
import spacy

from modules.skill_dictionary import (
    SKILLS, ALIASES, CASE_SENSITIVE, LANGUAGES, LANGUAGE_ALIASES, build_matcher, extract_terms,
)

# ------------------------------------------------ company / benefits section filter
# Skills mentioned only in the company introduction or the benefits list are not
# requirements (e.g. "a one-stop solution to all your online marketing needs"), so job
# skills are extracted from the posting without those sections. Detection uses the line
# breaks kept in description_display.
_SKIP_HEADING = re.compile(
    r"^(?:company(?: overview| profile| description| background| info(?:rmation)?)?|the company|"
    r"our company|about (?:us|the company|our company|our client)|who we are|"
    r"about (?!(?:the |this |your )?(?:role|job|position|you|candidate|team|opportunity|"
    r"responsibilities|requirements)\b)[a-z0-9&.,'()\- ]{2,40}|"
    r"(?:employee |our |staff )?benefits?|perks(?: (?:and|&) benefits)?|what we offer|why join us\??|"
    r"remuneration(?: (?:and|&) benefits)?|compensation (?:and|&) benefits)$",
    re.IGNORECASE,
)
_SECTION_HEADING = re.compile(
    r"^(?:(?:key |main |job |your |the )?(?:responsibilit(?:y|ies)|duties|requirements?|"
    r"qualifications?|description|summary|scope|role|skills?)|about (?:the |this |your )?"
    r"(?:role|job|position|you|candidate|team|opportunity)|what you(?:'|’)?ll do|"
    r"what (?:we(?:'|’)?re looking for|you(?:'|’)?ll need|you need)|who (?:you are|we(?:'|’)?re looking for)|"
    r"job (?:highlights|overview|scope)|you will|to be successful|preferred|nice to have|"
    r"requirements? (?:and|&) qualifications?)\b",
    re.IGNORECASE,
)


def _heading_text(line: str) -> str:
    return re.sub(r"[\s:：\-–]+$", "", line.strip().lstrip("•*#-– ").strip())


def _is_any_heading(line: str) -> bool:
    """A line that starts a new section: a known section name, or a short line ending with
    ':' or written in capitals. Title-case-only lines don't count (benefit bullets such as
    'Medical Insurance' must not end a benefits section early)."""
    raw = line.strip()
    text = _heading_text(raw)
    if not text or len(text) > 60 or len(text.split()) > 7 or text.endswith("."):
        return False
    return bool(_SECTION_HEADING.match(text) or _SKIP_HEADING.match(text)
                or raw.endswith((":", "：")) or (text.isupper() and len(text) > 3))


def requirement_text(display: str, fallback: str = "") -> str:
    """Posting text without company-introduction and benefits sections, whitespace-collapsed.
    Falls back to the full text when no such section is found, or when filtering would
    remove most of the posting (the heading detection probably misfired)."""
    if not isinstance(display, str) or not display.strip():
        return " ".join(str(fallback or "").split())
    full = " ".join(display.split())
    kept, skipping, removed = [], False, False
    for line in display.split("\n"):
        text = _heading_text(line)
        if text and len(text) <= 60 and _SKIP_HEADING.match(text):
            skipping, removed = True, True
            continue
        if skipping and _is_any_heading(line):
            skipping = False
        if not skipping:
            kept.append(line)
    if not removed:
        return full
    filtered = " ".join(" ".join(kept).split())
    return filtered if len(filtered) >= 0.3 * len(full) else full


def extract_skills_and_languages(jobs: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of jobs with 'skills' and 'languages' columns added (";"-joined, sorted),
    matched against the current modules/skill_dictionary.py. Company-introduction and
    benefits sections are excluded first (see requirement_text)."""
    nlp = spacy.load("en_core_web_sm", disable=["tagger", "parser", "ner", "lemmatizer", "attribute_ruler"])
    skill_matcher = build_matcher(nlp, SKILLS, ALIASES, CASE_SENSITIVE)
    language_matcher = build_matcher(nlp, LANGUAGES, LANGUAGE_ALIASES)

    display = jobs["description_display"] if "description_display" in jobs else jobs["descriptions"]
    descriptions = [requirement_text(d, f) for d, f in zip(display.tolist(), jobs["descriptions"].tolist())]
    jobs = jobs.copy()
    jobs["skills"] = ["; ".join(sorted(extract_terms(d, nlp, skill_matcher))) for d in descriptions]
    jobs["languages"] = ["; ".join(sorted(extract_terms(d, nlp, language_matcher))) for d in descriptions]
    return jobs


def embedding_text(row) -> str:
    """Format: "{job_title}. {subcategory}. Skills: {skills}. {description}" -- title and skills
    come first because the embedding model truncates long inputs."""
    title = row["job_title"] if pd.notna(row["job_title"]) else ""
    subcategory = row["subcategory"] if pd.notna(row["subcategory"]) else ""
    description = row["descriptions"] if pd.notna(row["descriptions"]) else ""
    return f"{title}. {subcategory}. Skills: {row['skills']}. {description}"


def build_texts(jobs: pd.DataFrame) -> list[str]:
    return jobs.apply(embedding_text, axis=1).tolist()


def hash_texts(texts: list[str]) -> str:
    """Deterministic hash of the embedding texts, to detect a stale/mismatched cached encoding."""
    h = hashlib.sha256()
    for t in texts:
        h.update(t.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()