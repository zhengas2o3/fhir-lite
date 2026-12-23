"""Core validation, inspection and de-identification logic for fhir-lite.

A deliberately small, dependency-free subset of HL7 FHIR R4 structural
checks. This is a developer convenience tool, not a conformance validator:
it catches common shape errors (missing required fields, bad enum values,
malformed references, dangling bundle references) without needing a
terminology server or profile definitions.
"""

from __future__ import annotations

import copy
import hashlib
import random
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime

KNOWN_TYPES = {
    "Patient", "Observation", "Encounter", "Condition", "MedicationRequest",
    "Procedure", "DiagnosticReport", "Practitioner", "Organization",
    "Bundle", "Location", "Device", "AllergyIntolerance", "Immunization",
    "CarePlan", "Goal", "ServiceRequest", "Specimen", "RelatedPerson",
}

REQUIRED_FIELDS = {
    "Observation": ["status", "code"],
    "Encounter": ["status", "class"],
    "Condition": ["code"],
    "MedicationRequest": ["status", "intent"],
    "Procedure": ["status", "code"],
    "DiagnosticReport": ["status", "code"],
    "Organization": ["name"],
    "Bundle": ["type"],
    "AllergyIntolerance": ["code"],
    "Immunization": ["status", "vaccineCode"],
    "ServiceRequest": ["status", "intent", "code"],
}

ENUM_FIELDS = {
    ("Patient", "gender"): {"male", "female", "other", "unknown"},
    ("Observation", "status"): {
        "registered", "preliminary", "final", "amended", "corrected",
        "cancelled", "entered-in-error", "unknown",
    },
    ("Encounter", "status"): {
        "planned", "arrived", "triaged", "in-progress", "onleave",
        "finished", "cancelled", "entered-in-error", "unknown",
    },
    ("MedicationRequest", "status"): {
        "active", "on-hold", "cancelled", "completed", "entered-in-error",
        "stopped", "draft", "unknown",
    },
    ("MedicationRequest", "intent"): {
        "proposal", "plan", "order", "original-order", "reflex-order",
        "filler-order", "instance-order", "option",
    },
    ("Procedure", "status"): {
        "preparation", "in-progress", "not-done", "on-hold", "stopped",
        "completed", "entered-in-error", "unknown",
    },
    ("DiagnosticReport", "status"): {
        "registered", "partial", "preliminary", "final", "amended",
        "corrected", "appended", "cancelled", "entered-in-error", "unknown",
    },
    ("Bundle", "type"): {
        "document", "message", "transaction", "transaction-response",
        "batch", "batch-response", "history", "searchset", "collection",
    },
    ("Immunization", "status"): {"completed", "entered-in-error", "not-done"},
    ("ServiceRequest", "status"): {
        "draft", "active", "on-hold", "revoked", "completed",
        "entered-in-error", "unknown",
    },
    ("ServiceRequest", "intent"): {
        "proposal", "plan", "directive", "order", "original-order",
        "reflex-order", "filler-order", "instance-order", "option",
    },
}

DATE_FIELDS = {"birthDate", "deceasedDateTime", "recordedDate", "authoredOn",
               "effectiveDateTime", "issued", "onsetDateTime", "performedDateTime",
               "occurrenceDateTime", "created"}

ID_RE = re.compile(r"^[A-Za-z0-9\-\.]{1,64}$")
REFERENCE_RE = re.compile(r"^([A-Z][A-Za-z]+)/([A-Za-z0-9\-\.]{1,64})$")


@dataclass
class Issue:
    severity: str  # "error" | "warning"
    path: str
    message: str

    def to_dict(self):
        return asdict(self)


def _is_valid_date(value):
    # FHIR date allows year-only and year-month precision.
    if isinstance(value, str) and re.fullmatch(r"\d{4}(-\d{2})?", value):
        return True
    try:
        date.fromisoformat(value)
        return True
    except (ValueError, TypeError):
        return False


def _is_valid_datetime(value):
    if not isinstance(value, str):
        return False
    text = value.replace("Z", "+00:00")
    try:
        datetime.fromisoformat(text)
        return True
    except ValueError:
        return _is_valid_date(value)


def _check_codeable_concept(value, path, issues):
    if not isinstance(value, dict):
        issues.append(Issue("error", path, "CodeableConcept must be an object"))
        return
    coding = value.get("coding")
    if coding is not None:
        if not isinstance(coding, list) or not coding:
            issues.append(Issue("error", path + ".coding",
                                "coding must be a non-empty list"))
        else:
            for i, item in enumerate(coding):
                if not isinstance(item, dict):
                    issues.append(Issue("error", f"{path}.coding[{i}]",
                                        "coding entry must be an object"))
                    continue
                if "code" in item and not isinstance(item["code"], str):
                    issues.append(Issue("error", f"{path}.coding[{i}].code",
                                        "code must be a string"))
                if "system" in item and not isinstance(item["system"], str):
                    issues.append(Issue("error", f"{path}.coding[{i}].system",
                                        "system must be a string"))
    elif "text" not in value:
        issues.append(Issue("warning", path,
                            "CodeableConcept has neither coding nor text"))


def _check_quantity(value, path, issues):
    if not isinstance(value, dict):
        issues.append(Issue("error", path, "Quantity must be an object"))
        return
    if "value" in value and not isinstance(value["value"], (int, float)):
        issues.append(Issue("error", path + ".value", "value must be a number"))
    if isinstance(value.get("value"), bool):
        issues.append(Issue("error", path + ".value", "value must be a number, not a boolean"))


def _walk_references(node, path, out):
    if isinstance(node, dict):
        ref = node.get("reference")
        if isinstance(ref, str):
            out.append((path + ".reference", ref))
        for key, val in node.items():
            _walk_references(val, f"{path}.{key}" if path else key, out)
    elif isinstance(node, list):
        for i, val in enumerate(node):
            _walk_references(val, f"{path}[{i}]", out)


def collect_references(resource):
    """Return [(path, reference_string), ...] for every Reference in a resource."""
    out = []
    _walk_references(resource, "", out)
    return out


def validate_resource(resource, path=""):
    """Validate one resource dict; returns a list of Issue."""
    issues = []
    if not isinstance(resource, dict):
        return [Issue("error", path or "$", "resource must be a JSON object")]
    rtype = resource.get("resourceType")
    if not rtype or not isinstance(rtype, str):
        issues.append(Issue("error", path + ".resourceType" if path else "resourceType",
                            "resourceType is required and must be a string"))
        return issues
    if rtype not in KNOWN_TYPES:
        issues.append(Issue("warning", path + ".resourceType" if path else "resourceType",
                            f"unrecognised resourceType {rtype!r} (not checked further)"))
    rid = resource.get("id")
    if rid is not None and not (isinstance(rid, str) and ID_RE.match(rid)):
        issues.append(Issue("error", f"{path}.id" if path else "id",
                            "id must match [A-Za-z0-9-.]{1,64}"))
    for field in REQUIRED_FIELDS.get(rtype, []):
        if field not in resource or resource[field] in (None, "", []):
            issues.append(Issue("error", f"{path}.{field}" if path else field,
                                f"{rtype}.{field} is required"))
    if rtype == "MedicationRequest" and not (
            "medicationCodeableConcept" in resource or "medicationReference" in resource):
        issues.append(Issue("error", path or "$",
                            "MedicationRequest needs medicationCodeableConcept or medicationReference"))
    for (etype, field), allowed in ENUM_FIELDS.items():
        if etype == rtype and field in resource and resource[field] not in allowed:
            issues.append(Issue("error", f"{path}.{field}" if path else field,
                                f"{resource[field]!r} is not a valid {rtype}.{field} "
                                f"(allowed: {', '.join(sorted(allowed))})"))
    for field in DATE_FIELDS & resource.keys():
        value = resource[field]
        ok = _is_valid_date(value) if field == "birthDate" else _is_valid_datetime(value)
        if not ok:
            issues.append(Issue("error", f"{path}.{field}" if path else field,
                                f"{value!r} is not a valid ISO 8601 date/dateTime"))
    for field in ("code", "vaccineCode", "medicationCodeableConcept"):
        if field in resource:
            _check_codeable_concept(resource[field],
                                    f"{path}.{field}" if path else field, issues)
    if "valueQuantity" in resource:
        _check_quantity(resource["valueQuantity"],
                        f"{path}.valueQuantity" if path else "valueQuantity", issues)
    if rtype == "Bundle":
        entry = resource.get("entry", [])
        if not isinstance(entry, list):
            issues.append(Issue("error", f"{path}.entry" if path else "entry",
                                "Bundle.entry must be a list"))
        else:
            seen_urls = set()
            for i, item in enumerate(entry):
                epath = f"{path}.entry[{i}]" if path else f"entry[{i}]"
                if not isinstance(item, dict) or "resource" not in item:
                    issues.append(Issue("warning", epath, "bundle entry has no resource"))
                    continue
                full_url = item.get("fullUrl")
                if full_url is not None:
                    if full_url in seen_urls:
                        issues.append(Issue("error", epath + ".fullUrl",
                                            f"duplicate fullUrl {full_url!r}"))
                    seen_urls.add(full_url)
                issues.extend(validate_resource(item["resource"], epath + ".resource"))
    for ref_path, ref in collect_references(resource):
        if rtype == "Bundle" and ref_path.startswith("entry"):
            continue  # already covered by per-entry validation paths below
        if ref.startswith(("urn:uuid:", "http://", "https://", "#")):
            continue
        if not REFERENCE_RE.match(ref):
            issues.append(Issue("error", ref_path,
                                f"malformed reference {ref!r} (expected Type/id)"))
    return issues


def bundle_resources(document):
    """All resources in a document: bundle entries, or the document itself."""
    if isinstance(document, dict) and document.get("resourceType") == "Bundle":
        return [e["resource"] for e in document.get("entry", [])
                if isinstance(e, dict) and isinstance(e.get("resource"), dict)]
    return [document] if isinstance(document, dict) else []


def dangling_references(document):
    """Internal Type/id references that resolve to nothing in the document."""
    present = {f"{r.get('resourceType')}/{r.get('id')}"
               for r in bundle_resources(document) if r.get("id")}
    dangling = []
    for resource in bundle_resources(document):
        for path, ref in collect_references(resource):
            if REFERENCE_RE.match(ref) and ref not in present:
                dangling.append({"from": f"{resource.get('resourceType')}/{resource.get('id')}",
                                 "path": path, "reference": ref})
    return dangling


def summarize(document):
    resources = bundle_resources(document)
    by_type = Counter(r.get("resourceType", "?") for r in resources)
    by_status = Counter(f"{r.get('resourceType')}:{r.get('status')}"
                        for r in resources if r.get("status"))
    issues = validate_resource(document)
    return {
        "resource_count": len(resources),
        "by_type": dict(sorted(by_type.items())),
        "by_status": dict(sorted(by_status.items())),
        "reference_count": sum(len(collect_references(r)) for r in resources),
        "dangling_references": dangling_references(document),
        "errors": sum(1 for i in issues if i.severity == "error"),
        "warnings": sum(1 for i in issues if i.severity == "warning"),
    }


def _hash(value, salt="fhir-lite"):
    return hashlib.sha256(f"{salt}:{value}".encode()).hexdigest()[:12]


# Fields stripped outright during de-identification, per resource type.
_STRIP_FIELDS = {
    "Patient": ["name", "telecom", "address", "photo", "contact",
                "communication", "maritalStatus"],
    "Practitioner": ["name", "telecom", "address", "photo"],
    "RelatedPerson": ["name", "telecom", "address", "photo"],
    "Organization": ["telecom", "address", "contact"],
}


def deidentify(document, salt="fhir-lite"):
    """Return a de-identified deep copy.

    Direct identifiers (names, telecom, addresses, photos) are removed,
    identifier values and resource ids are replaced by salted hashes, and
    references are rewritten to match so the bundle stays internally
    consistent. Patient birthDate is truncated to the year. This is a
    best-effort helper, not a certified anonymisation procedure.
    """
    doc = copy.deepcopy(document)
    resources = bundle_resources(doc)
    id_map = {}
    for r in resources:
        if r.get("id"):
            new_id = _hash(f"{r.get('resourceType')}/{r['id']}", salt)
            id_map[f"{r.get('resourceType')}/{r['id']}"] = \
                f"{r.get('resourceType')}/{new_id}"
            r["id"] = new_id
    for r in resources:
        for field in _STRIP_FIELDS.get(r.get("resourceType"), []):
            r.pop(field, None)
        r.pop("text", None)  # narrative may contain identifiers
        for ident in r.get("identifier", []) if isinstance(r.get("identifier"), list) else []:
            if isinstance(ident, dict) and "value" in ident:
                ident["value"] = _hash(str(ident["value"]), salt)
        if r.get("resourceType") == "Patient" and isinstance(r.get("birthDate"), str):
            r["birthDate"] = r["birthDate"][:4]
        if isinstance(r.get("fullUrl"), str):
            pass
    if isinstance(doc, dict) and doc.get("resourceType") == "Bundle":
        for entry in doc.get("entry", []):
            if isinstance(entry, dict) and entry.get("fullUrl") in id_map:
                entry["fullUrl"] = id_map[entry["fullUrl"]]

    def rewrite(node):
        if isinstance(node, dict):
            if isinstance(node.get("reference"), str) and node["reference"] in id_map:
                node["reference"] = id_map[node["reference"]]
            for val in node.values():
                rewrite(val)
        elif isinstance(node, list):
            for val in node:
                rewrite(val)

    rewrite(doc)
    return doc


def generate_bundle(seed=42, patients=3):
    """Deterministic synthetic bundle (no real data) for demos and tests."""
    rng = random.Random(seed)
    entries = []
    vitals = [("8867-4", "Heart rate", "/min", 55, 105),
              ("8480-6", "Systolic blood pressure", "mm[Hg]", 95, 150),
              ("8310-5", "Body temperature", "Cel", 36, 39)]
    for p in range(1, patients + 1):
        pid = f"patient-{p}"
        entries.append({"fullUrl": f"Patient/{pid}", "resource": {
            "resourceType": "Patient", "id": pid,
            "identifier": [{"system": "urn:synthetic:mrn", "value": f"SYN-{1000 + p}"}],
            "name": [{"family": f"Synthetic{p}", "given": ["Demo"]}],
            "gender": rng.choice(["male", "female", "other"]),
            "birthDate": f"{rng.randint(1940, 2015)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
        }})
        for j, (code, display, unit, lo, hi) in enumerate(vitals, 1):
            oid = f"obs-{p}-{j}"
            entries.append({"fullUrl": f"Observation/{oid}", "resource": {
                "resourceType": "Observation", "id": oid, "status": "final",
                "code": {"coding": [{"system": "http://loinc.org",
                                     "code": code, "display": display}]},
                "subject": {"reference": f"Patient/{pid}"},
                "effectiveDateTime": "2026-01-15T09:30:00+08:00",
                "valueQuantity": {"value": round(rng.uniform(lo, hi), 1),
                                  "unit": unit, "system": "http://unitsofmeasure.org"},
            }})
    return {"resourceType": "Bundle", "type": "collection", "entry": entries}
