"""Offline tests for oncolens.stage_samples."""

from __future__ import annotations

from typing import Any

import pytest

from oncolens import mmai, stage_samples


def patient(
    *texts: str, diagnosis: str = "stage IIIB (T4aN2M0) gastric cancer", n_diagnoses: int = 1
) -> dict[str, Any]:
    line = f"At age 60, the patient was diagnosed with {diagnosis}."
    return {
        "patient_id": "mmai-0",
        "split": "train",
        "source": {"license": mmai.LICENSE},
        "documents": [
            {"seq": i, "type": "clinical_note", "date": None, "text": text, "flag": None}
            for i, text in enumerate(texts)
        ],
        "y": {"diagnoses": mmai.parse_diagnoses("\n".join([line] * n_diagnoses)), "event_history": line},
    }


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        ("pT4a N2 cM0", {("4", "2", "0")}),
        ("cT2N1M0", {("2", "1", "0")}),
        ("T3\u202fN1\u202f(3/28 nodes)\u202fM1a", {("3", "1", "1")}),
        ("ypT1c, N0, M0 and later T2 N0 M0", {("1", "0", "0"), ("2", "0", "0")}),
        ("T2 N1", set()),
        ("T2 N1 MX", set()),
        ("CT2 scan, MRI T1 and T2 weighted", set()),
    ],
)
def test_tnm_codes(text: str, codes: set[tuple[str, str, str]]) -> None:
    assert stage_samples.tnm_codes(text) == codes


@pytest.mark.parametrize(
    "text",
    [
        "Stage IIIB",
        "cStage\u202fIII",
        "stage: 3",
        "staged as clinical IV",
        "**Stage** | II",
        "FIGO IIB",
        "disease (IIIA)",
        "staged initially as cIIIa",
        "**Stage (AJCC 8th ed.):** **III (T4b N1 M0)**",
    ],
)
def test_states_stage(text: str) -> None:
    assert stage_samples.states_stage(text)


@pytest.mark.parametrize(
    "text",
    [
        "pembrolizumab 200 mg IV q3w",
        "cranial nerves II-XII intact",
        "grade III",
        "staging CT was done",
        "clinical stage cT3 N2 M0",
        "T4a N2 M0",
    ],
)
def test_does_not_state_stage(text: str) -> None:
    assert not stage_samples.states_stage(text)


def test_takes_first_document_with_the_code_and_no_stage() -> None:
    sample = stage_samples.stage_sample(
        patient("No code.", "Stage IIIB, T4a N2 M0.", "pT4 N2 M0 tumor.", "T4 N2 M0 again.")
    )
    assert sample is not None
    assert [d["seq"] for d in sample["documents"]] == [2]
    assert sample["y"] == {"stage": "III", "substage": "IIIB", "tnm": "T4 N2 M0"}


def test_model_input_has_no_answer() -> None:
    sample = stage_samples.stage_sample(patient("pT4 N2 M0 tumor."))
    assert sample is not None
    assert set(mmai.model_input(sample)) == {"patient_id", "documents"}


@pytest.mark.parametrize(
    "p",
    [
        patient("T2 N0 M0 tumor."),  # another code than the diagnosis
        patient("T4 N2 M0, restaged ypT1 N0 M0."),  # two codes
        patient("T4 N2 M1.", diagnosis="stage IIIB (T4N2M1) gastric cancer"),  # M1 is stage IV
        patient("T4 N2 M0.", n_diagnoses=2),
        patient("T4 N2 M0.", diagnosis="gastric cancer (T4aN2M0)"),  # no stage in the timeline
        patient("Tis N0 M0.", diagnosis="stage 0 (TisN0M0) breast cancer"),
        patient("T4 N2 M0.", diagnosis="stage IIIB gastric cancer"),  # no code in the timeline
    ],
)
def test_patients_without_a_sample(p: dict[str, Any]) -> None:
    assert stage_samples.stage_sample(p) is None


def test_limit_counts_samples_not_patients() -> None:
    patients = [patient("none"), patient("T4 N2 M0."), patient("T4 N2 M0."), patient("T4 N2 M0.")]
    assert len(list(stage_samples.samples_from_patients(patients, limit=2))) == 2
    assert list(stage_samples.samples_from_patients(patients, limit=0)) == []
