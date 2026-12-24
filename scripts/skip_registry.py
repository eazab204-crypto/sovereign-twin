"""Every conditional skip this project allows, and the reason it gives.

A skip is honest only if it is expected. This registry names each one by its test class and the
words its reason must contain, so a new skip cannot appear quietly: `report_skips.py --enforce`
fails on any skip that is not in here, and a unit test proves it does.

Adding a skip means adding a line here, in the same commit, with the reason a reader needs to
judge whether the skip is fair.
"""
from typing import Dict, List, Sequence, Tuple

#: class name -> the words its skip reason must contain
REGISTRY: Dict[str, str] = {
    "TestRealBlender": "no Blender on this machine",
    "TestTheEditor": "no Blender Editor session here",
    "TestARealScan": "no real dataset here",
    "TestARealSeries": "no DICOM series here",
    "TestASeriesThroughThePipeline": "no DICOM series here",
    "TestThePartitionOfARealVertebra": "no BodyParts3D here",
    "TestThePartitionInBlender": "no BodyParts3D and Blender together here",
    "TestTheMissingDependency": "SimpleITK is installed here",
    "TestTheMetricsAreTheMetrics": "numpy and scipy are needed",
    "TestRealChromium": "no real browser here",
    "TestRealChromium4C1": "no real browser here",
    "TestRealChromium4C3Smoke": "no real browser here",
    "TestTheHandshakeStillNamesTheSite": "no real browser here",
    "TestTheLaunchPinInARealBrowser": "no real browser here",
    "TestResearchReadsARealPage": "Playwright is not installed here",
    "TestTheDocumentsAgreeWithTheCode": "this checkout cannot count",
    "TestReadmeCounts": "cannot count",
    # Subtests report themselves as _SubTest; the reason still has to say why.
    "_SubTest": "this checkout cannot",
    "TestARealRequestEndToEnd": "no real browser here",
    "TestTheGradingTableOnARealPage": "no real browser here",
    "TestTheCommandPolicy": "no PowerShell on this runner",
    "TestTheDurableEventMetadata": "the Windows zone API exists on Windows",
    "TestWhatThisEnvironmentCannotProve": "cannot be proved on this runner",
    "TestTheContainerLayer": "docker is installed here",
    "TestRefusals": "pydicom and numpy",
}


def check(skipped: Sequence[Tuple[object, str]]) -> List[str]:
    """The skips nobody registered, as readable lines. An empty list means all are expected."""
    unregistered = []
    for test, reason in skipped:
        name = type(test).__name__
        expected = REGISTRY.get(name)
        if expected is None:
            unregistered.append("%s :: unregistered skip (%s)" % (name, reason[:80]))
        elif expected not in str(reason):
            unregistered.append("%s :: reason does not say %r (%s)"
                                % (name, expected, str(reason)[:80]))
    return unregistered
