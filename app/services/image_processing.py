from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener


register_heif_opener()

SUPPORTED_IMAGE_MIME_TYPES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/heic": ".heic",
    "image/heif": ".heif",
    "image/avif": ".avif",
}
SUPPORTED_IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".heic",
    ".heif",
    ".avif",
}


class ImageProcessingError(ValueError):
    pass


def get_image_extension(
    content_type: str | None,
    filename: str | None,
) -> str | None:
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    if media_type == "application/octet-stream":
        extension = Path(filename or "").suffix.lower()
        return extension if extension in SUPPORTED_IMAGE_EXTENSIONS else None
    return SUPPORTED_IMAGE_MIME_TYPES.get(media_type)


def process_image(
    content: bytes,
    max_dimensions: tuple[int, int],
) -> bytes:
    try:
        with Image.open(BytesIO(content)) as original:
            image = ImageOps.exif_transpose(original)
            image.thumbnail(max_dimensions, Image.Resampling.LANCZOS)
            has_alpha = "A" in image.getbands() or "transparency" in image.info
            image = image.convert("RGBA" if has_alpha else "RGB")
            output = BytesIO()
            image.save(
                output,
                format="WEBP",
                quality=84,
                method=6,
            )
            return output.getvalue()
    except (
        Image.DecompressionBombError,
        OSError,
        UnidentifiedImageError,
        ValueError,
    ) as error:
        raise ImageProcessingError(
            "Não foi possível processar a imagem enviada."
        ) from error
