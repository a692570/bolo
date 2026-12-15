"""Offline CLI tests using only synthetic results and the checked-in phrase set."""

import json
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "eval_dictation.py"
PHRASES = [
    {"id": "a", "expected": "I'm sending parcels."},
    {"id": "b", "expected": "Call tomorrow."},
]


def run_cli(tmp_path, *args):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )


def gate(tmp_path, results, baseline=None, phrases=PHRASES):
    args = ["gate", "results.json", "--phrases", "phrases.json"]
    inputs = {"phrases": phrases, "results": results}
    if baseline is not None:
        args.extend(["--baseline", "baseline.json"])
        inputs["baseline"] = baseline
    for name, rows in inputs.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(rows), encoding="utf-8")
    return run_cli(tmp_path, *args)


def test_default_gate_accepts_existing_template_and_score_still_works(tmp_path):
    rows = json.loads(run_cli(tmp_path, "init").stdout)
    for row in rows:
        row["actual"] = row["expected"].upper()
    (tmp_path / "eval_results.json").write_text(json.dumps(rows), encoding="utf-8")
    result = run_cli(tmp_path, "gate", "eval_results.json")
    assert result.returncode == 0
    assert "normalized_wer: 0.000000" in result.stdout
    assert f"final_word_match: {len(rows)}/{len(rows)}" in result.stdout
    (tmp_path / "baseline.json").write_text(json.dumps(rows[::-1]), encoding="utf-8")
    compared = run_cli(tmp_path, "gate", "eval_results.json", "--baseline", "baseline.json")
    assert compared.returncode == 0
    assert "baseline_normalized_wer: 0.000000" in compared.stdout
    legacy = run_cli(tmp_path, "score", "eval_results.json")
    assert legacy.returncode == 0
    assert f"normalized_match: {len(rows)}/{len(rows)}" in legacy.stdout


def test_corpus_wer_uses_fixed_references_and_counts_empty_transcript(tmp_path):
    result = gate(tmp_path, [
        {"id": "b", "actual": ""},
        {"id": "a", "actual": "I am mailing private parcels!", "expected": "I am mailing private parcels!"},
    ])
    assert result.returncode == 1
    # One substitution, one insertion, two deletions. "I'm" expands to two words.
    assert "normalized_wer: 0.666667 (4/6)" in result.stdout
    assert "final_word_match: 1/2" in result.stdout
    assert "lost_ending: b" in result.stdout
    for word in ("sending", "tomorrow", "private", "parcels"):
        assert word not in result.stdout + result.stderr


def test_new_lost_ending_fails_even_when_wer_improves_and_total_endings_tie(tmp_path):
    result = gate(
        tmp_path,
        [{"id": "b", "actual": "Call"}, {"id": "a", "actual": "I am sending parcels!"}],
        baseline=[{"id": "a", "actual": "I am"}, {"id": "b", "actual": "Call tomorrow"}],
    )
    assert result.returncode == 1
    assert "normalized_wer: 0.166667 (1/6)" in result.stdout
    assert "baseline_normalized_wer: 0.333333 (2/6)" in result.stdout
    assert "lost_ending: b" in result.stdout
    assert "lost_ending: a" not in result.stdout
    assert "parcels" not in result.stdout + result.stderr


@pytest.mark.parametrize("actual, status", [("Call", 0), ("Call tomorrow", 0), ("", 1)])
def test_baseline_allows_existing_miss_but_rejects_higher_wer(tmp_path, actual, status):
    first = {"id": "a", "actual": "I am sending parcels"}
    result = gate(
        tmp_path,
        [first, {"id": "b", "actual": actual}],
        baseline=[{"id": "b", "actual": "Call"}, first],
    )
    assert result.returncode == status
    assert "lost_ending" not in result.stdout
    if status:
        assert "word_errors_increase: 1" in result.stdout


@pytest.mark.parametrize("source", ["phrases", "results", "baseline"])
@pytest.mark.parametrize("problem", ["duplicate", "missing", "unexpected"])
def test_rejects_invalid_id_sets(tmp_path, source, problem):
    rows = [{"id": row["id"], "actual": row["expected"]} for row in PHRASES]
    inputs = {"phrases": PHRASES.copy(), "results": rows.copy(), "baseline": rows.copy()}
    target = inputs[source]
    if problem == "duplicate":
        target.append(target[0])
    elif problem == "missing":
        target.pop()
    else:
        target.append({"id": "extra", "actual": "private", "expected": "private"})
    result = gate(tmp_path, **inputs)
    assert result.returncode == 2
    assert ("duplicate id" if problem == "duplicate" else "missing ids") in result.stderr
    assert "private" not in result.stderr
    assert not result.stdout


@pytest.mark.parametrize("row", [{"id": "a"}, {"id": "a", "actual": None}, {"actual": "private"}])
def test_invalid_rows_do_not_count_as_empty_transcripts(tmp_path, row):
    result = gate(tmp_path, [row], phrases=PHRASES[:1])
    assert result.returncode == 2
    assert "results:" in result.stderr
    assert "private" not in result.stderr


@pytest.mark.parametrize("phrases", [[], [{"id": "a", "expected": "..."}]])
def test_rejects_empty_reference(tmp_path, phrases):
    result = gate(tmp_path, [{"id": "a", "actual": ""}], phrases=phrases)
    assert result.returncode == 2
    assert "phrases:" in result.stderr


def test_malformed_json_returns_usage_error_without_transcript(tmp_path):
    (tmp_path / "results.json").write_text('[{"actual":"private"', encoding="utf-8")
    result = run_cli(tmp_path, "gate", "results.json")
    assert result.returncode == 2
    assert "results: cannot read JSON" in result.stderr
    assert "private" not in result.stderr
    assert not result.stdout
