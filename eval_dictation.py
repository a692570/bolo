#!/usr/bin/env python3
"""
Small evaluation harness for Bolo transcript quality.

Usage:
  python3 eval_dictation.py init
  python3 eval_dictation.py prompts
  python3 eval_dictation.py score eval_results.json
  python3 eval_dictation.py gate eval_results.json --baseline baseline.json

`init` prints a JSON template you can save and fill with observed transcripts.
`prompts` prints the phrase list in a speakable format.
`score` compares results against expected phrases and reports exact/normalized matches.
`gate` reports normalized word error rate and final-word matches without transcripts.
Exit 1 on higher corpus WER or a newly missed final word, 2 on invalid input.
Without a baseline, every phrase must match after normalization.
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Optional


BASE_DIR = Path(__file__).resolve().parent
PHRASES_FILE = BASE_DIR / "eval_phrases.json"


def load_phrases():
    return json.loads(PHRASES_FILE.read_text(encoding="utf-8"))


def normalize(text: str) -> str:
    text = (text or "").strip().casefold()
    contractions = {
        "i'm": "i am",
        "it's": "it is",
        "that's": "that is",
        "what's": "what is",
        "can't": "cannot",
        "won't": "will not",
        "don't": "do not",
        "didn't": "did not",
        "i've": "i have",
        "you're": "you are",
    }
    for src, dst in contractions.items():
        text = text.replace(src, dst)
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def init_template():
    template = []
    for item in load_phrases():
        template.append(
            {
                "id": item["id"],
                "expected": item["expected"],
                "actual": "",
                "notes": "",
            }
        )
    print(json.dumps(template, indent=2))


def print_prompts():
    for idx, item in enumerate(load_phrases(), start=1):
        print(f"{idx}. [{item['category']}] {item['expected']}")


def score_results(results_path: Path):
    phrases = {item["id"]: item for item in load_phrases()}
    results = json.loads(results_path.read_text(encoding="utf-8"))

    rows = []
    exact = 0
    normalized = 0
    for result in results:
        phrase = phrases.get(result["id"])
        if not phrase:
            continue
        expected = phrase["expected"]
        actual = result.get("actual", "")
        exact_match = actual.strip() == expected.strip()
        normalized_match = normalize(actual) == normalize(expected)
        exact += int(exact_match)
        normalized += int(normalized_match)
        rows.append(
            {
                "id": phrase["id"],
                "category": phrase["category"],
                "exact": exact_match,
                "normalized": normalized_match,
                "expected": expected,
                "actual": actual,
            }
        )

    print(f"phrases: {len(rows)}")
    print(f"exact_match: {exact}/{len(rows)}")
    print(f"normalized_match: {normalized}/{len(rows)}")
    long_form_rows = [row for row in rows if row["category"] == "long_form"]
    if long_form_rows:
        long_form_ok = sum(int(row["normalized"]) for row in long_form_rows)
        print(f"long_form_match: {long_form_ok}/{len(long_form_rows)}")
    print("")
    for row in rows:
        status = "OK" if row["normalized"] else "MISS"
        print(f"{status} {row['id']} [{row['category']}]")
        if not row["normalized"]:
            print(f"  expected: {row['expected']}")
            print(f"  actual:   {row['actual']}")


def load_words(path: Path, source: str, field: str) -> dict[str, list[str]]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{source}: cannot read JSON") from exc
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{source}: expected a nonempty JSON array")

    words = {}
    for index, row in enumerate(rows, 1):
        phrase_id = row.get("id") if isinstance(row, dict) else None
        if not isinstance(phrase_id, str) or not phrase_id.strip():
            raise ValueError(f"{source}: invalid id at row {index}")
        if phrase_id in words:
            raise ValueError(f"{source}: duplicate id at row {index}")
        if not isinstance(row.get(field), str):
            raise ValueError(f"{source}: expected string {field} at row {index}")
        words[phrase_id] = normalize(row[field]).split()
        if field == "expected" and not words[phrase_id]:
            raise ValueError(f"{source}: no reference words at row {index}")
    return words


def word_errors(expected: list[str], actual: list[str]) -> int:
    """Levenshtein distance in words, keeping only the previous and current rows."""
    previous = list(range(len(expected) + 1))
    for i, word in enumerate(actual, 1):
        current = [i]
        for j, reference in enumerate(expected, 1):
            distance = min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + (word != reference),
            )
            current.append(distance)
        previous = current
    return previous[-1]


def measure(expected: dict[str, list[str]], path: Path, source: str) -> tuple[int, set[str]]:
    actual = load_words(path, source, "actual")
    missing = expected.keys() - actual.keys()
    extra = actual.keys() - expected.keys()
    if missing or extra:
        raise ValueError(f"{source}: {len(missing)} missing ids, {len(extra)} unexpected ids")

    errors = 0
    missed_endings = set()
    for phrase_id, reference in expected.items():
        words = actual[phrase_id]
        errors += word_errors(reference, words)
        if not words or words[-1] != reference[-1]:
            missed_endings.add(phrase_id)
    return errors, missed_endings


def gate_results(phrases: Path, results: Path, baseline: Optional[Path] = None) -> int:
    expected = load_words(phrases, "phrases", "expected")
    total_words = sum(map(len, expected.values()))
    count = len(expected)
    errors, missed = measure(expected, results, "results")
    if baseline is None:
        prior_errors, prior_missed = 0, set()
    else:
        prior_errors, prior_missed = measure(expected, baseline, "baseline")

    print(f"normalized_wer: {errors / total_words:.6f} ({errors}/{total_words})")
    print(f"final_word_match: {count - len(missed)}/{count}")
    if baseline is not None:
        print(
            f"baseline_normalized_wer: {prior_errors / total_words:.6f} "
            f"({prior_errors}/{total_words})"
        )
        print(f"baseline_final_word_match: {count - len(prior_missed)}/{count}")

    # The reference word count is fixed, so compare exact counts before rounding.
    lost = missed - prior_missed
    if errors > prior_errors:
        print(f"word_errors_increase: {errors - prior_errors}")
    for phrase_id in sorted(lost):
        print(f"lost_ending: {phrase_id}")
    return int(errors > prior_errors or bool(lost))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("prompts")
    score = sub.add_parser("score")
    score.add_argument("results")
    gate = sub.add_parser("gate", help="fail on increased WER or newly missed final words")
    gate.add_argument("results", type=Path, help="JSON array of id and actual pairs")
    gate.add_argument("--phrases", type=Path, default=PHRASES_FILE, help="fixed id and expected pairs")
    gate.add_argument("--baseline", type=Path, help="prior results (default: perfect accuracy)")
    args = parser.parse_args()

    if args.cmd == "init":
        init_template()
        return
    if args.cmd == "prompts":
        print_prompts()
        return
    if args.cmd == "score":
        score_results(Path(args.results))
        return
    if args.cmd == "gate":
        try:
            return gate_results(args.phrases, args.results, args.baseline)
        except ValueError as exc:
            gate.error(str(exc))

    parser.print_help()
    sys.exit(1)


if __name__ == "__main__":
    sys.exit(main())
