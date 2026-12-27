# Task Criteria Files

This folder contains the dataset-agnostic criteria files for a collection of pre-defined tasks. These tasks
are nested, and the overall "task name" should reflect that nesting -- e.g., the file
`mortality/in_hospital/first_24h.yaml` is the configuration for the `mortality/in_hospital/first_24h` task.

Each directory in this structure should contain a `README.md` file that describes that sub-collection of
tasks.

All task criteria files are [ACES](https://github.com/justin13601/ACES) task-configuration `yaml` files. The
current version of ACES supported by these files can be seen in the `pyproject.toml` file in the root of this
repository. Currently, all tasks should be interpreted as _binary classification_ tasks. When run through the
ACES-CLI tool in `meds` format, the output files will be in the `meds` `label` schema, with the label for the
task appearing in the `boolean_label` column. For the current version of `meds` supported, see the
`pyproject.toml` file in the root of this repository.

Task criteria files should each contain a free-text `description` key describing the task.

## Leakage lint

`meds-dev-lint-tasks` checks task files for label leakage statically, without data: it places every window
and predicate read of a task on one time axis relative to the prediction time (`index_timestamp`), once per
supported dataset (with that dataset's `predicates.yaml`), and reports:

| Rule          | Severity | Finding                                                                                                                                                                                     |
| ------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| L0            | error    | The task cannot be loaded by the installed ACES, so it was not checked.                                                                                                                     |
| L1            | error    | The label can be settled positive by data strictly before the prediction time.                                                                                                              |
| L2            | error    | The label can be settled positive by an event at the prediction timestamp.                                                                                                                  |
| L3            | warning  | The label also reads data from before the prediction time (e.g. a look-back `within` with `max: 0`).                                                                                        |
| L4.gap        | info     | An outcome blackout right after the prediction time: a bounded window from the prediction time whose `has` excludes (`max` 0) only predicates the label reads. The MEDS-DEV gap convention. |
| L4.censor     | warning  | Follow-up or censoring: a constraint or window that needs later data (`_RECORD_END`, `_ANY_EVENT`) or excludes, or needs, a later death or discharge.                                       |
| L4.trigger    | warning  | The trigger lies after the prediction time, or its predicate reads after it: samples are chosen by later data.                                                                              |
| L4.constraint | warning  | Any other `has` constraint or window bound reading after the prediction time (e.g. a measurement required in the label window).                                                             |
| L5            | error    | The trigger event itself satisfies the label inside the label window (shared codes alone are `info`).                                                                                       |
| L6            | error    | The prediction time is missing, or is placed by a later event or the end of the record.                                                                                                     |

`L4.gap` is the usual MEDS-DEV gap or blackout window (e.g. no death in `(0, +1d]` for a mortality task, no new
diagnosis in `(0, +30d]` for a progression task), so it is reported as `info` without a declaration. The other
`L4` findings are often deliberate too, but they select the cohort by its future, so a task should say why.

A task declares findings it makes on purpose in its metadata, by rule or by family (`L4` covers every `L4.*`);
the lint then reports them as `info`. An unknown rule id is an error:

```yaml
metadata:
  leakage_exceptions:
    - rule: L4.censor
      reason: Excludes discharges and deaths in the first day, as the source.
```

Tasks that use the ACES `within`/`during` predicates need the ACES extension to be checked; with es-aces 0.8.2
they are reported as `L0`. `tests/test_task_leakage.py` fails on any undeclared error-level finding.

### Coverage rules

ACES labels a record that ends before the label window does as negative. A dataset that collected two years of
data therefore cannot show a five-year outcome, and a dataset that records deaths in hospital only cannot show
a death after discharge: the task extracts, the counts look fine, and the negatives are wrong. With
`--coverage` the lint also checks every task and dataset pair against the dataset's `coverage.yaml` (see
[the datasets README](../datasets/README.md#coverage)):

| Rule | Severity | Finding                                                                                                                                                                                                                                                                          |
| ---- | -------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| C1   | warning  | The label is read until a fixed time after the prediction time that is longer than the whole period over which the dataset collected data, so no record can cover the label window.                                                                                              |
| C2   | warning  | The label reads death until a fixed time after the prediction time, and that time, counted from the hospital discharge, is longer than the dataset follows deaths after discharge. A prediction time that is not a hospital discharge is taken to lie at most 90 days before it. |

```console
$ meds-dev-lint-tasks readmission/hospital_or_death/30d --coverage
readmission/hospital_or_death/30d: C2 warning [ALOTT, MC-MED, NWICU, PICdb, BRATECA]: label `outcome` (window
`target`) reads death (`death`) until +30d after the prediction time (a hospital discharge), but the dataset
records deaths in hospital only: a later death is missing and counts as negative
```

Both rules read the task file and `coverage.yaml` only, never data. They are warnings and never change the exit
status, whatever `--fail-on` says: the usual answer to one is to remove the dataset from `supported_datasets`,
or to correct `coverage.yaml`. A label that is read until an event or the end of the record (in-hospital
mortality, say) has no fixed horizon and is exempt. A value that `coverage.yaml` gives as unknown switches its
rule off for that dataset, and a dataset without the file is named at the end of the run and not checked.
`--coverage-dir` reads the files from another folder of datasets. A task can declare `C1` or `C2` in
`leakage_exceptions` like any other rule; the declaration then holds for every dataset of the task.

Left out: the follow-up of each patient, which is shorter than the collection period and needs the data (a
window shorter than the collection period can still outlast most records); outcomes other than death that a
dataset records only in part; and any change to `supported_datasets`.
