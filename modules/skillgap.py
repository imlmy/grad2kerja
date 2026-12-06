"""Check Skill Match: compare a resume's skills and languages with a job's."""
from __future__ import annotations

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import APIError, AuthenticationError, OpenAI

from modules.skill_dictionary import ALIASES, LANGUAGE_ALIASES, normalise_terms, skill_type

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=True)

DEFAULT_MODEL = "gpt-4o-mini"
EXPLAIN_TIMEOUT = 20


def check_skill_match(
    resume_skills: list[str],
    job_skills: list[str],
    resume_languages: list[str] | None = None,
    job_languages: list[str] | None = None,
) -> dict:
    """Compare a resume against one job's skills and languages. Soft skills and languages are
    reported separately and never count toward match_pct. match_pct is None if the job has no
    non-soft skills, 0.0 if the resume has none."""
    resume_skills = normalise_terms(resume_skills, ALIASES)
    job_skills = normalise_terms(job_skills, ALIASES)
    resume_languages = normalise_terms(resume_languages, LANGUAGE_ALIASES)
    job_languages = normalise_terms(job_languages, LANGUAGE_ALIASES)

    job_lang_set = set(job_languages or [])
    resume_lang_set = set(resume_languages or [])
    matched_languages = sorted(resume_lang_set & job_lang_set)
    missing_languages = sorted(job_lang_set - resume_lang_set)

    job_soft = {s for s in (job_skills or []) if skill_type(s) == "soft"}
    resume_soft = {s for s in (resume_skills or []) if skill_type(s) == "soft"}
    soft_skills_required = sorted(job_soft)
    soft_skills_listed = sorted(job_soft & resume_soft)

    def _by_type(skills) -> dict[str, list[str]]:
        skills = set(skills)
        return {
            "software": sorted(s for s in skills if skill_type(s) == "software"),
            "technical": sorted(s for s in skills if skill_type(s) == "technical"),
        }

    job_non_soft = {s for s in (job_skills or []) if skill_type(s) != "soft"}

    if not job_non_soft:
        message = (
            "This posting's required skills are all soft skills, shown separately below."
            if job_skills else "This posting doesn't list specific skills we can recognise."
        )
        return {
            "matched": [],
            "missing": [],
            "match_pct": None,
            "matched_languages": matched_languages,
            "missing_languages": missing_languages,
            "soft_skills_required": soft_skills_required,
            "soft_skills_listed": soft_skills_listed,
            "matched_by_type": _by_type([]),
            "missing_by_type": _by_type([]),
            "message": message,
        }

    if not resume_skills:
        return {
            "matched": [],
            "missing": sorted(job_non_soft),
            "match_pct": 0.0,
            "matched_languages": matched_languages,
            "missing_languages": missing_languages,
            "soft_skills_required": soft_skills_required,
            "soft_skills_listed": soft_skills_listed,
            "matched_by_type": _by_type([]),
            "missing_by_type": _by_type(job_non_soft),
            "message": "No skills were found in this resume, so no skills could be matched to the job.",
        }

    matched_set = job_non_soft & set(resume_skills)
    missing_set = job_non_soft - set(resume_skills)
    return {
        "matched": sorted(matched_set),
        "missing": sorted(missing_set),
        "match_pct": round(100 * len(matched_set) / len(job_non_soft), 1),
        "matched_languages": matched_languages,
        "missing_languages": missing_languages,
        "soft_skills_required": soft_skills_required,
        "soft_skills_listed": soft_skills_listed,
        "matched_by_type": _by_type(matched_set),
        "missing_by_type": _by_type(missing_set),
        "message": None,
    }


def _clean_explanation(data: object, missing: list[str]) -> dict | None:
    """Validate and clean the model's JSON reply, dropping any item not in `missing`.
    Returns None if the shape itself is invalid."""
    if not isinstance(data, dict):
        return None
    summary = data.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return None
    raw_missing = data.get("missing")
    if not isinstance(raw_missing, list):
        return None
    missing_set = set(missing)
    cleaned_missing = []
    for item in raw_missing:
        if not isinstance(item, dict):
            return None
        skill, why, learn = item.get("skill"), item.get("why"), item.get("learn")
        if not all(isinstance(v, str) and v.strip() for v in (skill, why, learn)):
            return None
        if skill in missing_set:
            cleaned_missing.append({"skill": skill.strip(), "why": why.strip(), "learn": learn.strip()})
    return {"summary": summary.strip(), "missing": cleaned_missing}


def explain_gaps(matched: list[str], missing: list[str], job_title: str, job_text: str = "",
                  soft_skills: list[str] | None = None) -> dict | None:
    """Ask the LLM why each missing skill matters and how to build it, grounded in `job_text`
    if given. Returns None if `missing` is empty, else {"summary", "missing": [...], "soft_skills"}.
    Raises RuntimeError on a missing API key, an API failure, or invalid JSON after one retry."""
    if not missing:
        return None

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set. Add it to .env to use skill gap explanations.")

    model = os.getenv("OPENAI_MODEL", DEFAULT_MODEL)
    client = OpenAI(api_key=api_key)
    have_part = f"You already have: {', '.join(matched)}." if matched else (
        "You don't yet have any of the skills this role lists."
    )
    job_text_part = (
        f"\n\nHere is an excerpt of the actual job description, so you can ground your answer in "
        f'what the role really involves -- do not invent requirements that aren\'t in this text: '
        f'"{job_text}"'
        if job_text else ""
    )
    soft_instruction = (
        f' Also include a "soft_skills" field: one short sentence giving a practical way to '
        f'demonstrate {", ".join(soft_skills)} through experience or in the interview, rather '
        "than studying them like the missing skills above. The sentence must start with the "
        f'skill name itself as its first word(s) -- for example start with "{soft_skills[0].title()} '
        f'is..." or "{soft_skills[0].title()} shows...", never with a verb like "Demonstrate" or '
        '"Show".'
        if soft_skills else ""
    )
    if soft_skills:
        example = (
            ' Here is one example of the expected tone and JSON shape only -- it is not real '
            "data, so the skills, wording and content in your actual reply must come from THIS "
            'job and THIS candidate, not be copied from it: {"summary": "You already bring '
            'strong foundations in teamwork and communication that are valuable for this type '
            'of role.", "missing": [{"skill": "sql", "why": "This role involves querying and '
            "maintaining databases, so SQL is needed to work with structured data efficiently.\", "
            '"learn": "Build a small project that stores and queries sample data with SQL, such '
            'as a simple inventory tracker."}], "soft_skills": "Teamwork is best demonstrated by '
            'describing examples of past group projects or collaboration during your interview."}'
        )
    else:
        example = (
            ' Here is one example of the expected tone and JSON shape only -- it is not real '
            "data, so the skills, wording and content in your actual reply must come from THIS "
            'job and THIS candidate, not be copied from it: {"summary": "You already bring '
            'strong foundations in teamwork and communication that are valuable for this type '
            'of role.", "missing": [{"skill": "sql", "why": "This role involves querying and '
            "maintaining databases, so SQL is needed to work with structured data efficiently.\", "
            '"learn": "Build a small project that stores and queries sample data with SQL, such '
            'as a simple inventory tracker."}]}'
        )
    prompt = (
        f"You are a fresh graduate applying for the job '{job_title}'. {have_part} You are "
        f"missing: {', '.join(missing)}.{job_text_part} Speak to the user directly as \"you\" "
        'throughout, never in the third person, and use plain language. Reply with JSON only in '
        'this exact form: {"summary": "<one short sentence on what the skills you already have '
        'cover for this role>", "missing": [{"skill": "<exact missing skill name>", "why": '
        '"<1-2 sentences, at most 30 words, on why this skill matters for THIS job based on what '
        "the role involves -- not a general definition of the skill, and don't start with "
        '\'It\'s\' or \'It is\'>", "learn": "<one concrete suggestion, at most 25 words, that '
        "produces something tangible such as a page, app or report, ideally building on a skill "
        'or project you already have; general tool or framework names are fine>"}, ...]}' +
        soft_instruction + example + " Do not name specific course titles, providers or URLs."
    )

    for _ in range(2):
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                timeout=EXPLAIN_TIMEOUT,
            )
        except AuthenticationError as e:
            raise RuntimeError("OpenAI rejected OPENAI_API_KEY (invalid or revoked). Check .env.") from e
        except APIError as e:
            raise RuntimeError(f"OpenAI request failed ({type(e).__name__}). Try again later.") from e
        try:
            raw = json.loads(response.choices[0].message.content)
        except json.JSONDecodeError:
            continue
        cleaned = _clean_explanation(raw, missing)
        if cleaned is None:
            continue
        if soft_skills:
            soft_text = raw.get("soft_skills") if isinstance(raw, dict) else None
            if isinstance(soft_text, str) and soft_text.strip():
                cleaned["soft_skills"] = soft_text.strip()
        return cleaned
    raise RuntimeError("The model did not return a valid explanation after retrying.")
