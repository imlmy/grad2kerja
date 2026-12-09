"""Job matching evaluation (precision@5 and precision@10).

Usage:
    python scripts/eval_matching.py generate   # top 10 jobs per resume -> evaluation/matching_labels.csv
    python scripts/eval_matching.py score      # precision@5 / @10 -> evaluation/matching_results.csv

Between the two steps, label each job in matching_labels.csv as relevant (1) or not (0)
and write a short justification. Resumes go in evaluation/resumes/.
"""
import csv
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

K = 10              # jobs generated per resume
REPORT_K = (5, 10)  # precision@k values printed by score
EVAL_DIR = ROOT / "evaluation"
RESUME_DIR = EVAL_DIR / "resumes"
LABELS = EVAL_DIR / "matching_labels.csv"
CELL_LIMIT = 30000  # Excel cells hold at most 32,767 characters


def _cell(text) -> str:
    return " ".join(str(text or "").split())[:CELL_LIMIT]


def _resume_text(text: str) -> str:
    """Full resume text for reading in Excel: PDF bullet artifacts replaced, blank lines removed."""
    text = text.replace("(cid:127)", "•")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)[:CELL_LIMIT]


def read_labels(path: Path) -> pd.DataFrame:
    """Read a labels CSV saved by Excel: skips any notes above the header row, fixes a blank
    first header, and fills resume names left blank under merged or cleared cells."""
    for delimiter in (",", ";"):  # Excel may save with either, depending on regional settings
        with open(path, encoding="utf-8-sig", newline="") as f:
            lines = list(csv.reader(f, delimiter=delimiter))
        header = next((i for i, row in enumerate(lines) if "rank" in [c.strip().lower() for c in row]), None)
        if header is not None:
            break
    else:
        sys.exit(f"Could not find the header row (with a 'rank' column) in {path.name}.")
    cols = [c.strip().lower() for c in lines[header]]
    if cols[0] == "":
        cols[0] = "resume"
    width = len(cols)
    rows = [(r + [""] * width)[:width] for r in lines[header + 1:]]
    df = pd.DataFrame(rows, columns=cols)
    df = df[df["rank"].str.strip() != ""]
    df["resume"] = df["resume"].replace("", pd.NA).ffill()
    return df


def generate() -> None:
    from modules.matching import _jobs, recommend_jobs
    from modules.resume_parser import parse_resume

    jobs = _jobs.set_index("job_id")
    pdfs = sorted(RESUME_DIR.glob("*.pdf"))
    if not pdfs:
        sys.exit(f"No PDFs found in {RESUME_DIR}. Put the sample resumes there first.")

    if LABELS.exists():
        sys.exit(f"{LABELS} already exists. Rename or delete it first so your labels aren't overwritten.")

    rows = []
    for pdf in pdfs:
        resume = parse_resume(pdf)
        top = recommend_jobs(resume, k=K)
        for rank, job in enumerate(top.itertuples(), 1):
            j = jobs.loc[job.job_id]
            min_years = j.get("min_years")
            rows.append({
                "resume": pdf.name,
                "rank": rank,
                # resume side
                "resume_skills": "; ".join(resume["skills"]),
                "resume_languages": "; ".join(resume["languages"]),
                "resume_text": _resume_text(resume["text"]),
                # job side
                "job_id": job.job_id,
                "title": job.title,
                "company": job.company,
                "category": job.category,
                "min_years": "" if pd.isna(min_years) else int(min_years),
                "job_skills": j.get("skills", ""),
                "full_description": _cell(j.get("descriptions", "")),
                # system output (hide while labelling)
                "matched_skills": "; ".join(job.matched_skills),
                "match_pct": job.match_pct,
                # your labels
                "relevant": "",
                "justification": "",
            })
        print(f"{pdf.name}: {len(top)} jobs")

    EVAL_DIR.mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv(LABELS, index=False, encoding="utf-8-sig")
    print(f"\nSaved {len(rows)} rows to {LABELS}.")
    print("Hide the matched_skills and match_pct columns while labelling.")


def score() -> None:
    df = read_labels(LABELS)
    if "relevant" not in df.columns:
        sys.exit(f"No 'relevant' column found. Columns in the file: {list(df.columns)}")
    unlabelled = df[df["relevant"].str.strip() == ""]
    if len(unlabelled):
        sys.exit(f"Some rows are not labelled yet:\n{unlabelled[['resume', 'rank']].to_string(index=False)}")
    df["relevant"] = df["relevant"].astype(float).astype(int)
    df["rank"] = df["rank"].astype(float).astype(int)

    criteria = [c for c in ("c1_field", "c2_skills", "c3_level") if c in df.columns]
    if len(criteria) == 3:
        expected = df[criteria].replace("", "0").astype(float).astype(int).prod(axis=1)
        mismatch = df[expected != df["relevant"]]
        if len(mismatch):
            sys.exit("'relevant' must equal C1 x C2 x C3. Check these rows:\n"
                     f"{mismatch[['resume', 'rank'] + criteria + ['relevant']].to_string(index=False)}")

    table = pd.DataFrame({f"P@{k}": df[df["rank"] <= k].groupby("resume")["relevant"].sum() / k
                          for k in REPORT_K if df["rank"].max() >= k})
    if table.empty:
        sys.exit(f"Each resume needs at least {min(REPORT_K)} ranked jobs. Set K = 10 and run generate again.")
    table.loc["Mean"] = table.mean()
    print(table.round(2).to_string())
    out = EVAL_DIR / "matching_results.csv"
    table.round(2).to_csv(out, encoding="utf-8-sig")
    print(f"\nSaved to {out}")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "generate":
        generate()
    elif command == "score":
        score()
    else:
        print(__doc__)