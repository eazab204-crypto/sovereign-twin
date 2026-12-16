"""The artistic sense of the twin: taste, applied consistently.

Three jobs, all deterministic and testable:

* **Prompt craft** - turn "a liver" into a real art direction: lighting, camera,
  composition, textures, palette, quality, plus the negative prompt that keeps a
  diffusion model honest.
* **Design system** - three coherent palettes and a small set of layout rules
  (at most four short bullets per slide, clear heading contrast) that the
  document factory applies without being asked.
* **3D aesthetics** - three-point lighting, bevels and smooth shading, and
  believable PBR materials on every Blender scene the studio builds.

It is a pure function library: no network, no brain, no state. The tools call it
and get the same good taste every time.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------
# Palettes. Every colour is a hex string so it can go straight into a PDF, a
# .pptx run, a .docx heading or a Blender material after conversion.
# --------------------------------------------------------------------------
PALETTES: Dict[str, Dict[str, Any]] = {
    "modern_dark": {
        "label": "Modern Dark",
        "background": "#0E1116",
        "surface": "#161B22",
        "surface_alt": "#1F2630",
        "text": "#E6EDF3",
        "muted": "#8B949E",
        "heading": "#FFFFFF",
        "accent": "#3B82F6",
        "accent_alt": "#F59E0B",
        "border": "#30363D",
        "description": "near-black canvas, cool blue accent, one warm highlight",
    },
    "clean_medical": {
        "label": "Clean Medical",
        "background": "#FFFFFF",
        "surface": "#F2F7FA",
        "surface_alt": "#E4EFF4",
        "text": "#1B2733",
        "muted": "#5A6B7B",
        "heading": "#0B3B4A",
        "accent": "#0E7C86",
        "accent_alt": "#B45309",
        "border": "#CBDDE5",
        "description": "clinical white, teal accent, high legibility for study material",
    },
    "vibrant_tech": {
        "label": "Vibrant Tech",
        "background": "#0B0F1A",
        "surface": "#141A2A",
        "surface_alt": "#1E2740",
        "text": "#EDF1FF",
        "muted": "#8E9AC0",
        "heading": "#FFFFFF",
        "accent": "#7C3AED",
        "accent_alt": "#06B6D4",
        "border": "#2A3350",
        "description": "deep navy with violet and cyan, for engineering decks",
    },
}

PALETTE_ALIASES = {
    "modern dark": "modern_dark",
    "modern-dark": "modern_dark",
    "dark": "modern_dark",
    "clean medical": "clean_medical",
    "clean-medical": "clean_medical",
    "medical": "clean_medical",
    "vibrant tech": "vibrant_tech",
    "vibrant-tech": "vibrant_tech",
    "tech": "vibrant_tech",
}

#: Layout rules the document factory enforces on every deck and document.
LAYOUT_RULES: Dict[str, Any] = {
    "max_bullets_per_slide": 4,
    "max_words_per_bullet": 14,
    "title_font_size": 30,
    "body_font_size": 16,
    "min_contrast_ratio": 4.5,
    "one_idea_per_slide": True,
    "table_max_columns": 6,
}

#: Art direction presets for the prompt enhancer.
STYLE_PRESETS: Dict[str, Dict[str, str]] = {
    "cinematic": {
        "lighting": "cinematic three-point lighting, warm key at 45 degrees, soft fill, cool rim light, faint volumetric haze",
        "composition": "35mm lens, shallow depth of field, low three-quarter angle, rule-of-thirds framing, negative space for a headline",
        "textures": "tactile surface detail, physically based materials, subtle film grain",
        "palette": "deep teal shadows against warm amber highlights",
        "quality": "photorealistic, 8k detail, crisp focus, professional colour grade",
    },
    "medical": {
        "lighting": "clean diffuse studio light, soft top light, no harsh shadows",
        "composition": "orthographic-feeling 50mm view, centred subject, clinical framing",
        "textures": "matte anatomical surfaces, subtle subsurface scattering",
        "palette": "clinical white, teal and muted crimson",
        "quality": "medically plausible, high detail, textbook illustration clarity",
    },
    "editorial": {
        "lighting": "single soft window light, long gentle falloff",
        "composition": "eye-level 85mm portrait framing, generous margins",
        "textures": "paper grain, soft fabric, matte finish",
        "palette": "warm neutrals with one saturated accent",
        "quality": "magazine editorial photography, natural colour",
    },
    "product": {
        "lighting": "large softbox key, gradient background light, crisp specular highlights",
        "composition": "hero angle on a seamless sweep, product centred and level",
        "textures": "brushed metal, glass, soft-touch plastic, clean reflections",
        "palette": "neutral grey studio with a single brand accent",
        "quality": "commercial product photography, ultra sharp, clean edges",
    },
    "concept_art": {
        "lighting": "dramatic god rays, atmospheric depth, glowing accents",
        "composition": "wide 24mm establishing shot, strong foreground silhouette",
        "textures": "painterly brushwork over photoreal geometry, layered atmosphere",
        "palette": "cool desaturated base with vivid focal highlights",
        "quality": "AAA concept art, high dynamic range, cinematic scale",
    },
}

NEGATIVE_PROMPTS: Dict[str, str] = {
    "cinematic": "text, watermark, logo, low contrast, blown highlights, deformed geometry, cluttered background",
    "medical": "text, watermark, gore, anatomically impossible shapes, low detail, oversaturation",
    "editorial": "text, watermark, harsh flash, plastic skin, oversaturation",
    "product": "text, watermark, dirty background, uneven lighting, distorted edges",
    "concept_art": "text, watermark, flat lighting, muddy colours, low detail",
}

DEFAULT_STYLE = "cinematic"
DEFAULT_PALETTE = "clean_medical"


def normalize_key(value: str) -> str:
    """'Modern Dark' / 'modern-dark' -> 'modern_dark'."""
    return re.sub(r"[\s\-]+", "_", str(value or "").strip().lower())


def hex_to_rgb(hex_colour: str) -> Tuple[int, int, int]:
    """'#3B82F6' -> (59, 130, 246)."""
    text = str(hex_colour or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    if len(text) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", text):
        raise ValueError(f"not a hex colour: {hex_colour!r}")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def hex_to_linear_rgba(hex_colour: str, alpha: float = 1.0) -> List[float]:
    """Convert sRGB hex to Blender's linear RGBA floats."""
    channels = []
    for value in hex_to_rgb(hex_colour):
        srgb = value / 255.0
        linear = srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4
        channels.append(round(linear, 6))
    return [*channels, round(float(alpha), 3)]


class CreativeDirector:
    """Taste as code: prompts, palettes, layout rules and 3D aesthetics."""

    def __init__(
        self,
        default_palette: str = DEFAULT_PALETTE,
        default_style: str = DEFAULT_STYLE,
    ) -> None:
        self.default_palette = self.resolve_palette_name(default_palette)
        self.default_style = (
            default_style if default_style in STYLE_PRESETS else DEFAULT_STYLE
        )

    # ------------------------------------------------------------ palettes
    def resolve_palette_name(self, name: Optional[str]) -> str:
        key = normalize_key(name or "")
        if key in PALETTES:
            return key
        return PALETTE_ALIASES.get(str(name or "").strip().lower(), DEFAULT_PALETTE)

    def palette(self, name: Optional[str] = None) -> Dict[str, Any]:
        """Return one palette (a copy, so callers cannot mutate the system)."""
        return dict(PALETTES[self.resolve_palette_name(name or self.default_palette)])

    def palette_names(self) -> List[str]:
        return sorted(PALETTES)

    def layout_rules(self) -> Dict[str, Any]:
        return dict(LAYOUT_RULES)

    # ------------------------------------------------------ prompt enhancer
    def resolve_style(self, style: Optional[str]) -> str:
        key = normalize_key(style or self.default_style)
        return key if key in STYLE_PRESETS else self.default_style

    def enhance_visual_prompt(self, raw_prompt: str, style: str = "cinematic") -> str:
        """Turn a plain description into a directed, art-ready prompt."""
        base = str(raw_prompt or "").strip().rstrip(",.")
        if not base:
            raise ValueError("enhance_visual_prompt: the prompt is empty")
        preset = STYLE_PRESETS[self.resolve_style(style)]
        pieces = [
            base,
            preset["lighting"],
            preset["composition"],
            preset["textures"],
            f"colour palette: {preset['palette']}",
            preset["quality"],
        ]
        # Do not repeat something the caller already said.
        seen = base.lower()
        kept: List[str] = [base]
        for piece in pieces[1:]:
            marker = piece.split(",")[0].strip().lower()
            if marker and marker in seen:
                continue
            kept.append(piece)
            seen += " " + piece.lower()
        return ", ".join(kept)

    def negative_prompt_for(self, style: str = "cinematic") -> str:
        return NEGATIVE_PROMPTS.get(self.resolve_style(style), NEGATIVE_PROMPTS[DEFAULT_STYLE])

    # ------------------------------------------------------- layout rules
    def apply_layout_rules(self, deck: Dict[str, Any]) -> Dict[str, Any]:
        """Cap bullets, tighten wording, and stamp the layout rules onto a deck."""
        styled = copy.deepcopy(deck) if isinstance(deck, dict) else {}
        max_bullets = int(LAYOUT_RULES["max_bullets_per_slide"])
        max_words = int(LAYOUT_RULES["max_words_per_bullet"])
        trimmed: List[Dict[str, Any]] = []

        slides = styled.get("slides") or []
        if not isinstance(slides, list):
            slides = []
        for index, slide in enumerate(slides):
            if not isinstance(slide, dict):
                continue
            bullets = [str(item).strip() for item in (slide.get("bullets") or []) if str(item).strip()]
            shortened = []
            for bullet in bullets:
                words = bullet.split()
                if len(words) > max_words:
                    shortened.append(" ".join(words[:max_words]).rstrip(",;:") + " ...")
                else:
                    shortened.append(bullet)
            if len(shortened) > max_bullets:
                trimmed.append(
                    {
                        "slide": index + 1,
                        "title": slide.get("title", ""),
                        "dropped": len(shortened) - max_bullets,
                    }
                )
                shortened = shortened[:max_bullets]
            slide["bullets"] = shortened
        styled["slides"] = slides
        styled.setdefault("layout", dict(LAYOUT_RULES))
        styled["layout_trimmed"] = trimmed
        return styled

    def style_document(self, content: Dict[str, Any], palette: Optional[str] = None) -> Dict[str, Any]:
        """Attach a palette and the layout rules to a document description."""
        styled = copy.deepcopy(content) if isinstance(content, dict) else {}
        name = self.resolve_palette_name(palette or styled.get("palette") or self.default_palette)
        styled["palette"] = name
        styled["theme"] = self.palette(name)
        styled.setdefault("layout", dict(LAYOUT_RULES))
        if styled.get("slides"):
            styled = self.apply_layout_rules(styled)
            styled["palette"] = name
            styled["theme"] = self.palette(name)
        return styled

    # -------------------------------------------------------- 3D aesthetics
    @staticmethod
    def _material_for(spec: Dict[str, Any], accent_hex: str) -> Dict[str, Any]:
        material = dict(spec.get("material") or {})
        material.setdefault("name", f"{spec.get('name', 'Object')}_PBR")
        if "color" not in material:
            material["color"] = hex_to_linear_rgba(accent_hex)
        material.setdefault("metallic", 0.0)
        material.setdefault("roughness", 0.42)
        return material

    def aesthetic_scene(
        self,
        scene: Dict[str, Any],
        palette: Optional[str] = None,
        style: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Add three-point lighting, bevels, smooth shading and PBR materials."""
        styled = copy.deepcopy(scene) if isinstance(scene, dict) else {}
        name = self.resolve_palette_name(palette or styled.get("palette") or self.default_palette)
        theme = self.palette(name)
        accent = theme["accent"]

        objects = styled.get("objects") or []
        if not isinstance(objects, list):
            objects = []
        for spec in objects:
            if not isinstance(spec, dict):
                continue
            spec.setdefault("smooth", True)
            spec["material"] = self._material_for(spec, accent)
            if spec.get("bevel") is not False:
                bevel = spec.get("bevel") if isinstance(spec.get("bevel"), dict) else {}
                spec["bevel"] = {
                    "width": float(bevel.get("width", 0.02)),
                    "segments": int(bevel.get("segments", 3)),
                    "limit_method": str(bevel.get("limit_method", "ANGLE")),
                }
        styled["objects"] = objects

        lights = [dict(item) for item in (styled.get("lights") or []) if isinstance(item, dict)]
        roles = {str(item.get("role", "")).lower() for item in lights}
        key_energy = 4.0
        three_point = [
            {
                "role": "key",
                "type": "AREA",
                "name": "Key_Light",
                "energy": key_energy,
                "size": 2.5,
                "location": [4.5, -4.5, 5.0],
            },
            {
                "role": "fill",
                "type": "AREA",
                "name": "Fill_Light",
                "energy": key_energy * 0.35,
                "size": 4.0,
                "location": [-5.0, -3.0, 2.5],
            },
            {
                "role": "rim",
                "type": "AREA",
                "name": "Rim_Light",
                "energy": key_energy * 0.6,
                "size": 1.5,
                "location": [-1.5, 5.5, 4.0],
            },
        ]
        for light in three_point:
            if light["role"] in roles:
                continue
            lights.append(light)
        styled["lights"] = lights

        camera = styled.get("camera")
        if not isinstance(camera, dict) or not camera:
            styled["camera"] = {
                "location": [5.2, -5.2, 3.4],
                "rotation": [1.15, 0.0, 0.78],
                "lens": 55.0,
            }
        else:
            camera.setdefault("lens", 55.0)

        world = styled.get("world")
        if not isinstance(world, dict) or not world.get("color"):
            styled["world"] = {"color": hex_to_linear_rgba(theme["background"])}

        render = styled.get("render")
        if not isinstance(render, dict) or not render:
            styled["render"] = {
                "engine": "BLENDER_EEVEE_NEXT",
                "resolution": [1600, 900],
                "samples": 64,
            }
        else:
            render.setdefault("engine", "BLENDER_EEVEE_NEXT")
            render.setdefault("resolution", [1600, 900])
            render.setdefault("samples", 64)

        export = styled.get("export")
        if not isinstance(export, dict) or not export:
            styled["export"] = {
                "format": "glb",
                "path": f"{str(styled.get('name') or 'scene')}.glb",
            }

        styled["palette"] = name
        styled["aesthetics"] = {
            "style": self.resolve_style(style or styled.get("style")),
            "palette": theme["label"],
            "lighting": "three-point (key, fill, rim)",
            "shading": "smooth shading with beveled edges",
            "materials": "Principled BSDF PBR",
        }
        return styled

    def print_safe_text(self, palette: Optional[str] = None) -> str:
        """A text colour that stays readable on white paper (PDF, Word)."""
        theme = self.palette(palette)
        red, green, blue = hex_to_rgb(theme["background"])
        luminance = (0.299 * red + 0.587 * green + 0.114 * blue) / 255.0
        return theme["text"] if luminance > 0.6 else "#1B2733"

    # ------------------------------------------------------------- briefing
    def tutor_style_guide(self, palette: Optional[str] = None) -> str:
        """A short creative brief the tutor can follow when writing a lesson."""
        theme = self.palette(palette or self.default_palette)
        return (
            "Creative direction for this lesson: write vividly and concretely, one image per "
            "idea; build each analogy around something the reader can picture; keep at most "
            f"{LAYOUT_RULES['max_bullets_per_slide']} points per list and {LAYOUT_RULES['max_words_per_bullet']} "
            "words per point; use a comparison table rather than prose when two things are "
            f"being contrasted. Visual tone: {theme['label']} ({theme['description']})."
        )

    def brief(self) -> Dict[str, Any]:
        """Everything the director knows, for `/tools` and for reports."""
        return {
            "palettes": {name: PALETTES[name]["label"] for name in PALETTES},
            "default_palette": self.default_palette,
            "styles": sorted(STYLE_PRESETS),
            "default_style": self.default_style,
            "layout_rules": self.layout_rules(),
        }
