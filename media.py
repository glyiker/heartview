"""File type detection, decoding, thumbnails and capture dates."""

import io
import json
import os
import shutil
import subprocess
from datetime import datetime

import av
import pillow_heif
import pillow_jxl  # noqa: F401  (registers the JPEG XL opener)
import rawpy
from PIL import Image, ImageCms, ImageOps
from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 500_000_000  # allow large panoramas and scans

IMAGE_EXTS = {
    "jpg", "jpeg", "jpe", "jfif", "png", "apng", "gif", "bmp", "dib", "webp",
    "tif", "tiff", "heic", "heif", "hif", "avif", "jxl", "jp2", "j2k", "jpx",
    "ico", "icns", "tga", "ppm", "pgm", "pbm", "pnm", "psd", "qoi", "pcx",
    "dds", "svg", "mpo",
}
RAW_EXTS = {
    "arw", "srf", "sr2", "cr2", "cr3", "crw", "nef", "nrw", "dng", "raf", "orf",
    "rw2", "pef", "srw", "x3f", "3fr", "iiq", "rwl", "erf", "kdc", "dcr", "mrw",
}
VIDEO_EXTS = {
    "mp4", "m4v", "mov", "mkv", "webm", "avi", "wmv", "flv", "mpg", "mpeg",
    "mts", "m2ts", "3gp", "3g2", "ogv", "vob", "mxf", "insv",
}
ANIMATABLE = {"gif", "webp"}
# Pillow picks a decoder from a file's contents, not its name, and some of its
# decoders run external programs (EPS runs Ghostscript). Allow only these.
PIL_FORMATS = (
    "JPEG", "PNG", "GIF", "BMP", "DIB", "WEBP", "TIFF", "HEIF", "AVIF",
    "JXL", "JPEG2000", "ICO", "ICNS", "TGA", "PPM", "PSD", "QOI", "PCX", "DDS",
)
Image.init()  # load every built-in decoder, then keep the allowed ones
PIL_FORMATS = tuple(f for f in PIL_FORMATS if f in Image.OPEN)
SUPPORTED = IMAGE_EXTS | RAW_EXTS | VIDEO_EXTS

_SRGB = ImageCms.createProfile("sRGB")


def ext(path):
    return os.path.splitext(path)[1][1:].lower()


def is_video(path):
    kind = ext(path)
    return kind in VIDEO_EXTS or (kind == "ts" and _is_transport_stream(path))


def _is_transport_stream(path):
    """Tell MPEG-TS video apart from TypeScript, which shares the extension."""
    try:
        with open(path, "rb") as f:
            head = f.read(189)
    except OSError:
        return False
    return len(head) == 189 and head[0] == head[188] == 0x47


def is_supported(path):
    return ext(path) in SUPPORTED


def is_animated(path):
    if ext(path) not in ANIMATABLE:
        return False
    try:
        with Image.open(path, formats=PIL_FORMATS) as im:
            return getattr(im, "is_animated", False)
    except Exception:
        return False


def _to_qimage(im):
    icc = im.info.get("icc_profile")
    if icc and im.mode in ("RGB", "RGBA", "CMYK"):
        try:  # e.g. Display P3 from iPhones
            im = ImageCms.profileToProfile(
                im,
                ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                _SRGB,
                outputMode="RGBA" if im.mode == "RGBA" else "RGB",
            )
        except ImageCms.PyCMSError:
            pass
    if im.mode.startswith("I;16") or im.mode in ("I", "F"):
        im = im.convert("F")
        high = im.getextrema()[1]
        scale = 255.0 / high if high > 255 else 1.0
        im = im.point(lambda v: v * scale).convert("L")
    if im.mode != "RGBA":
        alpha = "A" in im.mode or "transparency" in im.info
        im = im.convert("RGBA" if alpha else "RGB")
    fmt, channels = (
        (QImage.Format.Format_RGBA8888, 4)
        if im.mode == "RGBA"
        else (QImage.Format.Format_RGB888, 3)
    )
    data = im.tobytes()
    return QImage(data, im.width, im.height, im.width * channels, fmt).copy()


def _shrink(im, max_side):
    if max_side:
        im.thumbnail((max_side, max_side))
    return im


def _pil_image(path_or_file, max_side):
    with Image.open(path_or_file, formats=PIL_FORMATS) as im:
        if max_side:
            im.draft("RGB", (max_side, max_side))  # fast JPEG downscale
        im.load()
        return _shrink(ImageOps.exif_transpose(im), max_side)


def _raw_image(path, max_side):
    """Prefer the camera's embedded JPEG preview; develop only if it's tiny."""
    with rawpy.imread(path) as raw:
        try:
            thumb = raw.extract_thumb()
        except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
            thumb = None
        if thumb is not None and thumb.format == rawpy.ThumbFormat.JPEG:
            with Image.open(io.BytesIO(thumb.data), formats=("JPEG",)) as im:
                if max(im.size) >= min(max_side or 1600, 1600):
                    if max_side:
                        im.draft("RGB", (max_side, max_side))
                    im.load()
                    if im.getexif().get(0x0112, 1) != 1:
                        out = ImageOps.exif_transpose(im)
                    else:
                        turn = {
                            3: Image.Transpose.ROTATE_180,
                            5: Image.Transpose.ROTATE_90,
                            6: Image.Transpose.ROTATE_270,
                        }.get(raw.sizes.flip)
                        out = im.transpose(turn) if turn is not None else im.copy()
                    out.info["icc_profile"] = im.info.get("icc_profile")
                    return _shrink(out, max_side)
        rgb = raw.postprocess(use_camera_wb=True, half_size=bool(max_side))
        return _shrink(Image.fromarray(rgb), max_side)


def _video_frame(path, max_side):
    with av.open(path) as container:
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        if container.duration:
            target = min(1.0, container.duration / av.time_base / 10)
            if target > 0:
                container.seek(int(target * av.time_base))
        frame = next(container.decode(stream))
        im = frame.to_image()
        rotation = getattr(frame, "rotation", 0)
        if rotation:
            im = im.rotate(rotation, expand=True)
        return _shrink(im, max_side)


def _svg_image(path, max_side):
    renderer = QSvgRenderer(path)
    if not renderer.isValid():
        raise ValueError("invalid SVG")
    side = max_side or 2400
    size = renderer.defaultSize()
    if size.isEmpty():
        size = QSize(side, side)
    size = size.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio)
    image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    return image


def load_image(path, max_side=None):
    """Decode any supported file to a QImage. Videos give a single frame.

    Safe to call from worker threads. Raises on unreadable files.
    """
    kind = ext(path)
    if kind == "svg":
        return _svg_image(path, max_side)
    if is_video(path):
        return _to_qimage(_video_frame(path, max_side))
    if kind in RAW_EXTS:
        return _to_qimage(_raw_image(path, max_side))
    return _to_qimage(_pil_image(path, max_side))


def capture_dates(paths):
    """Map path -> capture timestamp, for files that record one (via exiftool)."""
    if not paths or not shutil.which("exiftool"):
        return {}
    tags = ["SubSecDateTimeOriginal", "DateTimeOriginal", "CreationDate", "CreateDate"]
    args = ["-j", "-fast", "-api", "QuickTimeUTC=1", "-d", "%s"]
    args += [f"-{t}" for t in tags]
    args += [os.path.abspath(p) for p in paths if "\n" not in p]
    result = subprocess.run(
        ["exiftool", "-@", "-"],
        input=os.fsencode("\n".join(args)),
        capture_output=True,
    )
    try:
        records = json.loads(result.stdout.decode("utf-8", "surrogateescape"))
    except ValueError:
        return {}
    dates = {}
    for record in records:
        for tag in tags:
            try:
                stamp = float(record[tag])
                datetime.fromtimestamp(stamp)
            except (KeyError, ValueError, TypeError, OverflowError, OSError):
                continue
            if stamp > 0:
                dates[record["SourceFile"]] = stamp
                break
    return dates
