"""Check subject weights and recompute scores on subsets of the recorded answers."""

from collections import Counter

from score import check, index, load_questions, require, rows

# New York Series 17-56, PSI candidate bulletin, pages 37–41.
WEIGHTS = {
    "Insurance regulation": 9,
    "General insurance": 9,
    "Property and casualty basics": 13,
    "Dwelling policy (2014)": 6,
    "Homeowners policy (2011)": 14,
    "Auto insurance": 11,
    "Commercial package policy": 11,
    "Businessowners policy (2010)": 8,
    "Workers' compensation": 8,
    "Other coverages and options": 7,
    "Accident and health insurance": 4,
}


def main():
    check(load_questions())
    key = index(rows("answer-key.csv"), "id")
    models = index(rows("scores.csv"), "model_id")
    first = min(models, key=lambda m: models[m]["released"])
    counts = Counter(item["section"] for item in key.values())
    require(counts.keys() == WEIGHTS.keys(), "Unexpected subject labels")
    print("\nSection | Target | Observed")
    for section, pct in WEIGHTS.items():
        target = len(key) * pct / 100
        print(f"{section} | {target:g} | {counts[section]}")
        require(abs(target - counts[section]) <= 0.5, f"Check weight for {section}")

    correct = {model: set() for model in models}
    hits = Counter()
    for row in rows("answers.csv"):
        qid = row["question_id"]
        if row["letter"] == key[qid]["answer"]:
            correct[row["model_id"]].add(qid)
            hits[qid] += 1

    print(f"\nSubset | {first} | Releases at or above 70%")
    for label, subset in [
        ("Full exam", set(key)),
        ("Omit recall", {q for q in key if key[q]["type"] != "Recall"}),
        ("Omit unanimous", {q for q in key if hits[q] < len(models)}),
        ("Omit at least 95% correct", {q for q in key if hits[q] * 100 < 95 * len(models)}),
    ]:
        n = len(subset)
        scores = {m: len(subset & items) for m, items in correct.items()}
        passed = sum(10 * score >= 7 * n for score in scores.values())
        print(f"{label} | {scores[first]}/{n} ({100 * scores[first] / n:.1f}%) | {passed}/{len(models)}")


if __name__ == "__main__":
    main()
