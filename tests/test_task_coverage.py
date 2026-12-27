"""Tests of the coverage rules of the task lint (``MEDS_DEV.tasks.coverage``, the ``--coverage`` option).

No dataset is needed: every test plants a task and a dataset's ``coverage.yaml`` and checks which of the two
rules fire. ``C1``: the label is read later after the prediction time than the dataset collected data. ``C2``:
the label reads death later after the hospital discharge than the dataset follows deaths.
"""

import json
import textwrap
from pathlib import Path

import pytest
import yaml

from MEDS_DEV import DATASETS
from MEDS_DEV.tasks.coverage import (
    COVERAGE_KEYS,
    STAY_ALLOWANCE_DAYS,
    Coverage,
    load_coverage,
    load_coverage_dir,
)
from MEDS_DEV.tasks.leakage import INFO, WARNING, Finding, lint_task, main

DATASET = "PLANTED"

PREDICATES = """
predicates:
  hospital_admission:
    code: HOSPITAL_ADMISSION
  hospital_discharge:
    code: HOSPITAL_DISCHARGE
  icu_discharge:
    code: ICU_DISCHARGE
  mi:
    code: MI
"""

# Predict at `trigger` whether `label` happens in the `horizon` after a `gap`.
TASK = """
metadata:
  description: A planted task.
  supported_datasets:
    - {dataset}
{metadata}
predicates:
  hospital_admission: ???
  hospital_discharge: ???
  icu_discharge: ???
  mi: ???
  death:
    code:
      regex: MEDS_DEATH.*
  death_or_admission:
    expr: or(death, hospital_admission)
trigger: {trigger}
windows:
  input:
    start: null
    end: {index}
    start_inclusive: true
    end_inclusive: true
    index_timestamp: end
  gap:
    start: input.end
    end: start + {gap}
    start_inclusive: false
    end_inclusive: true
  target:
    start: gap.end
    end: {end}
    start_inclusive: false
    end_inclusive: true
    label: {label}
"""

SOURCE = "https://example.org/dataset"


def coverage(days: float | None = None, death: float | None = None) -> Coverage:
    return Coverage(
        collection_days=days,
        collection_period=None,
        collection_source=SOURCE if days is not None else "unknown",
        death_after_discharge_days=death,
        death_source=SOURCE if death is not None else "unknown",
    )


def write_task(
    tmp_path: Path,
    label: str = "mi",
    end: str = "start + 30d",
    trigger: str = "hospital_discharge",
    index: str = "trigger",
    gap: str = "0d",
    metadata: str = "",
) -> tuple[Path, Path]:
    """Writes a planted task and its dataset's predicates; returns the task file and the datasets folder."""
    datasets_dir = tmp_path / "datasets"
    (datasets_dir / DATASET).mkdir(parents=True, exist_ok=True)
    (datasets_dir / DATASET / "predicates.yaml").write_text(PREDICATES)
    task_fp = tmp_path / "tasks" / "planted.yaml"
    task_fp.parent.mkdir(exist_ok=True)
    task_fp.write_text(
        TASK.format(
            dataset=DATASET,
            label=label,
            end=end,
            trigger=trigger,
            index=index,
            gap=gap,
            metadata=textwrap.indent(textwrap.dedent(metadata), "  "),
        )
    )
    return task_fp, datasets_dir


def found(tmp_path: Path, cov: Coverage, **task) -> list[Finding]:
    """The coverage findings of a planted task on a dataset with coverage ``cov``."""
    task_fp, datasets_dir = write_task(tmp_path, **task)
    report = lint_task("planted", task_fp, datasets_dir, coverage={DATASET: cov})
    assert "L0" not in {f.rule for f in report.findings}, report.findings
    return [f for f in report.findings if f.rule.startswith("C")]


def rules(findings: list[Finding]) -> list[str]:
    return [f.rule for f in findings]


# ---------------------------------------------------------------------------------------------------------
# C1: the collection period
# ---------------------------------------------------------------------------------------------------------


def test_c1_planted_five_years_on_two_years_of_data(tmp_path):
    """The build sheet's planted case: one C1 for a 5-year window, none for 30 days or a window to the record
    end."""
    two_years = coverage(days=730)
    findings = found(tmp_path, two_years, end="start + 1825d")
    assert rules(findings) == ["C1"]
    assert findings[0].severity == WARNING
    assert findings[0].datasets == [DATASET]
    assert "+1825d" in findings[0].message and "730 days" in findings[0].message

    assert found(tmp_path, two_years, end="start + 30d") == []
    assert found(tmp_path, two_years, end="start -> _RECORD_END") == []
    assert found(tmp_path, two_years, end="start -> hospital_admission") == []


def test_c1_needs_a_window_longer_than_the_collection_period(tmp_path):
    """Exactly as long as the collection period is not flagged; one day more is."""
    assert found(tmp_path, coverage(days=730), end="start + 730d") == []
    assert rules(found(tmp_path, coverage(days=730), end="start + 731d")) == ["C1"]
    assert found(tmp_path, coverage(days=731), end="start + 731d") == []


def test_c1_counts_from_the_prediction_time_not_the_window_start(tmp_path):
    """A 30-day gap and a 710-day window end 740 days after the prediction time."""
    assert rules(found(tmp_path, coverage(days=730), gap="30d", end="start + 710d")) == ["C1"]
    assert found(tmp_path, coverage(days=730), gap="30d", end="start + 700d") == []
    # The prediction time is a day after the trigger; the window is still counted from the prediction time.
    assert found(tmp_path, coverage(days=730), index="trigger + 24h", end="start + 730d") == []


def test_c1_unknown_collection_period_is_silent(tmp_path):
    assert found(tmp_path, coverage(days=None), end="start + 3650d") == []


# ---------------------------------------------------------------------------------------------------------
# C2: death follow-up after discharge
# ---------------------------------------------------------------------------------------------------------


def test_c2_death_after_discharge_on_in_hospital_deaths(tmp_path):
    """Death within 30 days of a discharge cannot be seen where deaths are recorded in hospital only."""
    findings = found(tmp_path, coverage(death=0), label="death")
    assert rules(findings) == ["C2"]
    assert findings[0].severity == WARNING
    assert "in hospital only" in findings[0].message and "a hospital discharge" in findings[0].message
    # The same holds for a label that is death or something else.
    assert rules(found(tmp_path, coverage(death=0), label="death_or_admission")) == ["C2"]
    # A label that does not read death is not concerned.
    assert found(tmp_path, coverage(death=0), label="mi") == []
    assert found(tmp_path, coverage(death=0), label="hospital_admission") == []


def test_c2_follow_up_at_least_as_long_as_the_window(tmp_path):
    assert found(tmp_path, coverage(death=30), label="death") == []
    assert rules(found(tmp_path, coverage(death=29), label="death")) == ["C2"]
    assert found(tmp_path, coverage(death=365), label="death", gap="30d", end="start + 335d") == []
    findings = found(tmp_path, coverage(death=365), label="death", gap="30d", end="start + 336d")
    assert rules(findings) == ["C2"]
    assert "up to 365 days after discharge" in findings[0].message


def test_c2_registry_or_unknown_follow_up_is_silent(tmp_path):
    assert found(tmp_path, coverage(death=float("inf")), label="death", end="start + 3650d") == []
    assert found(tmp_path, coverage(death=None), label="death", end="start + 3650d") == []


def test_c2_window_ending_at_an_event_is_exempt(tmp_path):
    """In-hospital mortality: the window ends at the discharge, so no death after discharge is asked for."""
    cov = coverage(death=0)
    assert (
        found(tmp_path, cov, label="death", trigger="hospital_admission", end="start -> hospital_discharge")
        == []
    )
    assert found(tmp_path, cov, label="death", end="start -> _RECORD_END") == []


def test_c2_prediction_time_inside_a_stay_gets_the_stay_allowance(tmp_path):
    """From an admission, the discharge is taken to follow within 90 days: only longer windows are flagged."""
    assert STAY_ALLOWANCE_DAYS == 90
    in_hospital = coverage(death=0)
    for trigger in ("hospital_admission", "icu_discharge"):  # an ICU discharge is not a hospital discharge
        assert found(tmp_path, in_hospital, label="death", trigger=trigger, end="start + 30d") == []
        assert found(tmp_path, in_hospital, label="death", trigger=trigger, end="start + 90d") == []
        findings = found(tmp_path, in_hospital, label="death", trigger=trigger, end="start + 91d")
        assert rules(findings) == ["C2"]
        assert "at most 90 days before the hospital discharge" in findings[0].message
    one_year = coverage(death=365)
    assert found(tmp_path, one_year, label="death", trigger="hospital_admission", end="start + 455d") == []
    assert rules(
        found(tmp_path, one_year, label="death", trigger="hospital_admission", end="start + 456d")
    ) == ["C2"]


def test_c2_prediction_time_a_fixed_time_after_the_discharge(tmp_path):
    """A prediction time one day after the discharge needs one more day of follow-up."""
    cov = coverage(death=30)
    assert found(tmp_path, cov, label="death", index="trigger", end="start + 30d") == []
    findings = found(tmp_path, cov, label="death", index="trigger + 24h", end="start + 30d")
    assert rules(findings) == ["C2"]
    assert "+1d from a hospital discharge" in findings[0].message


def test_c2_prediction_time_placed_at_a_later_discharge(tmp_path):
    """Triggered by the admission, predicted at the discharge that ends the stay: no stay allowance."""
    cov = coverage(death=0)
    task = {"label": "death", "trigger": "hospital_admission", "end": "start + 30d"}
    assert rules(found(tmp_path, cov, index="trigger -> hospital_discharge", **task)) == ["C2"]
    assert found(tmp_path, cov, index="trigger -> icu_discharge", **task) == []
    assert found(tmp_path, cov, index="trigger", **task) == []
    # Triggered by a discharge but predicted at the next admission: inside a stay again.
    task = {"label": "death", "trigger": "hospital_discharge", "index": "trigger -> hospital_admission"}
    assert found(tmp_path, cov, end="start + 30d", **task) == []
    assert rules(found(tmp_path, cov, end="start + 91d", **task)) == ["C2"]


def test_c2_prediction_time_before_the_discharge_is_inside_the_stay():
    """Predicted a day before the discharge that triggers the task: the stay allowance applies."""
    from aces.config import EventConfig, PlainPredicateConfig, TaskExtractorConfig, WindowConfig

    from MEDS_DEV.tasks.coverage import lint_coverage, since_hospital_discharge
    from MEDS_DEV.tasks.timing import task_timing

    def cfg(end: str) -> TaskExtractorConfig:
        return TaskExtractorConfig(
            predicates={
                "hospital_discharge": PlainPredicateConfig("HOSPITAL_DISCHARGE"),
                "death": PlainPredicateConfig("MEDS_DEATH"),
            },
            trigger=EventConfig("hospital_discharge"),
            windows={
                "input": WindowConfig("end - 24h", "trigger", True, True, index_timestamp="start"),
                "target": WindowConfig("input.start", end, False, True, label="death"),
            },
        )

    timing = task_timing(cfg("start + 30d"))
    assert str(timing.offset("input.start", "trigger")) == "[-1d, -1d]"
    assert since_hospital_discharge(cfg("start + 30d"), timing) is None
    assert lint_coverage(cfg("start + 30d"), coverage(death=0)) == []
    assert rules(lint_coverage(cfg("start + 91d"), coverage(death=0))) == ["C2"]


def test_both_rules_can_fire_for_one_pair(tmp_path):
    assert rules(found(tmp_path, coverage(days=730, death=0), label="death", end="start + 1095d")) == [
        "C1",
        "C2",
    ]


# ---------------------------------------------------------------------------------------------------------
# The lint around the rules
# ---------------------------------------------------------------------------------------------------------


def test_coverage_is_applied_per_dataset(tmp_path):
    """Only datasets with a coverage entry are checked, and each finding names its dataset."""
    task_fp, datasets_dir = write_task(tmp_path, end="start + 1825d")
    assert [f for f in lint_task("planted", task_fp, datasets_dir).findings if f.rule.startswith("C")] == []
    other = {"OTHER": coverage(days=10)}
    assert lint_task("planted", task_fp, datasets_dir, coverage=other).findings == []

    (datasets_dir / "SHORT").mkdir()
    (datasets_dir / "SHORT" / "predicates.yaml").write_text(PREDICATES)
    task_fp.write_text(task_fp.read_text().replace(f"    - {DATASET}\n", f"    - {DATASET}\n    - SHORT\n"))
    both = {DATASET: coverage(days=3650), "SHORT": coverage(days=730)}
    findings = lint_task("planted", task_fp, datasets_dir, coverage=both).findings
    assert [(f.rule, f.datasets) for f in findings] == [("C1", ["SHORT"])]


def test_declared_coverage_finding_is_info(tmp_path):
    metadata = """
    leakage_exceptions:
      - rule: C1
        reason: Kept to compare with the source, which used the same window.
    """
    findings = found(tmp_path, coverage(days=730), end="start + 1825d", metadata=metadata)
    assert [(f.rule, f.severity, f.declared) for f in findings] == [("C1", INFO, True)]


def write_coverage(folder: Path, **values) -> Path:
    content = {
        "collection_days": 730,
        "collection_period": "2014 and 2015",
        "collection_source": SOURCE,
        "death_after_discharge_days": 0,
        "death_source": "README.md, Deaths",
    } | values
    fp = folder / "coverage.yaml"
    fp.write_text(yaml.safe_dump(content))
    return fp


def test_cli_coverage_never_changes_the_exit_status(tmp_path, capsys):
    task_fp, datasets_dir = write_task(tmp_path, label="death", end="start + 1825d")
    write_coverage(datasets_dir / DATASET)
    args = ["--tasks-dir", str(task_fp.parent), "--datasets-dir", str(datasets_dir)]

    assert main([*args, "--fail-on", "warning"]) == 0
    assert "C1" not in capsys.readouterr().out  # the coverage rules are opt-in

    out_fp = tmp_path / "out.json"
    assert main([*args, "--coverage", "--fail-on", "warning", "--json", str(out_fp)]) == 0
    printed = capsys.readouterr().out
    assert f"planted: C1 warning [{DATASET}]:" in printed and f"planted: C2 warning [{DATASET}]:" in printed
    out = json.loads(out_fp.read_text())
    assert {"C1", "C2"} <= set(out["rules"])
    assert out["summary"]["C1"] == {"warning": 1} and out["summary"]["C2"] == {"warning": 1}
    (task,) = out["tasks"]
    assert [(f["rule"], f["severity"], f["datasets"]) for f in task["findings"]] == [
        ("C1", "warning", [DATASET]),
        ("C2", "warning", [DATASET]),
    ]


def test_cli_coverage_dir_and_missing_files(tmp_path, capsys):
    """Coverage can come from another folder; a dataset without a file is named and not checked."""
    task_fp, datasets_dir = write_task(tmp_path, end="start + 1825d")
    args = ["--tasks-dir", str(task_fp.parent), "--datasets-dir", str(datasets_dir), "--coverage"]
    assert main(args) == 0
    printed = capsys.readouterr().out
    assert "C1" not in printed and f"No coverage.yaml (not checked): {DATASET}" in printed

    elsewhere = tmp_path / "elsewhere" / DATASET
    elsewhere.mkdir(parents=True)
    write_coverage(elsewhere)
    assert main([*args, "--coverage-dir", str(elsewhere.parent)]) == 0
    printed = capsys.readouterr().out
    assert "planted: C1 warning" in printed and "No coverage.yaml" not in printed


def test_cli_rejects_an_invalid_coverage_file(tmp_path, capsys):
    task_fp, datasets_dir = write_task(tmp_path)
    write_coverage(datasets_dir / DATASET, death_source="unknown")
    with pytest.raises(SystemExit) as e:
        main(["--tasks-dir", str(task_fp.parent), "--datasets-dir", str(datasets_dir), "--coverage"])
    assert e.value.code == 2
    assert "death_source must name where it can be checked" in capsys.readouterr().err


# ---------------------------------------------------------------------------------------------------------
# The coverage files
# ---------------------------------------------------------------------------------------------------------


def test_coverage_file_validation(tmp_path):
    assert load_coverage(write_coverage(tmp_path)) == Coverage(
        730, "2014 and 2015", SOURCE, 0, "README.md, Deaths"
    )
    assert load_coverage(write_coverage(tmp_path, death_after_discharge_days=float("inf"))) is not None
    unknown = {"collection_days": None, "collection_period": None, "collection_source": "unknown"}
    assert load_coverage(write_coverage(tmp_path, **unknown)).collection_days is None

    for bad in (
        {"collection_source": "unknown"},  # a value without a source
        {"death_source": " Unknown "},
        {"death_source": ""},
        {"collection_days": 0},
        {"collection_days": "two years"},
        {"collection_days": float("inf")},
        {"collection_days": True},
        {"death_after_discharge_days": -1},
        {"death_after_discharge_days": "in hospital"},
        {"collection_period": 2020},
        {"follow_up_days": 30},  # an unknown key
    ):
        with pytest.raises(ValueError):
            load_coverage(write_coverage(tmp_path, **bad))

    fp = tmp_path / "coverage.yaml"
    fp.write_text("collection_days: 730\n")  # missing keys
    with pytest.raises(ValueError, match="exactly the keys"):
        load_coverage(fp)
    with pytest.raises(ValueError, match=str(tmp_path)):  # the folder loader names the file
        load_coverage_dir(tmp_path.parent)


def test_registered_coverage_files_are_valid():
    """Every dataset's ``coverage.yaml`` loads, and every value in it names a source (see ``Coverage``)."""
    paths = {name: dataset["coverage"] for name, dataset in DATASETS.items() if dataset["coverage"]}
    assert paths, "No dataset has a coverage file"
    for name, path in paths.items():
        try:
            cov = load_coverage(path)
        except ValueError as e:
            raise AssertionError(f"{name}: {e}") from e
        assert set(vars(cov)) == set(COVERAGE_KEYS)
        if cov.collection_days is not None:
            assert cov.collection_period, f"{name}: collection_days needs the period in words"
            assert 30 <= cov.collection_days <= 80 * 366, f"{name}: implausible collection_days"
    assert Path(str(DATASETS["MIMIC-IV"]["coverage"])).name == "coverage.yaml"


def test_registered_tasks_lint_with_coverage():
    """Registered tasks lint with the coverage rules: they only warn, and only about the datasets listed."""
    from importlib.resources import files

    from MEDS_DEV.tasks.leakage import discover_tasks, lint_tasks

    datasets_dir = Path(str(files("MEDS_DEV.datasets")))
    cov = load_coverage_dir(datasets_dir)
    assert set(cov) <= set(DATASETS)
    tasks = discover_tasks(Path(str(files("MEDS_DEV.tasks"))))
    some = {k: v for k, v in tasks.items() if k.startswith(("readmission/", "mortality/post_discharge/"))}
    assert some
    for report in lint_tasks(some, datasets_dir, coverage=cov):
        for f in report.findings:
            if f.rule.startswith("C"):
                assert f.severity in (WARNING, INFO)
                assert len(f.datasets) >= 1 and set(f.datasets) <= set(report.datasets)
