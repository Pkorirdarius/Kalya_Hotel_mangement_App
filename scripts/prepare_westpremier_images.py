#!/usr/bin/env python3
"""Convert the numbered Westpremier photos into the site's WebP assets.

The 33 photos supplied on 29 Nov 2026 were labelled 01-33 in a contact sheet.
The numbers below are the positions in that sheet (alphabetical filename
order). Unselected photos were deleted after conversion; this script keeps the
mapping as a record of which photo became which site asset.

Run from anywhere with:

    .venv\\Scripts\\python.exe scripts\\prepare_westpremier_images.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "Westpremier"
DESTINATION = ROOT / "frontend" / "public" / "images"
MAX_BYTES = 245 * 1024  # stays below the 256 KiB build budget

HERO_SIZES = (("", 1200, 800), ("-900", 900, 600), ("-mobile", 600, 400), ("-thumb", 480, 320))
ROOM_SIZES = (("", 1400, 933), ("-800", 800, 533), ("-thumb", 480, 320))

# Contact-sheet number -> site asset prefix.
ENSUITE_PHOTOS = {11: "room-mara", 12: "room-mara-2", 13: "room-mara-3"}
ENSUITE_PHOTOS.update({number: f"room-mara-{number - 10}" for number in range(14, 22)})
KOPOCH_PHOTOS = {22: "hall-kopoch", 23: "hall-kopoch-2", 24: "hall-kopoch-3", 25: "hall-kopoch-4"}
BOARDROOM_PHOTOS = {8: "hall-boardroom", 9: "hall-boardroom-2"}
PARKING_PHOTOS = {33: "hero-parking", 32: "hero-parking-2", 27: "hero-parking-3"}
HOME_EXTRA_PHOTOS = {2: "hero-extra-1", 10: "hero-extra-2"}
RESTAURANT_PHOTO = 30

# Original filenames by contact-sheet number. Kept explicit because the
# unselected photos were deleted, so folder order no longer matches the sheet.
PHOTO_FILENAMES = (
    "4.02.01 PM (2).jpeg",
    "4.02.02 PM (1).jpeg",
    "4.02.02 PM (2).jpeg",
    "4.02.02 PM.jpeg",
    "4.02.03 PM (1).jpeg",
    "4.02.03 PM (2).jpeg",
    "4.02.03 PM.jpeg",
    "4.02.04 PM (2).jpeg",
    "4.02.04 PM (3).jpeg",
    "4.02.04 PM.jpeg",
    "4.02.05 PM (1).jpeg",
    "4.02.05 PM (2).jpeg",
    "4.02.05 PM (3).jpeg",
    "4.02.06 PM (1).jpeg",
    "4.02.06 PM (2).jpeg",
    "4.02.06 PM (3).jpeg",
    "4.02.06 PM.jpeg",
    "4.02.07 PM (1).jpeg",
    "4.02.07 PM (2).jpeg",
    "4.02.07 PM (3).jpeg",
    "4.02.07 PM.jpeg",
    "4.02.08 PM (1).jpeg",
    "4.02.08 PM (2).jpeg",
    "4.02.08 PM (3).jpeg",
    "4.02.08 PM.jpeg",
    "4.02.09 PM (1).jpeg",
    "4.02.09 PM (2).jpeg",
    "4.02.09 PM (3).jpeg",
    "4.02.09 PM.jpeg",
    "4.02.11 PM (3).jpeg",
    "4.02.12 PM (3).jpeg",
    "4.02.12 PM (4).jpeg",
    "4.02.13 PM.jpeg",
)


def save_variant(image: Image.Image, name: str, width: int, height: int) -> None:
    """Cover-crop and resize a photo to an exact WebP variant."""
    target_ratio = width / height
    source_width, source_height = image.size
    if source_width / source_height > target_ratio:
        crop_width = round(source_height * target_ratio)
        left = (source_width - crop_width) // 2
        cropped = image.crop((left, 0, left + crop_width, source_height))
    else:
        crop_height = round(source_width / target_ratio)
        top = (source_height - crop_height) // 2
        cropped = image.crop((0, top, source_width, top + crop_height))
    resized = cropped.resize((width, height), Image.Resampling.LANCZOS)
    output = DESTINATION / name
    for quality in (82, 78, 74, 70, 66, 62, 58, 54):
        resized.save(output, "WEBP", quality=quality, method=6)
        if output.stat().st_size <= MAX_BYTES:
            break
    print(f"{name:42s} {width:4d}x{height:<4d} {output.stat().st_size / 1024:6.1f} KiB")


def main() -> None:
    def photo(number: int) -> Image.Image:
        path = SOURCE / f"WhatsApp Image 2026-11-29 at {PHOTO_FILENAMES[number - 1]}"
        if not path.is_file():
            raise FileNotFoundError(f"Missing hotel photo: {path}")
        with Image.open(path) as raw:
            return ImageOps.exif_transpose(raw).convert("RGB")

    def build(number: int, prefix: str, sizes) -> None:
        image = photo(number)
        for suffix, width, height in sizes:
            save_variant(image, f"{prefix}{suffix}.webp", width, height)

    for number, prefix in {
        **ENSUITE_PHOTOS,
        **KOPOCH_PHOTOS,
        **BOARDROOM_PHOTOS,
        **PARKING_PHOTOS,
        **HOME_EXTRA_PHOTOS,
    }.items():
        sizes = ROOM_SIZES if prefix.startswith("room-") else HERO_SIZES
        build(number, prefix, sizes)

    restaurant = photo(RESTAURANT_PHOTO)
    for name, width, height in (
        ("dining-restaurant.webp", 1400, 933),
        ("article-brunch.webp", 1200, 800),
        ("facility-restaurant.webp", 900, 600),
        ("facility-restaurant-thumb.webp", 480, 320),
    ):
        save_variant(restaurant, name, width, height)

    # The Attelo Hall slide uses conference-hero.webp (see HallCarousel). Build
    # its responsive variants from that existing asset.
    with Image.open(DESTINATION / "conference-hero.webp") as raw:
        conference = raw.convert("RGB")
    for suffix, width, height in (
        ("-900", 900, 600),
        ("-mobile", 600, 400),
        ("-thumb", 480, 320),
    ):
        save_variant(conference, f"conference-hero{suffix}.webp", width, height)

    # The long-stay offer and the Attelo Hall reuse existing assets, so no
    # additional offer/hall images are generated here.


if __name__ == "__main__":
    main()
