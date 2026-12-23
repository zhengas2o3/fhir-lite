"""fhir-lite: zero-dependency HL7 FHIR JSON validation and inspection."""

from .core import (Issue, bundle_resources, collect_references,
                   dangling_references, deidentify, generate_bundle,
                   summarize, validate_resource)

__version__ = "0.1.0"
__all__ = ["Issue", "bundle_resources", "collect_references",
           "dangling_references", "deidentify", "generate_bundle",
           "summarize", "validate_resource", "__version__"]
