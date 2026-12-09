"""Reliability test for the AI answer scoring in the mock interview.

Usage:
    python scripts/eval_scoring.py questions   # 3 questions per job -> scoring_answers.csv
    python scripts/eval_scoring.py score       # scores each answer RUNS times

In between, write a good, average and poor answer for each question, and have a human
score each answer (1-10) without seeing the AI scores.

Rubric (relevance, clarity, completeness):
    Good 8-10, Average 5-7, Poor 1-4
"""
import csv
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CATEGORIES = [    # one job is sampled from each
    "Information & Communication Technology",
    "Marketing & Communications",
    "Accounting",
]
QUESTION_TYPES = ["behavioural", "technical", "situational"]
LEVELS = ["good", "average", "poor"]
RUNS = 5                         # AI scores per answer
SEED = 42                        # fixed, so the same jobs are picked every time
EVAL_DIR = ROOT / "evaluation"
SESSIONS = EVAL_DIR / "scoring_sessions.csv"
ANSWERS = EVAL_DIR / "scoring_answers.csv"
RUNS_FILE = EVAL_DIR / "scoring_runs.csv"


def _job_dict(job: pd.Series) -> dict:
    return {k: ("" if pd.isna(v) else v) for k, v in job.to_dict().items()}


def questions() -> None:
    from modules.interview import generate_questions
    from modules.matching import _jobs

    for path in (SESSIONS, ANSWERS):
        if path.exists():
            sys.exit(f"{path} already exists. Rename or delete it first so your answers aren't overwritten.")

    session_rows, answer_rows = [], []
    for category in CATEGORIES:
        pool = _jobs[_jobs["category"] == category]
        if pool.empty:
            sys.exit(f"No jobs found in category '{category}'. Check the CATEGORIES spelling.")
        job = pool.sample(n=1, random_state=SEED).iloc[0]
        print(f"Generating a 5-question session for: {job['job_title']} ({category})")
        session = generate_questions(_job_dict(job), n=5)  # job-only, no resume context

        kept = set()
        for i, q in enumerate(session, start=1):
            keep = q["type"] in QUESTION_TYPES and q["type"] not in kept
            if keep:
                kept.add(q["type"])
            session_rows.append({"job_id": job["job_id"], "job_title": job["job_title"], "category": category,
                                 "number": i, "type": q["type"], "question": q["question"],
                                 "used_in_test": "yes" if keep else "no"})
            if keep:
                question_id = f"{job['job_id']}-{q['type'][0].upper()}"
                for level in LEVELS:
                    answer_rows.append({"question_id": question_id, "job_id": job["job_id"],
                                        "job_title": job["job_title"], "type": q["type"],
                                        "question": q["question"], "level": level,
                                        "answer": "", "human_score": ""})

    EVAL_DIR.mkdir(exist_ok=True)
    pd.DataFrame(session_rows).to_csv(SESSIONS, index=False, encoding="utf-8-sig")
    pd.DataFrame(answer_rows).to_csv(ANSWERS, index=False, encoding="utf-8-sig")
    print(f"\nSaved {len(session_rows)} generated questions to {SESSIONS.name}.")
    print(f"Saved {len(answer_rows)} answer rows to {ANSWERS.name}. Fill in the answer column next.")


def _read_csv(path: Path, key: str) -> pd.DataFrame:
    """Read a CSV saved by Excel, skipping any notes above the header row (the row containing `key`)."""
    for delimiter in (",", ";"):
        with open(path, encoding="utf-8-sig", newline="") as f:
            lines = list(csv.reader(f, delimiter=delimiter))
        header = next((i for i, row in enumerate(lines) if key in [c.strip().lower() for c in row]), None)
        if header is not None:
            break
    else:
        sys.exit(f"Could not find the header row (with a '{key}' column) in {path.name}.")
    cols = [c.strip().lower() for c in lines[header]]
    rows = [(r + [""] * len(cols))[:len(cols)] for r in lines[header + 1:]]
    df = pd.DataFrame(rows, columns=cols)
    return df[df[key].str.strip() != ""]


def _ai_scores(answers: pd.DataFrame) -> pd.DataFrame:
    """Score every answer RUNS times, or re-use scoring_runs.csv if it already exists."""
    if RUNS_FILE.exists():
        print(f"Re-using the AI scores in {RUNS_FILE.name} (delete it to score again).\n")
        return pd.read_csv(RUNS_FILE, encoding="utf-8-sig", dtype={"job_id": str})

    from modules.interview import evaluate_answer
    from modules.matching import _jobs

    jobs = _jobs.set_index(_jobs["job_id"].astype(str))
    rows = []
    for n, (_, a) in enumerate(answers.iterrows(), start=1):
        job = _job_dict(jobs.loc[str(a["job_id"])])
        for run in range(1, RUNS + 1):
            for attempt in range(2):  # retry once if the model's reply is malformed
                try:
                    result = evaluate_answer(a["question"], a["answer"], job, question_type=a["type"])
                    break
                except ValueError:
                    if attempt == 1:
                        raise
            rows.append({"question_id": a["question_id"], "job_id": str(a["job_id"]), "level": a["level"],
                         "run": run, "ai_score": result["score"]})
        print(f"Scored answer {n}/{len(answers)}")

    runs = pd.DataFrame(rows)
    runs.to_csv(RUNS_FILE, index=False, encoding="utf-8-sig")
    print()
    return runs


def _spearman(x: pd.Series, y: pd.Series) -> float:
    return x.rank().corr(y.rank())


def score() -> None:
    answers = _read_csv(ANSWERS, "question_id")
    empty = answers[answers["answer"].str.strip() == ""]
    if len(empty):
        sys.exit(f"Some answers are still empty:\n{empty[['question_id', 'level']].to_string(index=False)}")

    runs = _ai_scores(answers)

    # Consistency: mean and SD of the AI scores for each answer
    per_answer = (runs.groupby(["question_id", "level"])["ai_score"]
                  .agg(ai_mean="mean", ai_sd="std", ai_min="min", ai_max="max").reset_index())
    per_answer["ai_range"] = per_answer["ai_max"] - per_answer["ai_min"]
    results = answers[["question_id", "job_title", "type", "level", "human_score"]].merge(
        per_answer, on=["question_id", "level"])
    results["human_score"] = pd.to_numeric(results["human_score"], errors="coerce")
    results["abs_diff"] = (results["ai_mean"] - results["human_score"]).abs()

    summary = []
    print("CONSISTENCY (AI scores across repeated runs)")
    consistency = {"Mean of per-answer SD": results["ai_sd"].mean(),
                   "Max per-answer SD": results["ai_sd"].max(),
                   "% answers with SD <= 1": (results["ai_sd"] <= 1).mean() * 100,
                   "% answers with identical scores in all runs": (results["ai_range"] == 0).mean() * 100}
    for name, value in consistency.items():
        print(f"  {name:45} {value:.2f}")
        summary.append({"section": "Consistency", "measure": name, "value": round(value, 2)})

    print("\nDISCRIMINATION (mean score by intended quality level)")
    for level in LEVELS:
        part = results[results["level"] == level]
        ai, human = part["ai_mean"].mean(), part["human_score"].mean()
        human_text = f"{human:.2f}" if pd.notna(human) else "-"
        print(f"  {level:8} AI {ai:.2f} (SD {part['ai_mean'].std():.2f})   Human {human_text}")
        summary.append({"section": "Discrimination", "measure": f"Mean AI score ({level})", "value": round(ai, 2)})
        if pd.notna(human):
            summary.append({"section": "Discrimination", "measure": f"Mean human score ({level})",
                            "value": round(human, 2)})
    order = results.pivot(index="question_id", columns="level", values="ai_mean")
    correct = ((order["good"] > order["average"]) & (order["average"] > order["poor"])).mean() * 100
    print(f"  % questions ranked good > average > poor: {correct:.1f}")
    summary.append({"section": "Discrimination", "measure": "% questions ranked good > average > poor",
                    "value": round(correct, 1)})

    scored = results.dropna(subset=["human_score"])
    if len(scored):
        print(f"\nHUMAN vs AI ({len(scored)} answers with a human score; AI = mean of {RUNS} runs)")
        accuracy = {"Mean absolute error (points)": scored["abs_diff"].mean(),
                    "% within 1 point": (scored["abs_diff"] <= 1).mean() * 100,
                    "% within 2 points": (scored["abs_diff"] <= 2).mean() * 100,
                    "Pearson correlation": scored["ai_mean"].corr(scored["human_score"]),
                    "Spearman correlation": _spearman(scored["ai_mean"], scored["human_score"])}
        for name, value in accuracy.items():
            print(f"  {name:45} {value:.2f}")
            summary.append({"section": "Human vs AI", "measure": name, "value": round(value, 2)})
    else:
        print("\nHUMAN vs AI: skipped (human_score is empty).")

    results.round(2).to_csv(EVAL_DIR / "scoring_results.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(summary).to_csv(EVAL_DIR / "scoring_summary.csv", index=False, encoding="utf-8-sig")
    print("\nSaved scoring_results.csv (per answer) and scoring_summary.csv (tables above).")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "questions":
        questions()
    elif command == "score":
        score()
    else:
        print(__doc__)
