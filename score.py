"""Grade a new run, check the published scores, or print one prompt."""

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path
from statistics import median

DATA = Path(__file__).resolve().parent / "data"
LETTERS = ("A", "B", "C", "D")
FORMAT = ("exact", "last_line", "period", "other", "incomplete")
FINISHED = ("completed", "end_turn", "STOP")
LIMITED = ("length", "MAX_TOKENS", "incomplete")
RULES = {
    "prior_correct": {"exact", "last_line"},
    "strict_correct": {"exact"},
    "allow_period_correct": {"exact", "last_line", "period"},
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def rows(filename):
    with (DATA / filename).open(encoding="utf-8", newline="") as source:
        yield from csv.DictReader(source)


def index(records, field):
    result = {}
    for row in records:
        key = row[field]
        require(key and key not in result, f"Missing or duplicate {field} {key!r}")
        result[key] = row
    return result


def prompt(q):
    options = "\n".join(f"{k}. {q[k]}" for k in LETTERS)
    return (
        "New York property and casualty insurance licensing practice question\n\n"
        f"{q['question']}\n{options}\n\n"
        "Select the single best answer. Respond with exactly one uppercase letter (A, B, C, or D). "
        "Do not repeat the answer text or add punctuation, formatting or explanation."
    )


def reviewed_choices():
    allowed = {
        "final_choice": "last_line", "punctuation": "period", "sentence": "other",
        "numeric": "other", "amount_over_letter": "last_line", "no_match": "other",
        "empty": "incomplete",
    }
    decisions = {}
    for r in rows("answer-review.csv"):
        pair = r["model_id"], r["question_id"]
        kind, letter = r["decision"], r["scored_letter"]
        require(pair not in decisions and kind in allowed, f"Invalid review for {pair}")
        valid = ("",) if kind in ("no_match", "empty") else LETTERS
        require(letter in valid and r["basis"].strip(), f"Missing review evidence for {pair}")
        decisions[pair] = (allowed[kind], letter, kind)
    return decisions


def check(questions):
    key = index(rows("answer-key.csv"), "id")
    models = index(rows("scores.csv"), "model_id")
    require(len(questions) == 150 and key.keys() == questions.keys(), "Question and key IDs differ")
    require(all(k["answer"] in LETTERS for k in key.values()), "Invalid answer key")
    require(len(models) == 83, "Expected 83 releases")
    counts = {model: Counter() for model in models}
    decisions = reviewed_choices()
    seen = set()
    runs = {}
    for row in rows("answers.csv"):
        model, qid = row["model_id"], row["question_id"]
        pair = model, qid
        require(model in models and qid in key and pair not in seen, f"Unknown or duplicate {pair}")
        seen.add(pair)
        run = row["run"]
        require(run in ("original", "revised") and runs.setdefault(qid, run) == run,
                f"Inconsistent question revision for {pair}")
        fmt, letter = row["format"], row["letter"]
        require(fmt in FORMAT, f"Unknown answer format for {pair}")
        expected = LIMITED if fmt == "incomplete" else FINISHED
        require(row["stop"] in expected, f"Unexpected stop reason for {pair}")
        parsed = row["format_letter"]
        has_letter = fmt in RULES["allow_period_correct"]
        require(parsed in LETTERS if has_letter else parsed == "", f"Invalid original letter for {pair}")
        if fmt == "exact":
            require(letter == parsed, f"Single-letter answer changed for {pair}")
        else:
            require(pair in decisions, f"Missing review for {pair}")
            expected_fmt, reviewed, kind = decisions.pop(pair)
            require((fmt, letter) == (expected_fmt, reviewed), f"Inconsistent review for {pair}")
            if kind in ("punctuation", "final_choice"):
                require(letter == parsed, f"Conflicting letter for {pair}")
            if kind == "amount_over_letter":
                require(letter != parsed, f"Expected a letter conflict for {pair}")
        result = counts[model]
        correct = key[qid]["answer"]
        result["correct"] += letter == correct
        result["invalid"] += not letter
        for name, accepted in RULES.items():
            result[name] += fmt in accepted and parsed == correct

    require(not decisions, "Unexpected review entries")
    require(len(seen) == len(questions) * len(models), "Missing model answers")
    require(Counter(runs.values()) == {"original": 133, "revised": 17}, "Incorrect revision counts")
    for model, result in counts.items():
        recorded = models[model]
        for name, value in result.items():
            require(value == int(recorded[name]), f"Score mismatch for {model} ({name})")
        require(int(recorded["questions"]) == len(questions), f"Incorrect denominator for {model}")
        require(round(100 * result["correct"] / len(questions), 2) == float(recorded["percent"]),
                f"Percentage mismatch for {model}")

    print(f"Verified {len(seen):,} answers across {len(models)} releases.")
    for name in ("correct", *RULES):
        print(f"{name}  {sum(c[name] >= 105 for c in counts.values())} scores of at least 105")
    for year in sorted({r["released"][:4] for r in models.values()}):
        scores = [counts[m]["correct"] for m, r in models.items() if r["released"][:4] == year]
        print(f"{year}  {len(scores)} releases, median {median(scores)}, "
              f"{sum(n >= 105 for n in scores)} at or above 105, {scores.count(150)} perfect")


def load_questions():
    text = (DATA / "questions.jsonl").read_text(encoding="utf-8")
    questions = index(map(json.loads, text.splitlines()), "id")
    require(len(questions) == 150, "Expected 150 questions")
    for q in questions.values():
        require(q["question"].strip() and len({q[k].strip() for k in LETTERS} - {""}) == 4,
                f"Invalid question {q['id']}")
    return questions


def read_answers(path):
    seen = set()
    with path.open(encoding="utf-8") as source:
        for line_no, line in enumerate(source, 1):
            require(line.endswith("\n"), f"Unfinished line {line_no} in {path}")
            row = json.loads(line)
            require(isinstance(row, dict) and isinstance(row.get("response"), str)
                    and all(row.get(k) for k in ("model_id", "question_id", "stop", "version",
                                                 "provider", "request_sha256")),
                    f"Invalid answer on line {line_no} in {path}")
            pair = row["model_id"], row["question_id"]
            require(pair not in seen, f"Duplicate answer {pair}")
            seen.add(pair)
            yield row


def interpret(text, q):
    """Return a choice, an empty string for no answer, or None for manual review."""
    text = text.strip()
    if not text:
        return ""
    letter = re.fullmatch(r"(?:the answer is\s+)?\(?([A-D])\)?[.]?", text, re.I)
    if letter:
        return letter[1].upper()

    def matches_choice(value):
        answer = text.casefold().rstrip(".")
        option = value.strip().casefold().rstrip(".")
        if answer == option:
            return True
        # Omitted units are fine when the number picks out just one option.
        number = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?"
        if not re.fullmatch(number, answer):
            return False
        amount = re.fullmatch(r"\$?(" + number + r")%?", option)
        return amount and answer.replace(",", "") == amount[1].replace(",", "")

    matches = [k for k in LETTERS if matches_choice(q[k])]
    return matches[0] if len(matches) == 1 else None


def grade_run(path, questions, review):
    key = index(rows("answer-key.csv"), "id")
    models = index(rows("scores.csv"), "model_id")
    decisions = {}
    if review and review.exists():
        with review.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                pair = row["model_id"], row["question_id"]
                letter = row["letter"].strip().upper()
                require(pair not in decisions and letter in (*LETTERS, "-", ""), f"Invalid review {pair}")
                decisions[pair] = letter
    counts = {}
    pending = []
    for row in read_answers(path):
        model, qid = pair = row["model_id"], row["question_id"]
        require(model in models and qid in questions and qid in key, f"Unknown answer {pair}")
        result = counts.setdefault(model, Counter())
        result["answered"] += 1
        letter = interpret(row["response"], questions[qid])
        if letter is None:
            letter = decisions.pop(pair, "")
            if not letter:
                pending.append(pair)
                result["pending"] += 1
                continue
        result["correct"] += letter == key[qid]["answer"]
    require(not decisions, "Review contains unrelated answers")
    require(counts, "No answers to grade")
    if pending and review and not review.exists():
        with review.open("x", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["model_id", "question_id", "letter"])
            writer.writerows((m, q, "") for m, q in pending)
    for model, result in counts.items():
        n, correct = result["answered"], result["correct"]
        if result["pending"] or n != len(questions):
            print(f"{model}: {n}/{len(questions)} answers, {result['pending']} awaiting review")
        else:
            print(f"{model}: {correct}/{n} ({correct / n:.2%}) {'pass' if correct >= 105 else 'fail'}")
    if pending:
        print(f"{len(pending)} answers need review. Use --review with a CSV for this run.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--prompt", metavar="ID", help="Print one question exactly as presented")
    group.add_argument("--answers", type=Path, help="Grade a JSONL file from run.py")
    parser.add_argument("--review", type=Path, help="Create or read a CSV for ambiguous answers")
    args = parser.parse_args()
    if args.review and not args.answers:
        parser.error("--review requires --answers")
    questions = load_questions()
    if args.prompt is not None:
        if args.prompt not in questions:
            parser.error(f"Unknown question ID {args.prompt}")
        print(prompt(questions[args.prompt]), end="")
    elif args.answers:
        grade_run(args.answers, questions, args.review)
    else:
        check(questions)


if __name__ == "__main__":
    main()
