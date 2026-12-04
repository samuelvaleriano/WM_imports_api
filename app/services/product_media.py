import asyncio
import os
from uuid import uuid4

import httpx
from fastapi import HTTPException, status

from app.services.image_processing import ImageProcessingError, process_image


PRODUCT_IMAGE_DIMENSIONS = (1600, 1600)


async def upload_product_image(
    content: bytes,
) -> str:
    supabase_url = os.getenv("SUPABASE_URL")
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    bucket = os.getenv("SUPABASE_STORAGE_BUCKET", "product-images")
    if not supabase_url or not service_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Upload não configurado: defina SUPABASE_URL e "
                "SUPABASE_SERVICE_ROLE_KEY."
            ),
        )

    try:
        processed_content = await asyncio.to_thread(
            process_image,
            content,
            PRODUCT_IMAGE_DIMENSIONS,
        )
    except ImageProcessingError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error

    object_name = f"products/{uuid4().hex}.webp"
    upload_url = (
        f"{supabase_url.rstrip('/')}/storage/v1/object/{bucket}/{object_name}"
    )
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.put(
                upload_url,
                content=processed_content,
                headers={
                    "Authorization": f"Bearer {service_key}",
                    "apikey": service_key,
                    "Content-Type": "image/webp",
                    "x-upsert": "false",
                },
            )
            response.raise_for_status()
    except httpx.HTTPError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Não foi possível enviar a imagem para o Supabase Storage.",
        ) from error

    return (
        f"{supabase_url.rstrip('/')}/storage/v1/object/public/"
        f"{bucket}/{object_name}"
    )
