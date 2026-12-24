"""The parts this project has actually taken from BodyParts3D, and what each one is.

A part is only usable here if the record says which anatomy it is, which file it came from, and
under which licence. The IDs are not decoration: FMA is the anatomical concept, BP is
BodyParts3D's representation, and FJ is the OBJ file, and a reader who wants to check any claim
in this file can take the FJ id straight to the archive.
"""
from dataclasses import dataclass
from typing import Dict, List, Optional

SOURCE = {
    "name": "BodyParts3D",
    "publisher": "Database Center for Life Science (DBCLS), Japan",
    "url": "https://dbarchive.biosciencedbc.jp/en/bodyparts3d/",
    "licence": "CC BY-SA 2.1 Japan",
    "terms": "https://dbarchive.biosciencedbc.jp/en/bodyparts3d/download.html",
    "units": "millimetres",
}


@dataclass(frozen=True)
class Part:
    key: str
    name: str
    fma: str
    bp: str
    fj: str
    note: str
    measured_mm: Optional[Dict[str, float]] = None
    reference_comparison: Optional[str] = None

    def as_record(self) -> Dict[str, object]:
        return {"key": self.key, "name": self.name, "fma": self.fma, "bp": self.bp,
                "fj": self.fj, "source": SOURCE["name"], "licence": SOURCE["licence"],
                "note": self.note, "measured_mm": self.measured_mm,
                "reference_comparison": self.reference_comparison}


#: What has been imported and measured, with the numbers this project observed.
PARTS: Dict[str, Part] = {part.key: part for part in [
    Part("l3", "third lumbar vertebra", "FMA13074", "BP8227", "FJ3162",
         "the complete vertebra: body, pedicles, laminae, spinous and transverse processes, "
         "articular processes, all in the one FMA part",
         {"x": 79.044, "y": 42.037, "z": 85.839},
         "end-plate width 44.82 mm vs 44.726 mm on the disc (-0.2%); transverse span 83.59 vs "
         "79.044 mm (-5.4%); body height not comparable from a bounding box that includes the "
         "processes"),
    Part("l3_disc", "intervertebral disk of third lumbar vertebra", "FMA16035", "BP8046",
         "FJ3215", "a separate structure, not folded into the vertebra",
         {"x": 44.726, "y": 17.413, "z": 38.275}, None),
    Part("femur_right", "right femur", "FMA24474", "BP8920", "FJ3365",
         "a long bone: head, neck, shaft and condyles in one part - a different morphology "
         "from a vertebra, which is why it is the second demonstration",
         {"x": 118.240, "y": 466.102, "z": 62.662},
         "no reference comparison: no citable measurement reference for femoral length was "
         "selected in this run, so the 466 mm length is reported as measured and not as "
         "validated"),
    Part("t6", "sixth thoracic vertebra", "FMA9945", "BP8303", "FJ3171",
         "a second vertebra, from a different region of the column",
         {"x": 71.457, "y": 59.700, "z": 64.028}, None),
    Part("rib_first_1", "first rib, one of the pair (FJ3228)", "FMA7597", "BP8342", "FJ3228",
         "a curved flat bone, imported to show the workflow is not limited to vertebrae; "
         "by the handedness recorded in anatomy_l3 (plus x is the patient's left, established "
         "from the archive's own right femur) this one sits on the LEFT",
         {"x": 54.654, "y": 60.410, "z": 66.003}, None),
    Part("rib_first_2", "first rib, the other of the pair (FJ3334)", "FMA7597", "BP8342",
         "FJ3334",
         "0.001 mm from its partner in width, which is what a left-right pair should look "
         "like; on the RIGHT by the same handedness check. An earlier record here called "
         "these two right and left the other way round: they are element parts of the "
         "unsided concept FMA7597, not of the archive's separate right and left first-rib "
         "concepts, so the side was this project's inference and the inference was wrong",
         {"x": 54.653, "y": 60.410, "z": 66.009}, None),
]}


def record(keys: Optional[List[str]] = None) -> Dict[str, object]:
    """The provenance record for these parts, with the source and its licence attached."""
    chosen = [PARTS[key] for key in (keys or PARTS.keys())]
    return {"source": SOURCE, "parts": [part.as_record() for part in chosen],
            "units": "millimetres",
            "note": ("every dimension here was measured from the imported geometry; a part "
                     "with no reference comparison says so instead of borrowing one")}
