# Datasets

This folder contains details for datasets currently included in the MEDS-DEV effort.

To contribute a new dataset:

1. Fork this repository
2. Add your dataset predicates file in its respective folder (see `MIMIC-IV/predicates.yaml` for an example of predicate structure)
3. Test locally to ensure your dataset works correctly. Ideally specify the used packages and versions in the dataset information.
4. Specify the dataset information (including supported and custom tasks) in the template README.md file in the dataset's folder.
5. Create a pull request with your changes

## Notes

If you have a version of a task configuration file that is more specialized to a dataset than can be achieved
with overwriting the predicates alone, then:

1. Make a GitHub issue explaining why the existing file is not used
2. Add a file here `../tasks/$DATASET_NAME/$TASK_NAME.yaml` with that configuration.

## Coverage

A dataset folder can hold a `coverage.yaml` that says what the dataset can show at all: how long it collected
data, and how long it follows deaths after a hospital discharge. `meds-dev-lint-tasks --coverage` compares
these two facts with the label window of every task that lists the dataset (rules `C1` and `C2`, see
[the tasks README](../tasks/README.md#coverage-rules)). The file has five keys, all required:

```yaml
collection_days: 5479 # days over which the dataset collected data, or null
collection_period: 2008 to 2022 # the same in words, or null
collection_source: https://physionet.org/content/mimiciv/3.1/
death_after_discharge_days: 365 # see below
death_source: 'https://physionet.org/content/mimiciv/3.1/: dates of death more than
  one year after hospital discharge are censored'
```

- `collection_days` counts whole years where the source gives years only. For a dataset with shifted dates it is
    the length of the real period: the shift moves a patient's dates together.
- `death_after_discharge_days` is the longest time after a hospital discharge at which a death is still
    recorded: `0` if only deaths in hospital are recorded, a number of days if the source states a limit, `.inf`
    for a linked death registry with no stated limit, and `null` if it is unknown.
- Each source is something a reader can open: a link to the dataset's page or paper, or a section of the
    dataset's README here. A value without a source is `null`, and its source says `unknown` (with what is known,
    if anything). Do not guess: `null` switches the rule off for the dataset, a wrong number hides or invents
    findings.
