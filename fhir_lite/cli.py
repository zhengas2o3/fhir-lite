"""Command-line interface for fhir-lite."""

from __future__ import annotations

import argparse
import json
import sys

from .core import (collect_references, dangling_references, deidentify,
                   generate_bundle, summarize, validate_resource)


def _load(path):
    if path == "-":
        return json.load(sys.stdin)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _dump(data, path=None):
    text = json.dumps(data, indent=2, ensure_ascii=False)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)


def cmd_validate(args):
    doc = _load(args.file)
    issues = validate_resource(doc)
    errors = [i for i in issues if i.severity == "error"]
    if args.json:
        _dump({"valid": not errors, "issues": [i.to_dict() for i in issues]})
    elif not issues:
        print("OK: no issues found")
    else:
        for issue in issues:
            print(f"{issue.severity.upper():7s} {issue.path}: {issue.message}")
        print(f"\n{len(errors)} error(s), {len(issues) - len(errors)} warning(s)")
    return 1 if errors else 0


def cmd_inspect(args):
    doc = _load(args.file)
    summary = summarize(doc)
    if args.json:
        _dump(summary)
        return 0
    print(f"resources: {summary['resource_count']}")
    for rtype, count in summary["by_type"].items():
        print(f"  {rtype}: {count}")
    if summary["by_status"]:
        print("statuses:")
        for key, count in summary["by_status"].items():
            print(f"  {key}: {count}")
    print(f"references: {summary['reference_count']} "
          f"({len(summary['dangling_references'])} dangling)")
    print(f"validation: {summary['errors']} error(s), {summary['warnings']} warning(s)")
    return 0


def cmd_references(args):
    doc = _load(args.file)
    if args.check:
        dangling = dangling_references(doc)
        if args.json:
            _dump({"dangling": dangling})
        elif dangling:
            for item in dangling:
                print(f"DANGLING {item['from']} {item['path']} -> {item['reference']}")
        else:
            print("OK: all internal references resolve")
        return 1 if dangling else 0
    refs = collect_references(doc)
    if args.json:
        _dump([{"path": p, "reference": r} for p, r in refs])
    else:
        for path, ref in refs:
            print(f"{path} -> {ref}")
        print(f"\n{len(refs)} reference(s)")
    return 0


def cmd_deidentify(args):
    doc = _load(args.file)
    _dump(deidentify(doc, salt=args.salt), args.output)
    if args.output:
        print(f"wrote de-identified document to {args.output}", file=sys.stderr)
    return 0


def cmd_generate(args):
    _dump(generate_bundle(seed=args.seed, patients=args.patients), args.output)
    if args.output:
        print(f"wrote synthetic bundle to {args.output}", file=sys.stderr)
    return 0


def cmd_demo(args):
    doc = generate_bundle(seed=42, patients=3)
    summary = summarize(doc)
    print("Synthetic demo bundle (seed=42, 3 patients)")
    print(f"resources: {summary['resource_count']}  by type: {summary['by_type']}")
    print(f"references: {summary['reference_count']}  "
          f"dangling: {len(summary['dangling_references'])}")
    print(f"validation: {summary['errors']} error(s), {summary['warnings']} warning(s)")
    safe = deidentify(doc)
    patient = safe["entry"][0]["resource"]
    print(f"de-identified first patient: id={patient['id']} "
          f"birthDate={patient['birthDate']} name={'name' in patient}")
    print(f"dangling after de-identification: {len(dangling_references(safe))}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="fhir-lite",
        description="Validate, inspect and de-identify HL7 FHIR JSON resources "
                    "(zero-dependency structural checks).")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="structural validation (exit 1 on errors)")
    p.add_argument("file", help="JSON file, or - for stdin")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("inspect", help="summarise resource types, statuses, references")
    p.add_argument("file")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("references", help="list references, or --check for dangling ones")
    p.add_argument("file")
    p.add_argument("--check", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_references)

    p = sub.add_parser("deidentify", help="strip/hash direct identifiers")
    p.add_argument("file")
    p.add_argument("-o", "--output")
    p.add_argument("--salt", default="fhir-lite")
    p.set_defaults(func=cmd_deidentify)

    p = sub.add_parser("generate", help="write a synthetic demo bundle")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--patients", type=int, default=3)
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("demo", help="run a self-contained demo")
    p.set_defaults(func=cmd_demo)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
