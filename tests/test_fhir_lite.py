import copy
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fhir_lite import (collect_references, dangling_references, deidentify,
                       generate_bundle, summarize, validate_resource)
from fhir_lite.cli import main


def patient(**over):
    base = {"resourceType": "Patient", "id": "p1", "gender": "female",
            "birthDate": "1990-05-01",
            "name": [{"family": "Example", "given": ["Ada"]}],
            "identifier": [{"system": "urn:mrn", "value": "MRN-123"}]}
    base.update(over)
    return base


def observation(**over):
    base = {"resourceType": "Observation", "id": "o1", "status": "final",
            "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4"}]},
            "subject": {"reference": "Patient/p1"},
            "valueQuantity": {"value": 72, "unit": "/min"}}
    base.update(over)
    return base


def errors(issues):
    return [i for i in issues if i.severity == "error"]


class TestValidate(unittest.TestCase):
    def test_valid_patient(self):
        self.assertEqual(errors(validate_resource(patient())), [])

    def test_valid_observation(self):
        self.assertEqual(errors(validate_resource(observation())), [])

    def test_missing_resource_type(self):
        self.assertTrue(errors(validate_resource({"id": "x"})))

    def test_non_object(self):
        self.assertTrue(errors(validate_resource([1, 2])))

    def test_unknown_type_is_warning_not_error(self):
        issues = validate_resource({"resourceType": "Banana", "id": "b1"})
        self.assertEqual(errors(issues), [])
        self.assertEqual(len(issues), 1)

    def test_bad_id(self):
        self.assertTrue(errors(validate_resource(patient(id="has space"))))

    def test_bad_gender(self):
        self.assertTrue(errors(validate_resource(patient(gender="F"))))

    def test_bad_birth_date(self):
        self.assertTrue(errors(validate_resource(patient(birthDate="01/05/1990"))))

    def test_year_only_birth_date_ok(self):
        self.assertEqual(errors(validate_resource(patient(birthDate="1990"))), [])

    def test_observation_requires_status_and_code(self):
        issues = validate_resource({"resourceType": "Observation", "id": "o"})
        self.assertEqual(len(errors(issues)), 2)

    def test_bad_observation_status(self):
        self.assertTrue(errors(validate_resource(observation(status="done"))))

    def test_codeable_concept_not_object(self):
        self.assertTrue(errors(validate_resource(observation(code="8867-4"))))

    def test_empty_coding(self):
        self.assertTrue(errors(validate_resource(observation(code={"coding": []}))))

    def test_coding_without_code_or_text_warns(self):
        issues = validate_resource(observation(code={}))
        self.assertTrue(any(i.severity == "warning" for i in issues))

    def test_quantity_value_must_be_number(self):
        obs = observation(valueQuantity={"value": "72", "unit": "/min"})
        self.assertTrue(errors(validate_resource(obs)))

    def test_quantity_bool_rejected(self):
        obs = observation(valueQuantity={"value": True})
        self.assertTrue(errors(validate_resource(obs)))

    def test_malformed_reference(self):
        obs = observation(subject={"reference": "Patient p1"})
        self.assertTrue(errors(validate_resource(obs)))

    def test_urn_reference_ok(self):
        obs = observation(subject={"reference": "urn:uuid:1234-abcd"})
        self.assertEqual(errors(validate_resource(obs)), [])

    def test_medication_request_needs_medication(self):
        med = {"resourceType": "MedicationRequest", "id": "m1",
               "status": "active", "intent": "order"}
        self.assertTrue(errors(validate_resource(med)))
        med["medicationCodeableConcept"] = {"text": "Aspirin"}
        self.assertEqual(errors(validate_resource(med)), [])

    def test_bundle_type_enum(self):
        bundle = {"resourceType": "Bundle", "type": "everything", "entry": []}
        self.assertTrue(errors(validate_resource(bundle)))

    def test_bundle_validates_entries(self):
        bundle = {"resourceType": "Bundle", "type": "collection", "entry": [
            {"fullUrl": "Patient/p1", "resource": patient()},
            {"fullUrl": "Observation/o1", "resource": observation(status="nope")},
        ]}
        issues = errors(validate_resource(bundle))
        self.assertEqual(len(issues), 1)
        self.assertIn("entry[1]", issues[0].path)

    def test_duplicate_full_url(self):
        bundle = {"resourceType": "Bundle", "type": "collection", "entry": [
            {"fullUrl": "Patient/p1", "resource": patient()},
            {"fullUrl": "Patient/p1", "resource": patient()},
        ]}
        self.assertTrue(errors(validate_resource(bundle)))


class TestBundleTools(unittest.TestCase):
    def setUp(self):
        self.bundle = generate_bundle(seed=42, patients=3)

    def test_generate_is_deterministic(self):
        self.assertEqual(generate_bundle(7, 2), generate_bundle(7, 2))
        self.assertNotEqual(generate_bundle(7, 2), generate_bundle(8, 2))

    def test_generated_bundle_is_valid(self):
        self.assertEqual(errors(validate_resource(self.bundle)), [])

    def test_generated_counts(self):
        summary = summarize(self.bundle)
        self.assertEqual(summary["resource_count"], 12)
        self.assertEqual(summary["by_type"], {"Observation": 9, "Patient": 3})
        self.assertEqual(summary["dangling_references"], [])

    def test_collect_references(self):
        refs = collect_references(observation())
        self.assertEqual(refs, [("subject.reference", "Patient/p1")])

    def test_dangling_reference_detected(self):
        bundle = copy.deepcopy(self.bundle)
        bundle["entry"][1]["resource"]["subject"]["reference"] = "Patient/ghost"
        dangling = dangling_references(bundle)
        self.assertEqual(len(dangling), 1)
        self.assertEqual(dangling[0]["reference"], "Patient/ghost")

    def test_summarize_single_resource(self):
        summary = summarize(patient())
        self.assertEqual(summary["resource_count"], 1)
        self.assertEqual(summary["errors"], 0)


class TestDeidentify(unittest.TestCase):
    def setUp(self):
        self.bundle = generate_bundle(seed=42, patients=2)
        self.safe = deidentify(self.bundle)

    def test_names_removed(self):
        for entry in self.safe["entry"]:
            self.assertNotIn("name", entry["resource"])

    def test_birth_date_truncated_to_year(self):
        for entry in self.safe["entry"]:
            r = entry["resource"]
            if r["resourceType"] == "Patient":
                self.assertRegex(r["birthDate"], r"^\d{4}$")

    def test_identifier_values_hashed(self):
        original = self.bundle["entry"][0]["resource"]["identifier"][0]["value"]
        hashed = self.safe["entry"][0]["resource"]["identifier"][0]["value"]
        self.assertNotEqual(original, hashed)
        self.assertEqual(len(hashed), 12)

    def test_references_stay_consistent(self):
        self.assertEqual(dangling_references(self.safe), [])
        self.assertEqual(errors(validate_resource(self.safe)), [])

    def test_original_untouched(self):
        self.assertIn("name", self.bundle["entry"][0]["resource"])

    def test_salt_changes_hashes(self):
        other = deidentify(self.bundle, salt="another-salt")
        self.assertNotEqual(self.safe["entry"][0]["resource"]["id"],
                            other["entry"][0]["resource"]["id"])


class TestCli(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def write_tmp(self, data):
        fh = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(data, fh)
        fh.close()
        self.addCleanup(os.unlink, fh.name)
        return fh.name

    def test_demo(self):
        code, out, _ = self.run_cli(["demo"])
        self.assertEqual(code, 0)
        self.assertIn("resources: 12", out)

    def test_validate_ok_and_bad(self):
        good = self.write_tmp(generate_bundle())
        code, out, _ = self.run_cli(["validate", good])
        self.assertEqual(code, 0)
        self.assertIn("OK", out)
        bad = self.write_tmp(observation(status="nope"))
        code, out, _ = self.run_cli(["validate", bad])
        self.assertEqual(code, 1)
        self.assertIn("ERROR", out)

    def test_validate_json(self):
        path = self.write_tmp(patient(gender="F"))
        code, out, _ = self.run_cli(["validate", "--json", path])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)["valid"])

    def test_inspect_json(self):
        path = self.write_tmp(generate_bundle(patients=1))
        code, out, _ = self.run_cli(["inspect", "--json", path])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["resource_count"], 4)

    def test_references_check(self):
        bundle = generate_bundle(patients=1)
        bundle["entry"][1]["resource"]["subject"]["reference"] = "Patient/ghost"
        path = self.write_tmp(bundle)
        code, out, _ = self.run_cli(["references", "--check", path])
        self.assertEqual(code, 1)
        self.assertIn("DANGLING", out)

    def test_generate_and_deidentify_roundtrip(self):
        src = self.write_tmp({})
        code, _, _ = self.run_cli(["generate", "--patients", "1", "-o", src])
        self.assertEqual(code, 0)
        dst = src + ".safe.json"
        self.addCleanup(lambda: os.path.exists(dst) and os.unlink(dst))
        code, _, _ = self.run_cli(["deidentify", src, "-o", dst])
        self.assertEqual(code, 0)
        with open(dst, encoding="utf-8") as fh:
            safe = json.load(fh)
        self.assertEqual(dangling_references(safe), [])

    def test_missing_file_exit_2(self):
        code, _, err = self.run_cli(["validate", "/nonexistent/nope.json"])
        self.assertEqual(code, 2)
        self.assertIn("error", err)


if __name__ == "__main__":
    unittest.main()
