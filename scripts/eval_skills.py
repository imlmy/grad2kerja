"""Skill extraction evaluation (precision, recall, F1).

Usage:
    python scripts/eval_skills.py generate   # writes skill_labels.csv and skill_system.csv
    python scripts/eval_skills.py score      # compares manual labels with system output

Label every skill in skill_labels.csv (separated by ";") before opening skill_system.csv.
Skills are normalised with the ALIASES dictionary before comparing, and languages are left out.
Results are reported for all skills and for technical skills only.
"""
import csv
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TOP_CATEGORIES = 10      # sample jobs from the largest categories in the dataset
JOBS_PER_CATEGORY = 1    # 10 x 1 = 10 job postings
SEED = 42                # fixed, so the same jobs are sampled every time
EVAL_DIR = ROOT / "evaluation"
RESUME_DIR = EVAL_DIR / "resumes"
LABELS = EVAL_DIR / "skill_labels.csv"
SYSTEM = EVAL_DIR / "skill_system.csv"
CELL_LIMIT = 30000

# Soft skills that appear in the labels but are not in the system's SOFT_SKILLS list.
# Used only for the "Technical only" scores.
EXTRA_SOFT_SKILLS = {
    "communication", "interpersonal", "interpersonal skills", "teamwork", "organisation",
    "organizational", "multitasking", "multi-tasking", "multi-task", "time management",
    "time arrangement", "planning", "attention to detail", "problem solving", "problem-solving",
    "analytical", "analytical skills", "analytical thinking", "critical thinking", "adaptability",
    "continuous learning", "leadership", "strategic coordination", "coordination",
    "confidentiality", "negotiation", "negotiations", "stakeholder communication",
    "cross-functional collaboration",
}

def _clean_text(text: str) -> str:
    text = str(text or "").replace("(cid:127)", "•")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)[:CELL_LIMIT]


def generate() -> None:
    from modules.matching import _jobs
    from modules.resume_parser import parse_resume

    for path in (LABELS, SYSTEM):
        if path.exists():
            sys.exit(f"{path} already exists. Rename or delete it first so your labels aren't overwritten.")

    label_rows, system_rows = [], []

    pdfs = sorted(RESUME_DIR.glob("*.pdf"))
    if not pdfs:
        sys.exit(f"No PDFs found in {RESUME_DIR}.")
    for pdf in pdfs:
        resume = parse_resume(pdf)
        label_rows.append({"item_type": "resume", "item_id": pdf.name, "title": "", "category": "",
                           "text": _clean_text(resume["text"]), "manual_skills": ""})
        system_rows.append({"item_id": pdf.name, "system_skills": "; ".join(resume["skills"])})

    top = _jobs["category"].value_counts().head(TOP_CATEGORIES).index
    sample = (_jobs[_jobs["category"].isin(top)]
              .groupby("category")
              .sample(n=JOBS_PER_CATEGORY, random_state=SEED))
    for _, job in sample.iterrows():
        label_rows.append({"item_type": "job", "item_id": str(job["job_id"]), "title": job.get("job_title", ""),
                           "category": job["category"], "text": _clean_text(job.get("descriptions", "")),
                           "manual_skills": ""})
        system_rows.append({"item_id": str(job["job_id"]), "system_skills": job.get("skills", "") or ""})

    EVAL_DIR.mkdir(exist_ok=True)
    pd.DataFrame(label_rows).to_csv(LABELS, index=False, encoding="utf-8-sig")
    pd.DataFrame(system_rows).to_csv(SYSTEM, index=False, encoding="utf-8-sig")
    print(f"Saved {len(label_rows)} items ({len(pdfs)} resumes, {len(sample)} job postings) to {LABELS.name}.")
    print(f"System skills saved to {SYSTEM.name}. Don't open it until you've finished labelling.")


def _read_csv(path: Path, key: str) -> pd.DataFrame:
    """Read a CSV saved by Excel, skipping any notes above the header row (the row containing `key`)."""
    for delimiter in (",", ";"):
        with open(path, encoding="utf-8-sig", newline="") as f:
            lines = list(csv.reader(f, delimiter=delimiter))
        header = next((i for i, row in enumerate(lines) if key in [c.strip().lower() for c in row]), None)
        if header is not None:
            break
    else:
        sys.exit(f"Could not find the header row (with an '{key}' column) in {path.name}.")
    cols = [c.strip().lower() for c in lines[header]]
    rows = [(r + [""] * len(cols))[:len(cols)] for r in lines[header + 1:]]
    df = pd.DataFrame(rows, columns=cols)
    return df[df[key].str.strip() != ""]


def _normalise(skills: str, aliases: dict) -> set:
    """Split a semicolon list and normalise it the same way the system does (normalise_terms)."""
    from modules.skill_dictionary import normalise_terms
    terms = str(skills or "").replace(",", ";").split(";")
    return set(normalise_terms(terms, aliases))


def _prf(tp: int, fp: int, fn: int) -> tuple:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


def score() -> None:
    from modules.skill_dictionary import ALIASES, SOFT_SKILLS
    SOFT_SKILLS = SOFT_SKILLS | {s.lower() for s in EXTRA_SOFT_SKILLS}

    labels = _read_csv(LABELS, "item_id")
    system = _read_csv(SYSTEM, "item_id").set_index("item_id")["system_skills"]
    unlabelled = labels[labels["manual_skills"].str.strip() == ""]
    if len(unlabelled):
        sys.exit(f"Some items have no manual_skills yet:\n{unlabelled[['item_type', 'item_id']].to_string(index=False)}")

    results, errors, counts = [], [], {"all": [], "technical": []}
    for _, row in labels.iterrows():
        gold = _normalise(row["manual_skills"], ALIASES)
        pred = _normalise(system.get(row["item_id"], ""), ALIASES)
        for scope, g, p_ in (("all", gold, pred),
                             ("technical", gold - SOFT_SKILLS, pred - SOFT_SKILLS)):
            tp_, fp_, fn_ = len(g & p_), len(p_ - g), len(g - p_)
            counts[scope].append((row["item_type"], tp_, fp_, fn_, *_prf(tp_, fp_, fn_)))
        tp, fp, fn = gold & pred, pred - gold, gold - pred
        p, r, f = _prf(len(tp), len(fp), len(fn))
        results.append({"item_type": row["item_type"], "item_id": row["item_id"], "tp": len(tp), "fp": len(fp),
                        "fn": len(fn), "precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3)})
        errors += [{"item_type": row["item_type"], "item_id": row["item_id"], "error": "FP (wrongly extracted)",
                    "skill": s, "soft_skill": s in SOFT_SKILLS} for s in sorted(fp)]
        errors += [{"item_type": row["item_type"], "item_id": row["item_id"], "error": "FN (missed)",
                    "skill": s, "soft_skill": s in SOFT_SKILLS} for s in sorted(fn)]

    summary = []
    for scope, label in (("all", "All skills"), ("technical", "Technical only")):
        c = pd.DataFrame(counts[scope], columns=["item_type", "tp", "fp", "fn", "p", "r", "f"])
        for name, part in (("Resumes", c[c.item_type == "resume"]), ("Job postings", c[c.item_type == "job"]),
                           ("Overall", c)):
            if part.empty:
                continue
            p, r, f = _prf(part.tp.sum(), part.fp.sum(), part.fn.sum())  # micro: pooled counts
            summary.append({"skills": label, "group": name, "items": len(part),
                            "micro_P": round(p, 2), "micro_R": round(r, 2), "micro_F1": round(f, 2),
                            # macro: average of each item's own scores
                            "macro_P": round(part.p.mean(), 2), "macro_R": round(part.r.mean(), 2),
                            "macro_F1": round(part.f.mean(), 2)})
    summary = pd.DataFrame(summary)
    print(summary.to_string(index=False))

    summary.to_csv(EVAL_DIR / "skill_summary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(results).to_csv(EVAL_DIR / "skill_results.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(errors).to_csv(EVAL_DIR / "skill_errors.csv", index=False, encoding="utf-8-sig")
    print("\nSaved skill_summary.csv (table above), skill_results.csv (per item) and skill_errors.csv "
          "(missed and wrong skills).")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "generate":
        generate()
    elif command == "score":
        score()
    else:
        print(__doc__)
