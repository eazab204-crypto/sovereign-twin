"""Looking at a render: what can be measured, and what only a person can say.

A render that exists is not a render that is any good. This module measures what an image can
tell you about itself - exposure, clipping, contrast, how much of the frame the subject covers,
how sharp its edge is - and keeps those measurements apart from the judgement of a viewer. The
two are reported separately because a measurement that is passed off as taste is exactly the
kind of claim this project keeps refusing to make.

It reads PNG files with the standard library, because the checks must run where the tests run.
"""
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence


@dataclass
class Image:
    width: int
    height: int
    channels: int
    pixels: List[int] = field(repr=False, default_factory=list)

    def luminance(self) -> List[float]:
        values = []
        step = self.channels
        for index in range(0, len(self.pixels), step):
            red = self.pixels[index] / 255.0
            green = self.pixels[index + 1] / 255.0 if step > 1 else red
            blue = self.pixels[index + 2] / 255.0 if step > 2 else red
            values.append(0.2126 * red + 0.7152 * green + 0.0722 * blue)
        return values


def read_png(path: str) -> Image:
    """Decode a PNG with zlib and struct: no imaging library needed for a measurement."""
    data = Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("%s is not a PNG" % (path,))
    offset = 8
    width = height = bit_depth = colour_type = 0
    idat = bytearray()
    while offset < len(data):
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        kind = data[offset + 4:offset + 8]
        chunk = data[offset + 8:offset + 8 + length]
        if kind == b"IHDR":
            width, height, bit_depth, colour_type = struct.unpack(">IIBB", chunk[:10])
        elif kind == b"IDAT":
            idat.extend(chunk)
        elif kind == b"IEND":
            break
        offset += 12 + length
    if bit_depth != 8:
        raise ValueError("only 8-bit PNGs are measured here, not %d-bit" % (bit_depth,))
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(colour_type)
    if channels is None:
        raise ValueError("unsupported PNG colour type %d" % (colour_type,))
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    pixels: List[int] = []
    previous = bytearray(stride)
    position = 0
    for _ in range(height):
        filter_type = raw[position]
        position += 1
        line = bytearray(raw[position:position + stride])
        position += stride
        _unfilter(filter_type, line, previous, channels)
        pixels.extend(line)
        previous = line
    return Image(width=width, height=height, channels=channels, pixels=pixels)


def _unfilter(kind: int, line: bytearray, previous: bytearray, bpp: int) -> None:
    if kind == 0:
        return
    for index in range(len(line)):
        left = line[index - bpp] if index >= bpp else 0
        up = previous[index]
        upper_left = previous[index - bpp] if index >= bpp else 0
        if kind == 1:
            line[index] = (line[index] + left) & 0xFF
        elif kind == 2:
            line[index] = (line[index] + up) & 0xFF
        elif kind == 3:
            line[index] = (line[index] + (left + up) // 2) & 0xFF
        elif kind == 4:
            estimate = left + up - upper_left
            pa, pb, pc = abs(estimate - left), abs(estimate - up), abs(estimate - upper_left)
            nearest = left if (pa <= pb and pa <= pc) else (up if pb <= pc else upper_left)
            line[index] = (line[index] + nearest) & 0xFF
        else:
            raise ValueError("unknown PNG filter %d" % (kind,))


def measure(path: str) -> Dict[str, object]:
    """What the image says about itself: exposure, contrast, coverage, edge sharpness."""
    image = read_png(path)
    luminance = image.luminance()
    if not luminance:
        raise ValueError("%s decoded to no pixels" % (path,))
    ordered = sorted(luminance)
    count = len(ordered)
    mean = sum(ordered) / count
    variance = sum((value - mean) ** 2 for value in ordered) / count
    background = ordered[0]
    subject = [value for value in luminance if abs(value - background) > 0.02]
    clipped_high = sum(1 for value in ordered if value >= 0.99) / count
    clipped_low = sum(1 for value in ordered if value <= 0.01) / count
    edges = 0
    width = image.width
    for row in range(image.height - 1):
        base = row * width
        for column in range(width - 1):
            here = luminance[base + column]
            if abs(here - luminance[base + column + 1]) > 0.08 or \
                    abs(here - luminance[base + width + column]) > 0.08:
                edges += 1
    return {
        "path": str(path), "width": image.width, "height": image.height,
        "pixels": count,
        "mean_luminance": round(mean, 4),
        "median_luminance": round(ordered[count // 2], 4),
        "p05_luminance": round(ordered[int(count * 0.05)], 4),
        "p95_luminance": round(ordered[int(count * 0.95)], 4),
        "standard_deviation": round(variance ** 0.5, 4),
        "clipped_high_fraction": round(clipped_high, 4),
        "clipped_low_fraction": round(clipped_low, 4),
        "subject_fraction": round(len(subject) / count, 4),
        "edge_pixels": edges,
        "edge_fraction": round(edges / count, 4),
        "distinct_luminance": len({round(value, 3) for value in luminance}),
    }


def assess(measurements: Dict[str, object],
           thresholds: Optional[Dict[str, float]] = None) -> Dict[str, object]:
    """The observable problems, each one tied to the number that shows it.

    These are not aesthetic judgements. "Clipped" means more than 2% of the frame sits at full
    white; "flat" means the standard deviation is under 0.08. A person still has to say whether
    the picture is any good, and the record says which of the two is which.
    """
    limits = {"clipped_high_fraction": 0.02, "standard_deviation": 0.08,
              "subject_fraction": 0.02, "edge_fraction": 0.005}
    limits.update(thresholds or {})
    issues: List[Dict[str, object]] = []
    if float(measurements["clipped_high_fraction"]) > limits["clipped_high_fraction"]:
        issues.append({"issue": "highlights are clipped",
                       "value": measurements["clipped_high_fraction"],
                       "limit": limits["clipped_high_fraction"]})
    if float(measurements["standard_deviation"]) < limits["standard_deviation"]:
        issues.append({"issue": "the image is flat: too little tonal range",
                       "value": measurements["standard_deviation"],
                       "limit": limits["standard_deviation"]})
    if float(measurements["subject_fraction"]) < limits["subject_fraction"]:
        issues.append({"issue": "almost nothing is in the frame",
                       "value": measurements["subject_fraction"],
                       "limit": limits["subject_fraction"]})
    if float(measurements["edge_fraction"]) < limits["edge_fraction"]:
        issues.append({"issue": "there is no defined edge: the subject may be out of focus "
                                "or absent",
                       "value": measurements["edge_fraction"],
                       "limit": limits["edge_fraction"]})
    return {"issues": issues, "clean": not issues, "limits": limits,
            "kind": "technical measurement of the image, not a judgement of it"}


def record(path: str, assessment: Optional[Dict[str, object]] = None,
           visual_note: str = "") -> Dict[str, object]:
    """The measurements, the issues they show, and - separately - what a viewer said."""
    measurements = measure(path)
    verdict = assess(measurements)
    return {"technical": measurements, "issues": verdict["issues"],
            "clean": verdict["clean"],
            "visual_assessment": {"by": "an agent, looking at the image",
                                  "note": visual_note,
                                  "not": "expert review, and not a substitute for one"},
            "separation": ("the numbers above are measurements; the note is a judgement; a "
                           "clean measurement is not a good picture and a good picture is not "
                           "a validated model")}
