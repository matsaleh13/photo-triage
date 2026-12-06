#!/usr/bin/env python3
"""
photo_color.py: Extract dominant palette colors from images and map to named colors.

Reads previews from _preview/ (falls back to originals). Outputs a JSON dict
mapping filename -> list of up to 3 palette-* tag names.

Usage:
    python photo_color.py <import_folder> [--files file1 file2 ...]
    python photo_color.py <import_folder>  # processes all JPGs in import_folder

Output (stdout and saved to <project_folder>/color-results-temp.json if --output specified):
    {"P5120048.JPG": ["palette-sky", "palette-forest", "palette-warm-gray"], ...}
"""

import sys
import json
import argparse
import math
from pathlib import Path
from PIL import Image


# ---------------------------------------------------------------------------
# Named color vocabulary — approximate RGB anchor points
# ---------------------------------------------------------------------------
NAMED_COLORS = {
    # Neutrals
    "palette-white":       (250, 250, 248),
    "palette-cream":       (245, 237, 208),
    "palette-silver":      (192, 192, 200),
    "palette-warm-gray":   (160, 152, 136),
    "palette-cool-gray":   (144, 146, 154),
    "palette-charcoal":    (86,  80,  80),
    "palette-black":       (26,  24,  24),
    # Wood / earth
    "palette-tan":         (200, 176, 128),
    "palette-natural-wood":(184, 138, 80),
    "palette-earth":       (160, 112, 64),
    "palette-terracotta":  (194, 90,  56),   # warm clay red-orange; popular mat/frame color
    "palette-walnut":      (122, 80,  48),
    "palette-mahogany":    (90,  40,  32),
    # Metallics
    "palette-brass":       (181, 166, 66),   # warm yellow-gold metallic
    "palette-bronze":      (136, 84,  40),   # warm dark metallic
    "palette-copper":      (184, 115, 51),   # vivid warm orange-metallic
    "palette-rose-gold":   (188, 143, 143),  # soft pink-gold metallic
    # Warm
    "palette-warm-yellow": (224, 184, 32),
    "palette-yellow":      (221, 208, 32),
    "palette-gold":        (212, 168, 32),
    "palette-amber":       (208, 128, 32),
    "palette-orange":      (224, 96,  32),
    "palette-coral":       (232, 80,  64),
    "palette-warm-red":    (192, 32,  48),
    "palette-crimson":     (160, 16,  32),
    "palette-burgundy":    (112, 16,  32),
    # Pink / purple
    "palette-blush":       (230, 185, 185),  # soft dusty pink; common mat color
    "palette-pink":        (224, 128, 144),
    "palette-rose":        (192, 96,  112),
    "palette-dusty-rose":  (176, 112, 112),  # muted rose; popular mat color
    "palette-lavender":    (144, 128, 176),
    "palette-purple":      (96,  48,  160),
    "palette-amethyst":    (128, 64,  192),  # vivid jewel-tone purple
    # Greens
    "palette-yellow-green":(176, 192, 48),
    "palette-sage":        (144, 160, 112),
    "palette-olive":       (110, 120, 48),
    "palette-forest":      (48,  96,  64),
    "palette-emerald":     (0,   128, 80),   # vivid jewel-tone green; bold frame color
    "palette-deep-green":  (32,  80,  64),
    # Blues / teals
    "palette-teal":        (32,  128, 112),
    "palette-aqua":        (48,  176, 192),
    "palette-sky":         (80,  144, 208),
    "palette-blue":        (32,  80,  176),
    "palette-sapphire":    (16,  64,  160),  # vivid jewel-tone blue; bold frame color
    "palette-navy":        (20,  36,  82),   # classic deep navy; common frame color
    "palette-steel":       (64,  80,  128),
    "palette-deep-blue":   (16,  32,  96),
}

# Pre-compute LAB values for all named colors
_NAMED_COLORS_LAB = {}


def _lin(c):
    """Linearize sRGB channel."""
    c = c / 255.0
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def rgb_to_lab(r, g, b):
    """Convert sRGB (0-255) to CIE LAB (D65)."""
    rl, gl, bl = _lin(r), _lin(g), _lin(b)
    # sRGB -> XYZ (D65)
    x = rl * 0.4124 + gl * 0.3576 + bl * 0.1805
    y = rl * 0.2126 + gl * 0.7152 + bl * 0.0722
    z = rl * 0.0193 + gl * 0.1192 + bl * 0.9505
    # Normalize by D65 white point
    x /= 0.95047
    y /= 1.00000
    z /= 1.08883

    def f(t):
        if t > 0.008856:
            return t ** (1.0 / 3.0)
        return 7.787 * t + 16.0 / 116.0

    L = 116.0 * f(y) - 16.0
    a = 500.0 * (f(x) - f(y))
    b_ = 200.0 * (f(y) - f(z))
    return L, a, b_


def lab_distance(lab1, lab2):
    """Euclidean distance in LAB space (approx ΔE)."""
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(lab1, lab2)))


def nearest_named_color(r, g, b):
    """Return the name of the perceptually nearest named color."""
    target = rgb_to_lab(r, g, b)
    best_name = None
    best_dist = float("inf")
    for name, lab in _NAMED_COLORS_LAB.items():
        d = lab_distance(target, lab)
        if d < best_dist:
            best_dist = d
            best_name = name
    return best_name


def rgb_saturation(r, g, b):
    """HSV saturation in [0, 1]."""
    max_c = max(r, g, b)
    min_c = min(r, g, b)
    if max_c == 0:
        return 0.0
    return (max_c - min_c) / max_c


def extract_palette(image_path, n=3):
    """
    Extract up to n dominant palette color names from an image.

    Returns a list of 1–n unique palette-* tag strings.
    """
    img = Image.open(image_path).convert("RGB")
    img = img.resize((200, 200), Image.Resampling.LANCZOS)

    # Quantize to 8 representative colors
    quantized = img.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    palette_raw = quantized.getpalette()  # flat list: R,G,B,R,G,B,...

    # Count pixels per palette index
    from collections import Counter
    counts = Counter(quantized.getdata())

    # Build weighted list: (visual_weight, R, G, B)
    clusters = []
    for idx, count in counts.items():
        r = palette_raw[idx * 3]
        g = palette_raw[idx * 3 + 1]
        b = palette_raw[idx * 3 + 2]
        sat = rgb_saturation(r, g, b)
        weight = count * (0.2 + 0.8 * sat)
        clusters.append((weight, r, g, b))

    # Sort by weight descending, take top n candidates
    clusters.sort(reverse=True)

    # Map to named colors, deduplicate
    seen = set()
    result = []
    for weight, r, g, b in clusters:
        if len(result) >= n:
            break
        name = nearest_named_color(r, g, b)
        if name not in seen:
            seen.add(name)
            result.append(name)

    return result


def find_preview_or_original(import_folder, filename):
    """Return path to preview if available, else original."""
    preview = import_folder / "_preview" / filename
    if preview.exists():
        return preview
    original = import_folder / filename
    if original.exists():
        return original
    return None


def main():
    parser = argparse.ArgumentParser(description="Extract palette colors from images.")
    parser.add_argument("import_folder", type=Path, help="Import folder (contains _preview/ subdir)")
    parser.add_argument("--files", nargs="+", help="Specific filenames to process (JPG basenames)")
    parser.add_argument("--output", type=Path, help="Write results JSON to this path")
    parser.add_argument("--top", type=int, default=3, help="Max palette colors per image (default: 3)")
    args = parser.parse_args()

    import_folder = args.import_folder.resolve()
    if not import_folder.exists():
        print(f"[error] Import folder not found: {import_folder}")
        sys.exit(1)

    # Determine file list
    if args.files:
        filenames = [Path(f).name for f in args.files]
    else:
        filenames = sorted(p.name for p in import_folder.glob("*.JPG"))
        filenames += sorted(p.name for p in import_folder.glob("*.jpg"))

    if not filenames:
        print("[warn] No files to process.")
        sys.exit(0)

    results = {}
    for fname in filenames:
        img_path = find_preview_or_original(import_folder, fname)
        if img_path is None:
            print(f"[warn] Not found: {fname}")
            continue
        try:
            tags = extract_palette(img_path, n=args.top)
            results[fname] = tags
            print(f"  {fname}: {', '.join(tags)}")
        except Exception as e:
            print(f"[error] {fname}: {e}")
            results[fname] = []

    # Output
    output_json = json.dumps(results, indent=2)
    print("\nCOLOR RESULTS")
    print(output_json)

    if args.output:
        args.output.write_text(output_json, encoding="utf-8")
        print(f"\n[saved] {args.output}")


# Pre-compute LAB values at module load time
for _name, (_r, _g, _b) in NAMED_COLORS.items():
    _NAMED_COLORS_LAB[_name] = rgb_to_lab(_r, _g, _b)


if __name__ == "__main__":
    main()
