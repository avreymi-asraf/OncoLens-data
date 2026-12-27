"""Collect stage questions from the MMAI synthetic corpus: documents that give the TNM code but not the stage.

One sample is one patient with one document. The document gives a full TNM code (T, N and M) and does not state the
overall stage, so a reader has to work the stage out; the answer is the stage at diagnosis from the generator's
timeline. Everything is done with regular expressions, no model is involved, and the text is never changed.

A sample has the same shape as every patient in this package, with a small ``y``::

    {
      "patient_id": "mmai-3f2a9c41d07e", "split": "train", "source": {...},
      "documents": [{"seq": 4, "type": "pathology_report", "date": None, "text": "...", "flag": None}],
      "y": {"stage": "III", "substage": "IIIB", "tnm": "T4 N2 M0"},
    }

so ``mmai.model_input(sample)`` is what a model may see.

A patient gives a sample when:

* the timeline has exactly one cancer diagnosis, with a stage I to IV and one full TNM code (M1 with a stage other
  than IV is taken as a generator mistake and left out);
* one of the documents gives that same TNM code and no other full one (main T, N and M digits are compared, so "T4a"
  equals "T4"), and nowhere states a stage. The first such document in time is taken.

Requiring the document's code to equal the timeline's drops documents about another moment, such as a restaging after
treatment. ``states_stage`` is strict on purpose: it also refuses "cStage III", "FIGO IIB" and a bare "IIIA", and so
loses a few good documents (neck "level IIA") rather than let an answer through.

Typical use::

    from oncolens import mmai, stage_samples
    for sample in stage_samples.iter_stage_samples(split="train", sample=0.1, limit=200):
        x, answer = mmai.model_input(sample), sample["y"]["stage"]

CLI (JSON Lines)::

    uv run python -m oncolens.stage_samples --split train --sample 0.1 --limit 200 -o /tmp/stage_train.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Generator, Iterable, Iterator, Sequence
from typing import Any

from oncolens import mmai

STAGES = ("I", "II", "III", "IV")

_SEP = r"[\s,;/\-\u2010-\u2013]*"
_PREFIX = r"[cpyra]{0,3}"
_TNM = re.compile(
    rf"(?<![A-Za-z0-9]){_PREFIX}T(?P<t>is|[0-4])[a-d]?[1-3]?(?:\s*\([^)]{{0,12}}\))?"
    rf"{_SEP}{_PREFIX}N(?P<n>[0-3])[a-c]?(?:\s*\([^)]{{0,12}}\))?"
    rf"{_SEP}{_PREFIX}M(?P<m>[01])(?![0-9])",
    re.I,
)
_ROMAN = r"(?<![A-Za-z0-9])[cp]?(?:IV|I{1,3})(?:[A-D][1-3]?)?(?![A-Za-z0-9])"
_ARABIC = r"(?<![A-Za-z0-9])[0-4](?:[A-D][1-3]?)?(?![A-Za-z0-9])"
_STAGE_WORD = r"(?:stag(?:e|es|ed|ing)\b|\bFIGO\b|\bAJCC\b|\bUICC\b)"
_STAGE_WORDS = re.compile(rf"{_STAGE_WORD}(?:.{{0,60}}?{_ROMAN}|[^A-Za-z0-9]{{0,10}}{_ARABIC})", re.I | re.S)
_BARE_SUBSTAGE = re.compile(r"(?<![A-Za-z0-9])[cp]?(?:IV|I{1,3})[A-Ca-c][1-3]?(?![A-Za-z0-9])")
_GROUP = re.compile(r"IV|I{1,3}")


def tnm_codes(text: str) -> set[tuple[str, str, str]]:
    """The distinct full TNM codes in ``text`` as main (T, N, M) digits: "pT4a N2 cM0" -> ("4", "2", "0").

    A code without M, or with an X, is not full and is not returned.
    """
    return {(m["t"].lower(), m["n"], m["m"]) for m in _TNM.finditer(text)}


def states_stage(text: str) -> bool:
    """Whether ``text`` states an overall stage anywhere, in words ("stage 3", "cStage III", "FIGO IIB") or bare
    ("IIIA", "cIIIa"). Strict: a Roman numeral up to 60 characters after a stage word counts, so a text that states no
    stage may be refused, for example "staging CT, then 200 mg IV"."""
    return bool(_STAGE_WORDS.search(text) or _BARE_SUBSTAGE.search(text))


def stage_sample(patient: dict[str, Any]) -> dict[str, Any] | None:
    """The stage question of one patient from ``mmai.iter_patients`` (with ``y``), or None when there is none."""
    diagnoses = patient["y"]["diagnoses"]
    if len(diagnoses) != 1 or not diagnoses[0]["stage"]:
        return None
    substage = diagnoses[0]["stage"]
    group = _GROUP.match(substage)
    codes = tnm_codes(diagnoses[0]["text"])
    if not group or len(codes) != 1:
        return None
    t, n, m = next(iter(codes))
    if m == "1" and group.group(0) != "IV":
        return None
    for document in patient["documents"]:
        if document["flag"] is None and tnm_codes(document["text"]) == codes and not states_stage(document["text"]):
            return {
                "patient_id": patient["patient_id"],
                "split": patient["split"],
                "source": patient["source"],
                "documents": [document],
                "y": {"stage": group.group(0), "substage": substage, "tnm": f"T{t} N{n} M{m}"},
            }
    return None


def samples_from_patients(patients: Iterable[dict[str, Any]], *, limit: int | None = None) -> Iterator[dict[str, Any]]:
    """The stage questions of ``patients``, at most one each and ``limit`` in all; the network-free core."""
    if limit is not None and limit <= 0:
        return
    found = 0
    for patient in patients:
        question = stage_sample(patient)
        if question is None:
            continue
        yield question
        found += 1
        if limit is not None and found >= limit:
            return


def iter_stage_samples(
    *,
    split: str | None = None,
    sample: float | None = None,
    limit: int | None = None,
    with_dates: bool = False,
    revision: str = mmai.REVISION,
) -> Generator[dict[str, Any], None, None]:
    """Stream stage questions from the Hub. ``limit`` counts questions; the rest is as in ``mmai.iter_patients``.

    The file is sorted by clinical trial, so use ``sample=`` for a spread over cancer types: ``limit`` alone returns
    the first, similar patients. About one patient in ten gives a question.
    """
    patients = mmai.iter_patients(split=split, sample=sample, with_dates=with_dates, revision=revision)
    try:
        yield from samples_from_patients(patients, limit=limit)
    finally:
        patients.close()


def main(argv: Sequence[str] | None = None) -> None:
    """Write stage questions as JSON Lines."""
    parser = argparse.ArgumentParser(
        prog="python -m oncolens.stage_samples", description=(__doc__ or "").split("\n")[0]
    )
    parser.add_argument("--split", choices=mmai.SPLITS)
    parser.add_argument("--sample", type=float, help="deterministic fraction of patients, spread over the file")
    parser.add_argument("--limit", type=int, help="number of questions (default: all)")
    parser.add_argument("--dates", action="store_true", help="attach document dates (~3-4 min extra up front)")
    parser.add_argument("-o", "--output", required=True, help="JSONL path, outside this repo")
    args = parser.parse_args(argv)
    questions = iter_stage_samples(split=args.split, sample=args.sample, limit=args.limit, with_dates=args.dates)
    with open(args.output, "w", encoding="utf-8") as out:
        for question in questions:
            out.write(json.dumps(question, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
