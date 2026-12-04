import asyncio
import os
import unittest
from io import BytesIO
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image
from pillow_heif import from_pillow

from app.services.image_processing import get_image_extension, process_image
from app.services.product_media import upload_product_image


def _jpeg_bytes(size: tuple[int, int], orientation: int | None = None) -> bytes:
    image = Image.new("RGB", size, color=(30, 160, 90))
    output = BytesIO()
    options = {}
    if orientation is not None:
        exif = Image.Exif()
        exif[274] = orientation
        options["exif"] = exif
    image.save(output, format="JPEG", **options)
    return output.getvalue()


class ImageProcessingTests(unittest.TestCase):
    def test_mobile_mime_types_and_octet_stream_extensions_are_recognized(self):
        self.assertEqual(
            get_image_extension("image/jpg", "photo.jpg"),
            ".jpg",
        )
        self.assertEqual(
            get_image_extension("application/octet-stream", "photo.heic"),
            ".heic",
        )
        self.assertEqual(
            get_image_extension("application/octet-stream", "photo.AVIF"),
            ".avif",
        )
        self.assertIsNone(
            get_image_extension("application/octet-stream", "photo.txt")
        )

    def test_product_image_is_converted_to_webp_and_resized_proportionally(self):
        processed = process_image(_jpeg_bytes((3200, 1600)), (1600, 1600))

        with Image.open(BytesIO(processed)) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (1600, 800))

    def test_avatar_image_applies_exif_rotation_before_resizing(self):
        processed = process_image(
            _jpeg_bytes((1000, 500), orientation=6),
            (512, 512),
        )

        with Image.open(BytesIO(processed)) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (256, 512))

    def test_heic_image_opens_after_registering_the_heif_opener(self):
        heic = BytesIO()
        from_pillow(Image.new("RGB", (32, 16), color=(30, 160, 90))).save(heic)

        processed = process_image(heic.getvalue(), (512, 512))

        with Image.open(BytesIO(processed)) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (32, 16))

    def test_product_storage_upload_receives_resized_webp_bytes(self):
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.put = AsyncMock(return_value=Mock())
        with patch.dict(
            os.environ,
            {
                "SUPABASE_URL": "https://storage.example.com",
                "SUPABASE_SERVICE_ROLE_KEY": "test-key",
                "SUPABASE_STORAGE_BUCKET": "product-images",
            },
        ), patch(
            "app.services.product_media.httpx.AsyncClient",
            return_value=client,
        ):
            public_url = asyncio.run(
                upload_product_image(_jpeg_bytes((3200, 1600)))
            )

        self.assertRegex(public_url, r"/products/[0-9a-f]{32}\.webp$")
        self.assertEqual(
            client.put.call_args.kwargs["headers"]["Content-Type"],
            "image/webp",
        )
        with Image.open(
            BytesIO(client.put.call_args.kwargs["content"])
        ) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (1600, 800))


if __name__ == "__main__":
    unittest.main()
