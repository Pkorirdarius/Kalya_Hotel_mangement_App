#!/usr/bin/env python3
"""Convert the photos in ``Hotel GallerY westside`` into the site's WebP assets.

The source folder was removed once the assets were generated; restore it to run
this one-time conversion again. It is kept as a record of the source mapping.

Run from anywhere with:

    .venv\\Scripts\\python.exe scripts\\prepare_hotel_images.py

The script keeps the existing placeholder file names (so every page keeps
showing a real photo) and adds named assets for the landing-page slideshow and
the room galleries. Existing responsive variants are rewritten at their
current dimensions, so no layout or srcSet changes are needed.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "Hotel GallerY westside"
DESTINATION = ROOT / "frontend" / "public" / "images"
MAX_BYTES = 245 * 1024  # stays below the 256 KiB build budget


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


def photo(relative_path: str) -> Image.Image:
    path = SOURCE / relative_path
    if not path.is_file():
        raise FileNotFoundError(f"Missing hotel photo: {path}")
    with Image.open(path) as raw:
        return ImageOps.exif_transpose(raw).convert("RGB")


def variants(prefix: str, sizes: tuple[tuple[str, int, int], ...]) -> tuple[tuple[str, int, int], ...]:
    """Build ``-900`` / ``-mobile`` / ``-thumb`` names for a hero slide."""
    return tuple((f"{prefix}{suffix}.webp", width, height) for suffix, width, height in sizes)


HERO_SIZES = (("", 1200, 800), ("-900", 900, 600), ("-mobile", 600, 400), ("-thumb", 480, 320))
ROOM_SIZES = (("", 900, 600), ("-800", 800, 533), ("-thumb", 480, 320))
GALLERY_SIZES = (("", 1400, 933), ("-800", 800, 533), ("-thumb", 480, 320))

# Set the boardroom path once its photo is added to "Hotel GallerY westside".
# Until then that slide uses the existing conference-hall placeholder below.
HALL_PHOTO_SOURCES = {
    "kopoch": "conference rooms/DSC02952.jpg",
    "attelo": "halls/DSC03075.jpg",
    "boardroom": None,
}
HALL_PHOTO_FALLBACK = "conference-hero.webp"


def main() -> None:
    DESTINATION.mkdir(parents=True, exist_ok=True)

    # Keep the four original twin-room placeholders before any file is replaced.
    # No twin-room photos were supplied, so that room keeps its original look.
    for name, target in (
        ("room-twin-3", "room-deluxe-2.webp"),
        ("room-twin-4", "room-standard.webp"),
    ):
        for suffix, width, height in (("", 1400, 933), ("-800", 800, 533), ("-thumb", 480, 320)):
            output = DESTINATION / f"{name}{suffix}.webp"
            if not output.exists():
                with Image.open(DESTINATION / target) as original:
                    save_variant(original.convert("RGB"), output.name, width, height)
        # The existing gallery placeholders also need their 800w srcSet variant.
    for name, width, height in (("room-gallery-3", 1000, 667), ("room-gallery-4", 1000, 750)):
        with Image.open(DESTINATION / f"{name}.webp") as original:
            save_variant(original.convert("RGB"), f"{name}-800.webp", 800, 533)

    jobs: list[tuple[str, tuple[tuple[str, int, int], ...]]] = []

    # Rooms. Standard rooms have no balcony, so the four photos that show one
    # are filed as Deluxe images even though they arrived in the "standard room"
    # folder. Every photo is still used; only the room-type tag changes.
    standard_sources = (
        ("DSC02874.jpg", "room-standard"),
        ("DSC02876.jpg", "room-superior-2"),
        ("DSC02877.jpg", "room-superior-3"),
        ("DSC02880.jpg", "room-superior-4"),
        ("DSC02883.jpg", "room-superior-5"),
        ("DSC03127.jpg", "room-superior-6"),
    )
    for filename, name in standard_sources:
        jobs.append((f"rooms/standard room/{filename}", variants(name, ROOM_SIZES)))

    deluxe_specs = {
        "room-deluxe": (("room-deluxe.webp", 900, 720), ("room-deluxe-800.webp", 800, 640),
                        ("room-deluxe-thumb.webp", 480, 384)),
        "room-deluxe-3": (("room-deluxe-3.webp", 1400, 990), ("room-deluxe-3-800.webp", 800, 566),
                          ("room-deluxe-3-thumb.webp", 480, 339)),
    }
    deluxe_sources = (
        ("rooms/deluxe/DSC02890.jpg", "room-deluxe"),
        ("rooms/deluxe/DSC02894.jpg", "room-deluxe-2"),
        ("rooms/deluxe/DSC02898.jpg", "room-deluxe-3"),
        ("rooms/deluxe/DSC02900.jpg", "room-deluxe-4"),
        ("rooms/deluxe/DSC03116.jpg", "room-deluxe-5"),
        ("rooms/deluxe/DSC03150.jpg", "room-deluxe-6"),
        ("rooms/deluxe/DSC03159.jpg", "room-deluxe-7"),
        ("rooms/standard room/DSC03078.jpg", "room-deluxe-8"),
        ("rooms/standard room/DSC03081.jpg", "room-deluxe-9"),
        ("rooms/standard room/DSC03123.jpg", "room-deluxe-10"),
        ("rooms/standard room/DSC03125.jpg", "room-deluxe-11"),
    )
    for relative_source, name in deluxe_sources:
        jobs.append((relative_source, deluxe_specs.get(name) or variants(name, GALLERY_SIZES)))

    ensuite_sources = sorted((SOURCE / "rooms" / "en-suite").glob("*.jpg"))

    for index, path in enumerate(ensuite_sources, start=1):
        if index == 1:
            specs = (("room-mara.webp", 900, 675), ("room-mara-800.webp", 800, 600), ("room-mara-thumb.webp", 480, 360))
        elif index == 3:
            specs = (("room-mara-3.webp", 1400, 952), ("room-mara-3-800.webp", 800, 544), ("room-mara-3-thumb.webp", 480, 326))
        else:
            specs = variants("room-mara-2", GALLERY_SIZES)
        jobs.append((str(path.relative_to(SOURCE)), specs))

    # Replaces the stock imagery with the real restaurant, conference and rooms.
    jobs.extend(
        [
            ("resturant/DSC03061.jpg", (("facility-restaurant.webp", 900, 600), ("facility-restaurant-thumb.webp", 480, 320),
                                        ("offer-dining.webp", 900, 600), ("offer-dining-thumb.webp", 480, 320),
                                        ("dining-restaurant.webp", 1400, 933), ("article-brunch.webp", 1200, 800))),
            ("conference rooms/DSC02952.jpg", (("facility-conference.webp", 900, 643), ("facility-conference-thumb.webp", 480, 343),
                                               ("conference-hero.webp", 1400, 933))),
            ("conference rooms/DSC02937.jpg", (("offer-meetings.webp", 900, 601), ("offer-meetings-thumb.webp", 480, 321),
                                               ("article-ngo.webp", 1200, 800))),
            ("rooms/standard room/DSC03127.jpg", (("offer-longstay.webp", 1000, 1000), ("offer-longstay-thumb.webp", 480, 480))),
        ]
    )

    # Landing-page slideshow: overview, halls, parking and the front desk.
    jobs.extend(
        [
            ("Building Overview/DJI_0809.jpg", variants("hero-home", HERO_SIZES)),
            ("Building Overview/DSC03045.jpg", variants("hero-exterior", HERO_SIZES)),
            ("halls/DSC02904.jpg", variants("hero-hall", HERO_SIZES)),
            ("parking/DSC03057.jpg", variants("hero-parking", HERO_SIZES)),
            ("front_desk/DSC02922.jpg", variants("hero-frontdesk", HERO_SIZES)),
            ("rooms/deluxe/DSC03116.jpg", (("hero-rooms.webp", 1000, 664), ("hero-rooms-900.webp", 900, 600),
                                           ("hero-rooms-mobile.webp", 600, 400), ("hero-rooms-thumb.webp", 480, 319))),
            # One photo per conference hall for the rotating hall carousel.
            ("conference rooms/DSC02952.jpg", variants("hall-kopoch", HERO_SIZES)),
            ("halls/DSC03075.jpg", variants("hall-attelo", HERO_SIZES)),
        ]
    )

    for relative_source, specs in jobs:
        image = photo(relative_source)
        for name, width, height in specs:
            save_variant(image, name, width, height)

    for hall_id, relative_source in HALL_PHOTO_SOURCES.items():
        if relative_source:
            continue
        with Image.open(DESTINATION / HALL_PHOTO_FALLBACK) as fallback:
            for name, width, height in variants(f"hall-{hall_id}", HERO_SIZES):
                save_variant(fallback.convert("RGB"), name, width, height)


if __name__ == "__main__":
    main()
