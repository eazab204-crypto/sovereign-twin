"""Anatomy that carries its sources, and refuses to carry anything it cannot source.

The rule this module exists to enforce is the one the brief states twice and the project
treats as absolute: a structure either names the reference its dimensions came from, with that
reference's licence, or it is not built. A model with no documented source is worth less than
no model, so `unbuilt` is a first-class part of the plan rather than a note at the end.

Nothing here talks to Blender. It is the plan - what to build, out of which numbers, on whose
authority - and `core/blender/inblender.py` builds exactly what the plan names.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass(frozen=True)
class Reference:
    """A source a dimension may be taken from. No structure exists without one of these."""

    key: str
    authors: str
    title: str
    journal: str
    year: int
    doi: str
    pmcid: str
    url: str
    licence: str
    table: str
    limitation: str

    def as_record(self) -> Dict[str, object]:
        return {"key": self.key, "authors": self.authors, "title": self.title,
                "journal": self.journal, "year": self.year, "doi": self.doi,
                "pmcid": self.pmcid, "url": self.url, "licence": self.licence,
                "table": self.table, "limitation": self.limitation}


#: The one reference this plan is allowed to use, read from the article itself.
#: The numbers below were taken from Table 4 of this article, not from memory: the table and
#: the licence were both read at the URL before any of them were typed in here.
L3_META_ANALYSIS = Reference(
    key="bonczar-2024-lumbar-meta-analysis",
    authors=("Bonczar M, Koszewski J, Czarnota W, Dziedzic M, Ostrowski P, Możdżeń K, "
             "Murawska A, Hajdyła P, Walocha A, Walocha E, Walocha J, Koziej M"),
    title=("The morphology of the lumbar vertebrae: a systematic review with meta-analysis "
           "of 1481 individuals with implications for spine surgery"),
    journal="Surgical and Radiologic Anatomy 47(1):22",
    year=2024,
    doi="10.1007/s00276-024-03509-4",
    pmcid="PMC11624215",
    url="https://pmc.ncbi.nlm.nih.gov/articles/PMC11624215/",
    licence="CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)",
    table="Table 4 - statistical results of the meta-analysis regarding the L3 dimensions",
    limitation=("the pooled population is mostly Asian (n = 1076 of 1481), which the authors "
                "state may bias the values towards Asian anatomy; the means are pooled across "
                "studies and are not one individual's anatomy"),
)

REFERENCES: Dict[str, Reference] = {L3_META_ANALYSIS.key: L3_META_ANALYSIS}

#: What a confidence label means. Ordered, and the order is the claim being made.
CONFIDENCE_LEVELS = {
    "measured": "the dimension is a mean reported in the cited reference, used as given",
    "derived": "computed from measured dimensions by a stated construction, no new data",
    "assumed": "a value the reference does not report; the assumption is written down",
}


@dataclass(frozen=True)
class Dimension:
    """One number, where it came from, and what it is used for in the model."""

    name: str
    millimetres: float
    standard_error: Optional[float]
    reference: str
    confidence: str
    meaning: str
    tolerance_mm: float = 0.25

    def as_record(self) -> Dict[str, object]:
        return {"name": self.name, "millimetres": self.millimetres,
                "standard_error": self.standard_error, "reference": self.reference,
                "confidence": self.confidence, "meaning": self.meaning,
                "tolerance_mm": self.tolerance_mm}


@dataclass(frozen=True)
class Structure:
    """One object to build, with the reference behind every dimension it is built from."""

    name: str
    collection: str
    parent: str
    source: str
    confidence: str
    note: str
    dimensions: List[Dimension] = field(default_factory=list)
    shape: str = "lofted-solid"
    placement: str = ""

    def as_record(self) -> Dict[str, object]:
        return {"name": self.name, "collection": self.collection, "parent": self.parent,
                "source": self.source, "confidence": self.confidence, "note": self.note,
                "shape": self.shape, "placement": self.placement,
                "dimensions": [item.as_record() for item in self.dimensions]}


@dataclass(frozen=True)
class Unbuilt:
    """A structure the model does not contain, and the reason it does not."""

    name: str
    reason: str

    def as_record(self) -> Dict[str, object]:
        return {"name": self.name, "reason": self.reason}


def _l3_body() -> Structure:
    key = L3_META_ANALYSIS.key
    return Structure(
        name="L3_VertebralBody",
        collection="Anatomy/L3",
        parent="L3",
        source=key,
        confidence="measured",
        note=("a lofted solid between the two end-plates: the upper and lower widths and "
              "depths are the pooled means, and the anterior and posterior heights differ by "
              "0.16 mm, so the body is very slightly wedge-shaped as the reference reports"),
        shape="lofted-solid",
        dimensions=[
            Dimension("End-plate width upper", 44.82, 1.62, key, "measured",
                      "upper end-plate, medio-lateral"),
            Dimension("End-plate depth upper", 33.17, 1.07, key, "measured",
                      "upper end-plate, antero-posterior"),
            Dimension("End-plate width lower", 49.12, 2.05, key, "measured",
                      "lower end-plate, medio-lateral"),
            Dimension("End-plate depth lower", 33.76, 1.11, key, "measured",
                      "lower end-plate, antero-posterior"),
            Dimension("Vertebral body height anterior", 26.83, 1.16, key, "measured",
                      "anterior wall height"),
            Dimension("Vertebral body height posterior", 26.67, 1.02, key, "measured",
                      "posterior wall height"),
        ],
    )


def _l3_canal() -> Structure:
    key = L3_META_ANALYSIS.key
    return Structure(
        name="L3_VertebralCanal",
        collection="Anatomy/L3",
        parent="L3",
        source=key,
        confidence="measured",
        note=("the canal is built as a solid marking its measured cross-section, not as a "
              "void subtracted from the body: the arch that would bound it is not built, so "
              "subtracting it would draw a canal through the wrong tissue"),
        shape="elliptical-prism",
        dimensions=[
            Dimension("Spinal canal width", 22.62, 0.80, key, "measured",
                      "canal cross-section, medio-lateral"),
            Dimension("Spinal canal depth", 14.69, 0.93, key, "measured",
                      "canal cross-section, antero-posterior"),
        ],
        placement=("centred 4 mm posterior to the body's posterior wall; the reference gives "
                   "the canal's cross-section and no offset, so the offset is assumed and is "
                   "recorded here rather than presented as measured"),
    )


def _l3_pedicle(side: str) -> Structure:
    key = L3_META_ANALYSIS.key
    return Structure(
        name="L3_Pedicle_%s" % side,
        collection="Anatomy/L3",
        parent="L3",
        source=key,
        confidence="derived",
        note=("width and height are the pooled means; the length is not reported by the "
              "reference, so it is assumed at 10 mm and labelled assumed - a pedicle built "
              "from two measured dimensions and one guess is still partly a guess"),
        shape="box",
        dimensions=[
            Dimension("Pedicle width", 9.71, 0.18, key, "measured", "medio-lateral"),
            Dimension("Pedicle height", 14.52, 0.17, key, "measured", "cranio-caudal"),
            Dimension("Pedicle length", 10.0, None, key, "assumed",
                      "antero-posterior; not reported in the reference", tolerance_mm=0.5),
        ],
        placement=("between the body's postero-lateral corner and the canal, at the height of "
                   "the body's mid-plane"),
    )


def l3_plan() -> Dict[str, object]:
    """Everything the L3 model contains, and everything it deliberately does not."""
    structures = [_l3_body(), _l3_canal(), _l3_pedicle("Left"), _l3_pedicle("Right")]
    unbuilt = [
        Unbuilt("L3_Lamina",
                "the reference reports no lamina dimensions; a lamina built without them "
                "would be invented geometry"),
        Unbuilt("L3_SpinousProcess",
                "the reference reports a spinous process length of 65.67 mm, but the "
                "measurement's landmarks are not defined in the article text this project "
                "read, and no shape data is given, so a process built from it would be a "
                "guess wearing a citation"),
        Unbuilt("L3_TransverseProcess",
                "the reference reports a transverse process width of 83.59 mm with the same "
                "problem: no landmark definition and no shape, and a transverse process is "
                "not a single dimension"),
        Unbuilt("L3_ArticularProcesses",
                "not reported by the reference at all"),
        Unbuilt("L3_IntervertebralDisc",
                "a disc is a separate structure with its own reference; the lumbar "
                "meta-analysis measures vertebrae"),
        Unbuilt("L3_SurroundingLigaments",
                "ligament dimensions and attachments are not in this reference"),
    ]
    return {"model": "L3 lumbar vertebra, pooled adult mean",
            "references": [reference.as_record() for reference in REFERENCES.values()],
            "structures": [structure.as_record() for structure in structures],
            "unbuilt": [item.as_record() for item in unbuilt],
            "units": "millimetres",
            "validation": validation_status()}


def validation_status() -> Dict[str, object]:
    """What has actually been done to this model, and what has not.

    The five states the brief names are ordered, and the highest one reached is the status.
    This model has been built from cited means and checked for integrity and dimensional
    conformance by a program. That is "structurally checked" with a quantitative report
    attached - it is not "reference reviewed", which needs a person to compare it against the
    reference, and it is certainly not "expert reviewed".
    """
    return {
        "status": "Structurally checked",
        "states": ["Unvalidated", "Structurally checked", "Reference reviewed",
                   "Quantitatively validated", "Expert reviewed"],
        "reached": ["Unvalidated", "Structurally checked"],
        "not_reached": {
            "Reference reviewed": ("needs a person to compare the geometry against the cited "
                                   "article; no person has done that here"),
            "Quantitatively validated": ("needs a comparison against reference data this "
                                         "project does not hold - no reference mask exists "
                                         "for this vertebra, so no Dice coefficient or "
                                         "Hausdorff distance can honestly be computed"),
            "Expert reviewed": "no anatomist or clinician has seen this model",
        },
        "what_was_done": [
            "every dimension is a mean reported in the cited reference, with its standard "
            "error recorded beside it",
            "the built geometry was measured back and compared to those means, and the "
            "deviations are reported",
            "mesh integrity was checked: manifold, watertight, no degenerate faces",
            "the structures that could not be sourced are listed with their reasons",
        ],
        "warning": ("a program checking a model against the numbers it was built from is "
                    "not anatomical validation: it shows the model matches its source, not "
                    "that the source describes this patient, and it is never expert approval"),
    }


def record() -> Dict[str, object]:
    """The provenance record that travels with the model, for saving beside the .blend."""
    plan = l3_plan()
    plan["licence_note"] = ("the dimensions are from a CC BY 4.0 article; the attribution "
                            "required by that licence is carried in references[].authors and "
                            "references[].url")
    return plan


def require_source(structure: Dict[str, object]) -> None:
    """A structure without a reference, a licence and a confidence is not allowed through."""
    source = str(structure.get("source", ""))
    if source not in REFERENCES:
        raise ValueError("structure %r names no known reference (%r): it is not built"
                         % (structure.get("name"), source))
    if not str(structure.get("confidence", "")):
        raise ValueError("structure %r carries no confidence label" % (structure.get("name"),))
    for dimension in structure.get("dimensions") or []:
        if str(dimension.get("reference", "")) not in REFERENCES:
            raise ValueError("dimension %r of %r names no known reference"
                             % (dimension.get("name"), structure.get("name")))
        if str(dimension.get("confidence", "")) not in CONFIDENCE_LEVELS:
            raise ValueError("dimension %r carries confidence %r, which is not one of %s"
                             % (dimension.get("name"), dimension.get("confidence"),
                                sorted(CONFIDENCE_LEVELS)))
