"""Static coverage rules of the MEDS-DEV task lint: can a dataset show the outcome that a task asks for?

A task lists the datasets it supports. ACES labels a record that ends before the label window does as
negative, so a dataset that collected two years of data cannot show a five-year outcome, and a dataset that
records deaths in hospital only cannot show a death after discharge. These rules find such task and dataset
pairs from the task file and one small metadata file per dataset, ``coverage.yaml``. They read no data, they
are warnings, and they never change the exit status of ``meds-dev-lint-tasks``.

Rules (see :data:`MEDS_DEV.tasks.leakage.RULES`):

- ``C1`` (warning): the label is read until a fixed time after the prediction time that is longer than the
  whole period over which the dataset collected data, so no record can cover the label window.
- ``C2`` (warning): the label reads death until a fixed time after the prediction time, and that time, counted
  from the hospital discharge, is longer than the dataset follows deaths after discharge. The discharge is the
  prediction time if the prediction time is placed at a hospital discharge; otherwise it is taken to follow
  the prediction time within :data:`STAY_ALLOWANCE_DAYS` days (the rest of the stay).

A label that is read until an event or until the end of the record (a window that ends at a discharge, say)
has no fixed horizon and is exempt from both rules. A value that ``coverage.yaml`` gives as unknown (``null``)
switches its rule off for that dataset. What the rules cannot see is the follow-up of each patient, which is
shorter than the collection period and needs the data.

``coverage.yaml`` has five keys, all required::

    collection_days: 731                # days over which the dataset collected data, or null
    collection_period: 2020 and 2021    # the same in words, or null
    collection_source: https://...      # where a reader can check it ("unknown" if null)
    death_after_discharge_days: 0       # longest time after a hospital discharge at which a death is still
                                        # recorded: 0 (deaths in hospital only), a number of days, .inf (a
                                        # linked death registry with no stated limit), or null (unknown)
    death_source: README.md, "Deaths"   # where a reader can check it ("unknown" if null)
"""

from __future__ import annotations

import dataclasses
import math
from typing import TYPE_CHECKING, Any

import yaml
from aces.config import PlainPredicateConfig
from aces.types import ANY_EVENT_COLUMN

from .leakage import RULES, Finding
from .timing import INF, PLAIN, format_offset, task_timing

if TYPE_CHECKING:
    from pathlib import Path

    from aces.config import TaskExtractorConfig

    from .timing import Read, TaskTiming

DAY = 86400.0

#: How long after a prediction time that is not a hospital discharge the discharge is taken to follow (days).
STAY_ALLOWANCE_DAYS = 90

COVERAGE_FILE = "coverage.yaml"
COVERAGE_KEYS = (
    "collection_days",
    "collection_period",
    "collection_source",
    "death_after_discharge_days",
    "death_source",
)
UNKNOWN = "unknown"


def _is_number(x: Any) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool) and not math.isnan(x)


@dataclasses.dataclass(frozen=True)
class Coverage:
    """What a dataset can show, from its documentation: the contents of a ``coverage.yaml``.

    Args:
        collection_days: The number of days over which the dataset collected data, or ``None`` if unknown.
        collection_period: The same in words (``"2020 and 2021"``), or ``None``.
        collection_source: Where a reader can check the period: a link or a README section.
        death_after_discharge_days: The longest time after a hospital discharge at which the dataset still
            records a death: ``0`` for deaths in hospital only, ``inf`` for a linked death registry with no
            stated limit, ``None`` if unknown.
        death_source: Where a reader can check the death follow-up.

    Examples:
        >>> c = Coverage(730, "2014 and 2015", "https://example.org/a", 0, "README.md, Deaths")
        >>> c.collection_days, c.death_after_discharge_days
        (730, 0)
        >>> Coverage(None, None, "unknown", None, "unknown").collection_days is None
        True
        >>> Coverage(730, "2014 and 2015", "unknown", None, "unknown")
        Traceback (most recent call last):
            ...
        ValueError: collection_days is given, so collection_source must name where it can be checked
        >>> Coverage(-1, None, "https://example.org/a", None, "unknown")
        Traceback (most recent call last):
            ...
        ValueError: collection_days must be a positive, finite number of days or null. Got -1
        >>> Coverage(None, None, "unknown", "one year", "https://example.org/a")
        Traceback (most recent call last):
            ...
        ValueError: death_after_discharge_days must be 0, a number of days, .inf or null. Got 'one year'
    """

    collection_days: float | None
    collection_period: str | None
    collection_source: str
    death_after_discharge_days: float | None
    death_source: str

    def __post_init__(self) -> None:
        days = self.collection_days
        if days is not None and not (_is_number(days) and 0 < days < INF):
            raise ValueError(
                f"collection_days must be a positive, finite number of days or null. Got {days!r}"
            )
        if self.collection_period is not None and not isinstance(self.collection_period, str):
            raise ValueError(f"collection_period must be text or null. Got {self.collection_period!r}")
        death = self.death_after_discharge_days
        if death is not None and not (_is_number(death) and death >= 0):
            raise ValueError(
                f"death_after_discharge_days must be 0, a number of days, .inf or null. Got {death!r}"
            )
        for value, key in ((days, "collection"), (death, "death")):
            source = getattr(self, f"{key}_source")
            if not (isinstance(source, str) and source.strip()):
                raise ValueError(f"{key}_source must be text ('{UNKNOWN}' if there is none). Got {source!r}")
            if value is not None and source.strip().lower() == UNKNOWN:
                name = "collection_days" if key == "collection" else "death_after_discharge_days"
                raise ValueError(f"{name} is given, so {key}_source must name where it can be checked")


def load_coverage(fp: Path) -> Coverage:
    """Reads and validates one ``coverage.yaml``.

    Examples:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     fp = Path(tmp) / "coverage.yaml"
        ...     _ = fp.write_text(
        ...         "collection_days: 5479\\ncollection_period: 2008 to 2022\\n"
        ...         "collection_source: https://example.org/a\\n"
        ...         "death_after_discharge_days: .inf\\ndeath_source: https://example.org/b\\n"
        ...     )
        ...     load_coverage(fp).death_after_discharge_days
        inf
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     fp = Path(tmp) / "coverage.yaml"
        ...     _ = fp.write_text("collection_days: 5479\\n")
        ...     load_coverage(fp)
        Traceback (most recent call last):
            ...
        ValueError: coverage.yaml must have exactly the keys collection_days, collection_period,
        collection_source, death_after_discharge_days, death_source. Got collection_days
    """
    raw = yaml.safe_load(fp.read_text())
    if not isinstance(raw, dict) or set(raw) != set(COVERAGE_KEYS):
        got = ", ".join(map(str, raw)) if isinstance(raw, dict) else repr(raw)
        raise ValueError(f"{fp.name} must have exactly the keys {', '.join(COVERAGE_KEYS)}. Got {got}")
    return Coverage(**raw)


def load_coverage_dir(datasets_dir: Path) -> dict[str, Coverage]:
    """The :class:`Coverage` of every dataset folder under ``datasets_dir`` that has a ``coverage.yaml``."""
    out = {}
    for fp in sorted(datasets_dir.glob(f"*/{COVERAGE_FILE}")):
        try:
            out[fp.parent.name] = load_coverage(fp)
        except (ValueError, TypeError, yaml.YAMLError) as e:
            raise ValueError(f"{fp}: {e}") from e
    return out


def _is_death(cfg: TaskExtractorConfig, name: str) -> bool:
    """Whether a plain predicate is a death, by its name or a ``MEDS_DEATH`` code."""
    lowered = name.lower()
    if any(word in lowered for word in ("death", "dead", "died", "deceased")):
        return True
    p = cfg.predicates.get(name)
    return isinstance(p, PlainPredicateConfig) and "MEDS_DEATH" in str(p.code)


def _is_hospital_discharge(name: str | None) -> bool:
    """Whether a predicate is a discharge from the hospital (or the emergency department), by its name."""
    lowered = (name or "").lower()
    return "discharge" in lowered and "icu" not in lowered


def _horizon(reads: list[Read]) -> float | None:
    """The latest time after the reference that ``reads`` reach, in seconds; ``None`` without a fixed one."""
    events = [r for r in reads if r.kind in (PLAIN, ANY_EVENT_COLUMN)]
    if not events:
        return None
    latest = max(r.offset.hi.at for r in events)
    return None if latest == INF else latest


def since_hospital_discharge(cfg: TaskExtractorConfig, t: TaskTiming) -> float | None:
    """Seconds from the hospital discharge that places the prediction time to the prediction time.

    ``None`` if the prediction time is not placed at, or a fixed time after, a hospital discharge: the trigger
    or a window bound set by a discharge event, followed by fixed offsets only (a bound set by another event
    lies an unknown time later, so it is not at the discharge).

    Examples:
        >>> from aces.config import EventConfig, TaskExtractorConfig, WindowConfig
        >>> preds = {
        ...     "hospital_discharge": PlainPredicateConfig("DISCHARGE"),
        ...     "admission": PlainPredicateConfig("ADMISSION"),
        ...     "death": PlainPredicateConfig("MEDS_DEATH"),
        ... }
        >>> def cfg(trigger: str, end: str) -> TaskExtractorConfig:
        ...     return TaskExtractorConfig(
        ...         predicates=preds,
        ...         trigger=EventConfig(trigger),
        ...         windows={
        ...             "input": WindowConfig(None, end, True, True, index_timestamp="end"),
        ...             "target": WindowConfig("input.end", "start + 30d", False, True, label="death"),
        ...         },
        ...     )
        >>> at_discharge, after_admission = cfg("hospital_discharge", "trigger"), cfg("admission", "trigger")
        >>> since_hospital_discharge(at_discharge, task_timing(at_discharge))
        0.0
        >>> since_hospital_discharge(after_admission, task_timing(after_admission)) is None
        True
        >>> day_later = cfg("hospital_discharge", "trigger + 24h")
        >>> since_hospital_discharge(day_later, task_timing(day_later))
        86400.0
    """
    index = t.index_point or "trigger"
    anchor = "trigger" if _is_hospital_discharge(cfg.trigger.predicate) else None
    for point, step in t.path(index):
        if step.kind == "event" and _is_hospital_discharge(step.predicate):
            anchor = point
    if anchor is None:
        return None
    since = t.offset(index, anchor)
    return since.hi.at if since.lo.at >= 0 and since.hi.at < INF else None


def _days(n: float) -> str:
    return f"{n:g} day{'' if n == 1 else 's'}"


def lint_coverage(
    cfg: TaskExtractorConfig, coverage: Coverage, timing: TaskTiming | None = None
) -> list[Finding]:
    """Applies the coverage rules C1 and C2 to one loaded task configuration and one dataset's coverage.

    Args:
        cfg: A loaded ACES task configuration (with the dataset's predicates).
        coverage: The dataset's :class:`Coverage`.
        timing: The task's timing, if already computed.

    Returns:
        The findings, each a warning; none for a value the coverage gives as unknown.

    Examples:
        Death within five years of an admission, on a dataset that collected two years of data and records
        deaths in hospital only:

        >>> from aces.config import EventConfig, TaskExtractorConfig, WindowConfig
        >>> def cfg(end: str) -> TaskExtractorConfig:
        ...     return TaskExtractorConfig(
        ...         predicates={
        ...             "admission": PlainPredicateConfig("ADMISSION"),
        ...             "discharge": PlainPredicateConfig("DISCHARGE"),
        ...             "death": PlainPredicateConfig("MEDS_DEATH"),
        ...         },
        ...         trigger=EventConfig("admission"),
        ...         windows={
        ...             "input": WindowConfig(None, "trigger + 24h", True, True, index_timestamp="end"),
        ...             "target": WindowConfig("input.end", end, False, True, label="death"),
        ...         },
        ...     )
        >>> two_years = Coverage(730, "2014 and 2015", "https://example.org/a", 0, "README.md, Deaths")
        >>> for f in lint_coverage(cfg("start + 1825d"), two_years):
        ...     print(f.rule, f.severity, f.message)
        C1 warning label `death` (window `target`) is read until +1825d after the prediction time, but the
        dataset collected data for 730 days (2014 and 2015): no record can cover the window, and a record that
        ends before it is labelled negative
        C2 warning label `death` (window `target`) reads death (`death`) until +1825d after the prediction
        time (taken to lie at most 90 days before the hospital discharge), but the dataset records deaths in
        hospital only: a later death is missing and counts as negative
        >>> lint_coverage(cfg("start + 30d"), two_years)
        []
        >>> lint_coverage(cfg("start -> discharge"), two_years)
        []
        >>> lint_coverage(cfg("start + 1825d"), Coverage(None, None, "unknown", None, "unknown"))
        []
    """
    t = timing or task_timing(cfg)
    if not t.label_window:
        return []
    lw, lp = t.label_window, t.label_predicate
    findings = []

    horizon = _horizon(t.label_reads)
    days = coverage.collection_days
    if days is not None and horizon is not None and horizon > days * DAY:
        period = f" ({coverage.collection_period})" if coverage.collection_period else ""
        findings.append(
            Finding(
                "C1",
                RULES["C1"].severity,
                f"label `{lp}` (window `{lw}`) is read until {format_offset(horizon)} after the prediction "
                f"time, but the dataset collected data for {_days(days)}{period}: no record can cover the "
                "window, and a record that ends before it is labelled negative",
            )
        )

    deaths = [r for r in t.label_reads if r.kind == PLAIN and _is_death(cfg, r.predicate)]
    horizon = _horizon(deaths)
    follow_up = coverage.death_after_discharge_days
    if follow_up is not None and horizon is not None:
        since = since_hospital_discharge(cfg, t)
        if since is None:
            after_discharge = horizon - STAY_ALLOWANCE_DAYS * DAY
            when = f"taken to lie at most {STAY_ALLOWANCE_DAYS} days before the hospital discharge"
        else:
            after_discharge = horizon + since
            when = (
                "a hospital discharge" if since == 0 else f"{format_offset(since)} from a hospital discharge"
            )
        if after_discharge > follow_up * DAY:
            names = ", ".join(sorted({f"`{r.predicate}`" for r in deaths}))
            recorded = "in hospital only" if follow_up == 0 else f"up to {_days(follow_up)} after discharge"
            findings.append(
                Finding(
                    "C2",
                    RULES["C2"].severity,
                    f"label `{lp}` (window `{lw}`) reads death ({names}) until {format_offset(horizon)} "
                    f"after the prediction time ({when}), but the dataset records deaths {recorded}: a later "
                    "death is missing and counts as negative",
                )
            )
    return findings
