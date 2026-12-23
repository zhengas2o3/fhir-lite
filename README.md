# fhir-lite

![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![License](https://img.shields.io/badge/license-MIT-green)

A zero-dependency command-line tool for validating, inspecting and
de-identifying [HL7 FHIR](https://hl7.org/fhir/) JSON resources and
Bundles. It performs fast structural checks — required fields, enum
values, id/reference formats, date formats, duplicate `fullUrl`s and
dangling internal references — without a terminology server, profile
definitions or any third-party package.

> **Scope:** fhir-lite is a developer convenience tool, not a FHIR
> conformance validator. It does not check profiles, value-set bindings
> or terminology. Use the official HL7 validator for conformance work.

## Features

- **validate** — structural checks for common resource types (Patient,
  Observation, Encounter, Condition, MedicationRequest, Procedure,
  DiagnosticReport, Bundle, and more): required fields, status/gender/
  intent enums, `id` and `Type/id` reference formats, ISO 8601 dates,
  CodeableConcept and Quantity shapes. Errors carry JSON paths such as
  `entry[1].resource.status`; exit code is 1 when errors are found, so
  it drops straight into CI.
- **inspect** — resource counts by type and status, reference counts,
  dangling-reference and validation summary.
- **references** — list every `Reference` in a document, or `--check`
  that all internal `Type/id` references resolve inside the bundle.
- **deidentify** — best-effort removal of direct identifiers: names,
  telecom, addresses and photos are stripped, identifier values and
  resource ids are replaced by salted hashes, references are rewritten
  to stay internally consistent, and `Patient.birthDate` is truncated
  to the year.
- **generate** — deterministic synthetic bundles (seeded, no real data)
  for demos, fixtures and pipeline tests.
- Pure Python standard library; `--json` output where it matters.

## Installation

```bash
git clone https://github.com/zhengas2o3/fhir-lite.git
cd fhir-lite
pip install .          # or just run: python3 -m fhir_lite demo
```

Requires Python 3.9+. No third-party dependencies.

## Quickstart

```bash
fhir-lite demo
fhir-lite generate --seed 42 --patients 3 -o bundle.json
fhir-lite validate bundle.json
fhir-lite inspect bundle.json
fhir-lite references --check bundle.json
fhir-lite deidentify bundle.json -o bundle.deidentified.json
```

Example output (`fhir-lite demo`):

```text
Synthetic demo bundle (seed=42, 3 patients)
resources: 12  by type: {'Observation': 9, 'Patient': 3}
references: 9  dangling: 0
validation: 0 error(s), 0 warning(s)
de-identified first patient: id=b8cbba4e6cba birthDate=1954 name=False
dangling after de-identification: 0
```

Catching a problem:

```bash
$ fhir-lite validate broken.json
ERROR   entry[1].resource.status: 'done' is not a valid Observation.status (allowed: amended, cancelled, corrected, entered-in-error, final, preliminary, registered, unknown)

1 error(s), 0 warning(s)
```

As a library:

```python
from fhir_lite import validate_resource, summarize, deidentify, generate_bundle

bundle = generate_bundle(seed=42, patients=3)
issues = validate_resource(bundle)     # [] when clean
print(summarize(bundle)["by_type"])    # {'Observation': 9, 'Patient': 3}
safe = deidentify(bundle, salt="my-project")
```

## Project structure

```text
fhir-lite/
├── fhir_lite/
│   ├── __init__.py      # public API
│   ├── __main__.py      # python -m fhir_lite
│   ├── core.py          # validation, references, de-identification, generator
│   └── cli.py           # argparse CLI (validate/inspect/references/...)
├── examples/
│   └── sample_bundle.json
└── tests/
    └── test_fhir_lite.py
```

## Roadmap

- More resource types and cardinality checks (e.g. `1..1` vs `0..*`)
- NDJSON (bulk export) input for `validate` and `inspect`
- Optional profile-lite rules loaded from a JSON file
- Reference graph export (DOT/Graphviz)

## License

MIT — see [LICENSE](LICENSE).
