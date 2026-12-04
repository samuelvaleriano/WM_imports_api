import asyncio
import logging
import os
from uuid import uuid4
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import get_supabase_storage_settings
from app.core.security import get_current_user, hash_password, verify_password
from app.core.uploads import AVATAR_UPLOAD_DIR
from app.db.database import get_db
from app.db.models import Usuario
from app.schemas.usuario import AlterarSenhaRequest, UsuarioPerfilUpdate, UsuarioResponse
from app.services.image_processing import (
    ImageProcessingError,
    get_image_extension,
    process_image,
)

router = APIRouter(prefix="/usuarios", tags=["Usuários"])
logger = logging.getLogger(__name__)

MAX_AVATAR_SIZE = 15 * 1024 * 1024
AVATAR_IMAGE_DIMENSIONS = (512, 512)


@router.get("/me", response_model=UsuarioResponse)
def obter_perfil(
    current_user: Usuario = Depends(get_current_user),
) -> Usuario:
    return current_user


@router.patch("/me", response_model=UsuarioResponse)
def atualizar_perfil(
    dados: UsuarioPerfilUpdate,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> Usuario:
    for campo in dados.model_fields_set:
        setattr(current_user, campo, getattr(dados, campo))
    db.commit()
    db.refresh(current_user)
    return current_user


@router.post("/me/avatar")
async def atualizar_avatar(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict[str, str]:
    if get_image_extension(file.content_type, file.filename) is None:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=(
                "Formato inválido. Use JPEG, PNG, WEBP, HEIC, HEIF ou AVIF."
            ),
        )

    conteudo = await file.read(MAX_AVATAR_SIZE + 1)
    if len(conteudo) > MAX_AVATAR_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="A imagem não pode ultrapassar 15 MB.",
        )
    try:
        conteudo = await asyncio.to_thread(
            process_image,
            conteudo,
            AVATAR_IMAGE_DIMENSIONS,
        )
    except ImageProcessingError as erro:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(erro),
        ) from erro

    nome_arquivo = f"{current_user.id}_{uuid4().hex}.webp"
    storage = get_supabase_storage_settings()
    supabase_url = (storage.SUPABASE_URL or "").rstrip("/")
    service_key = storage.SUPABASE_SERVICE_ROLE_KEY or ""
    bucket = storage.SUPABASE_STORAGE_BUCKET
    if supabase_url and service_key:
        object_name = f"avatars/{nome_arquivo}"
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resposta = await client.post(
                    (
                        f"{supabase_url}/storage/v1/object/"
                        f"{quote(bucket, safe='')}/{object_name}"
                    ),
                    content=conteudo,
                    headers={
                        "Authorization": f"Bearer {service_key}",
                        "apikey": service_key,
                        "Content-Type": "image/webp",
                        "x-upsert": "true",
                    },
                )
                resposta.raise_for_status()
        except httpx.HTTPError as erro:
            detalhe = (
                erro.response.text
                if isinstance(erro, httpx.HTTPStatusError)
                else str(erro)
            )
            logger.error(
                "Falha no upload de avatar ao Supabase Storage: %s",
                detalhe,
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Falha ao salvar imagem no storage.",
            ) from erro
        avatar_url = (
            f"{supabase_url}/storage/v1/object/public/"
            f"{quote(bucket, safe='')}/{object_name}"
        )
    else:
        try:
            AVATAR_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            caminho_arquivo = AVATAR_UPLOAD_DIR / nome_arquivo
            caminho_arquivo.write_bytes(conteudo)
        except OSError as erro:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Não foi possível salvar a foto de perfil.",
            ) from erro
        public_base_url = (
            os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
            or os.getenv("FRONTEND_URL", "").strip().rstrip("/")
        )
        caminho_publico = f"/uploads/avatars/{nome_arquivo}"
        avatar_url = (
            f"{public_base_url}{caminho_publico}"
            if public_base_url
            else caminho_publico
        )

    current_user.avatar_url = avatar_url
    db.commit()
    db.refresh(current_user)
    return {"avatar_url": avatar_url}


@router.post("/me/alterar-senha")
def alterar_senha(
    dados: AlterarSenhaRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict[str, str]:
    if not verify_password(dados.senha_atual, current_user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A senha atual está incorreta.",
        )

    current_user.hashed_password = hash_password(dados.nova_senha)
    db.commit()
    return {"detail": "Senha alterada com sucesso."}
