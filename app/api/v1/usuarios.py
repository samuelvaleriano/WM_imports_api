from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.core.security import get_current_user, hash_password, verify_password
from app.core.uploads import AVATAR_UPLOAD_DIR
from app.db.database import get_db
from app.db.models import Usuario
from app.schemas.usuario import AlterarSenhaRequest, UsuarioPerfilUpdate, UsuarioResponse

router = APIRouter(prefix="/usuarios", tags=["Usuários"])

MAX_AVATAR_SIZE = 5 * 1024 * 1024
ALLOWED_AVATAR_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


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
    extensao = ALLOWED_AVATAR_TYPES.get(file.content_type or "")
    if extensao is None:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Formato inválido. Envie uma imagem JPEG, PNG ou WEBP.",
        )

    conteudo = await file.read(MAX_AVATAR_SIZE + 1)
    if len(conteudo) > MAX_AVATAR_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="A imagem não pode ultrapassar 5 MB.",
        )

    nome_arquivo = f"{uuid4().hex}{extensao}"
    AVATAR_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    caminho_arquivo = AVATAR_UPLOAD_DIR / nome_arquivo
    caminho_arquivo.write_bytes(conteudo)
    avatar_url = f"/uploads/avatars/{nome_arquivo}"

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
