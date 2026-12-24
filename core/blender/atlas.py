"""Segmenting a structure by registering other people's segmentations onto it.

The threshold attempts on the spleen reached a Dice of 0.065 to 0.12 and are recorded as negative
results. This is a different method, not a better threshold: take whole cases where an expert has
already drawn the organ, register each one's image onto the target image, carry its mask across
with the same transform, and let the atlases vote. What comes out is a mask whose shape comes
from real expert delineations rather than from a window of Hounsfield units.

It is not a learned model and this module does not pretend otherwise: it needs atlas cases at run
time, it inherits the atlas population's anatomy, and its quality is bounded by how well an affine
registration can line two abdomens up. The numbers it reports are the honest measure of that.
"""
from __future__ import annotations

import hashlib
import math
from typing import Dict, List, Optional, Sequence

import numpy as np

#: How the registration is set up. Every value here is a choice, so each is written down with
#: what it is for rather than left as a number in a call.
SETTINGS = {
    "transform": "affine, 12 degrees of freedom: the abdomen is not a rigid body, but an affine "
                 "fit is what a handful of atlases can support without folding",
    "metric": "Mattes mutual information, 32 bins: CT intensities of the same organ differ "
              "between scanners, so the metric is on the joint distribution, not the values",
    "sampling": "5% of voxels, random, fixed seed: the full 512x512x90 volume per iteration is "
                "minutes of CPU per atlas for a difference the fit does not see",
    "optimizer": "regular step gradient descent, scales from physical shift, gradient tolerance "
                 "1e-8: the library default (1e-4) stopped the fit after six iterations, which is "
                 "a fit that never moved",
    "pyramid": "off in the configuration whose numbers are recorded here; on, the run at 3% "
               "sampling and 90 iterations drifted to a -169 mm translation and warped a mask of "
               "15185 voxels against 120720 without it, so the pyramid is a parameter and not "
               "yet an improvement",
    "interpolation_for_the_mask": "nearest neighbour: a label is a label, and a linear blend of "
                                  "0 and 1 would invent a boundary that no expert drew",
    "fusion": "majority vote: a voxel is inside when more than half the atlases say it is",
}

#: What the method has actually produced on MSD Task09 spleen_2, against that case's expert
#: mask. Both runs are here, including the one that was worse, because a method's record is
#: worth more than its best number.
MEASURED = {
    "target": "MSD Task09 spleen_2 (CC-BY-SA 4.0)",
    "two_atlases": {
        "atlases": ["spleen_19", "spleen_31"],
        "configuration": {"sampling": 0.02, "iterations": 120, "pyramid": False},
        "metrics": {"dice": 0.430169, "iou": 0.274022, "hausdorff_mm": 50.0335,
                    "hausdorff_95_mm": 36.5406, "mean_surface_distance_mm": 13.1394,
                    "predicted_voxels": 47876, "reference_voxels": 96672,
                    "predicted_volume_mm3": 151264.5, "reference_volume_mm3": 305435.7},
    },
    "three_atlases": {
        "atlases": ["spleen_19", "spleen_31", "spleen_10"],
        "configuration": {"sampling": 0.02, "iterations": 100, "pyramid": False,
                          "fusion": "majority, so two of three"},
        "metrics": {"dice": 0.480476, "iou": 0.316202, "hausdorff_mm": 48.0885,
                    "hausdorff_95_mm": 34.3481, "mean_surface_distance_mm": 12.1106,
                    "predicted_voxels": 90817, "reference_voxels": 96672,
                    "predicted_volume_mm3": 286936.8, "reference_volume_mm3": 305435.7},
        "registration_metric_values": {"spleen_19": -0.4748, "spleen_31": -0.3677,
                                       "spleen_10": -0.5135},
    },
    "verdict": ("0.480476 against the threshold's 0.065493 is seven times better and still a "
                "poor segmentation. The volumes now agree to 6% while Dice stays at 0.48 and "
                "HD95 at 34 mm, which says the masks overlap only partly: the atlases are "
                "landing the organ in roughly the right amount of space but not in the same "
                "space. That is a registration finding, not a fusion one, and the honest next "
                "step is a deformable registration or a better affine fit, not more atlases."),
    "pyramid_attempt": {"sampling": 0.03, "iterations": 90, "pyramid": True,
                        "atlas_19_voxels_in_target_grid": 15185,
                        "compared_with": 120720,
                        "verdict": "worse, and recorded rather than dropped"},
}


def _sitk():
    try:
        import SimpleITK as sitk  # noqa: PLC0415 - optional dependency, named once
    except ImportError as exc:  # pragma: no cover - the CI job installs it
        raise RuntimeError(
            "atlas segmentation needs SimpleITK, which is not installed here: "
            "pip install SimpleITK (it is in requirements-optional.txt). Without it this method "
            "cannot run, and running a threshold instead would not be the same method.") from exc
    return sitk


def register(fixed_path: str, moving_path: str, moving_mask_path: str, *,
             sampling: float = 0.02, iterations: int = 120, pyramid: bool = False,
             seed: int = 20261224) -> Dict[str, object]:
    """Register one atlas onto the target and carry its mask across.

    Returns the warped mask as a numpy array in the target's own grid, with the transform's
    parameters and the metric value at the end, so a reader can see how good the fit was rather
    than only that it finished.
    """
    sitk = _sitk()
    fixed = sitk.ReadImage(fixed_path, sitk.sitkFloat32)
    moving = sitk.ReadImage(moving_path, sitk.sitkFloat32)
    initial = sitk.CenteredTransformInitializer(
        fixed, moving, sitk.AffineTransform(3),
        sitk.CenteredTransformInitializerFilter.GEOMETRY)
    registration = sitk.ImageRegistrationMethod()
    registration.SetMetricAsMattesMutualInformation(numberOfHistogramBins=32)
    registration.SetMetricSamplingStrategy(registration.RANDOM)
    registration.SetMetricSamplingPercentage(float(sampling), seed)
    registration.SetInterpolator(sitk.sitkLinear)
    # A multi-resolution pyramid: the affine fit at a quarter of the resolution first, so the
    # optimiser is not asked to find the organ and the millimetre in the same step. The first
    # attempt without it converged to Dice 0.430, which is a fit that has not found the organ.
    if pyramid:
        registration.SetShrinkFactorsPerLevel([4, 2, 1])
        registration.SetSmoothingSigmasPerLevel([2.0, 1.0, 0.0])
        registration.SmoothingSigmasAreSpecifiedInPhysicalUnitsOn()
    registration.SetOptimizerAsRegularStepGradientDescent(
        learningRate=2.0, minStep=1e-5, numberOfIterations=int(iterations),
        # The default gradient tolerance stops the fit after a handful of steps on this data:
        # the first attempt ended at iteration 6 with a gradient of 8.2e-05, which is a fit that
        # never moved. The tolerance is loosened by four orders of magnitude so the optimiser
        # runs until the step size says it is done.
        gradientMagnitudeTolerance=1e-8)
    registration.SetOptimizerScalesFromPhysicalShift()
    registration.SetInitialTransform(initial, inPlace=False)
    transform = registration.Execute(fixed, moving)

    mask = sitk.ReadImage(moving_mask_path, sitk.sitkUInt8)
    warped = sitk.Resample(mask, fixed, transform, sitk.sitkNearestNeighbor, 0, sitk.sitkUInt8)
    array = sitk.GetArrayFromImage(warped) > 0
    return {
        "atlas": moving_path, "mask": array,
        "metric_value": round(float(registration.GetMetricValue()), 6),
        "iterations": int(registration.GetOptimizerIteration()),
        "stop_condition": str(registration.GetOptimizerStopConditionDescription()),
        "transform_parameters": [round(float(value), 6) for value in transform.GetParameters()],
        "atlas_voxels_in_target_grid": int(array.sum()),
    }


def fuse(masks: Sequence[np.ndarray], threshold: Optional[float] = None) -> np.ndarray:
    """Majority vote across the warped masks, in the target's grid."""
    if not masks:
        raise ValueError("fusing needs at least one mask")
    stack = np.stack([np.asarray(mask, dtype=np.uint8) for mask in masks])
    needed = threshold if threshold is not None else math.floor(len(masks) / 2.0) + 1
    return stack.sum(axis=0) >= needed


def segment(target_image: str, atlases: Sequence[Dict[str, str]], *,
            sampling: float = 0.05, iterations: int = 200,
            seed: int = 20261224) -> Dict[str, object]:
    """The whole method: register every atlas, fuse the masks, and say what was used."""
    if not atlases:
        raise ValueError("atlas segmentation needs at least one atlas case")
    fits = []
    for atlas in atlases:
        fits.append(register(target_image, atlas["image"], atlas["mask"], sampling=sampling,
                             iterations=iterations, seed=seed))
    fused = fuse([fit["mask"] for fit in fits])
    digest = hashlib.sha256(fused.tobytes()).hexdigest()[:16]
    return {
        "method": "multi-atlas registration with majority-vote label fusion",
        "target_image": target_image,
        "atlases": [{key: value for key, value in fit.items() if key != "mask"} for fit in fits],
        "atlas_count": len(atlases),
        "settings": SETTINGS,
        "voxels": int(fused.sum()),
        "mask_sha256_16": digest,
        "mask": fused,
        "limitations": [
            "affine only: a spleen that differs in shape as well as position is not corrected",
            "the atlas population is the atlas population: nothing here adapts to this patient",
            "two or three atlases is a small vote, and the result moves with which ones are used",
        ],
    }
