import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, status
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.core.config import get_email_settings
from app.db.database import get_db
from app.db.models import Usuario
from app.schemas.usuario import (
    RecuperarSenhaRequest,
    RedefinirSenhaRequest,
    UsuarioCreate,
    UsuarioLogin,
    UsuarioResponse,
    Token,
)
from app.core.security import (
    ALGORITHM,
    get_password_reset_secret,
    hash_password,
    verify_password,
    create_access_token,
    get_current_user  
)
from app.services.email_service import (
    EmailDeliveryError,
    enviar_email_recuperacao_senha,
)

router = APIRouter(
    prefix="/auth",
    tags=["Autenticação"]
)

def normalizar_email(email: str) -> str:
    return email.strip().lower()

def perfil_corresponde(usuario: Usuario, perfil: str) -> bool:
    perfil_normalizado = perfil.strip().lower()
    if perfil_normalizado in {"admin", "administrador", "lojista"}:
        return usuario.role == "admin"
    if perfil_normalizado in {"cliente", "usuario", "comum"}:
        return usuario.role == "cliente"
    return False


@router.post("/register", response_model=UsuarioResponse, status_code=status.HTTP_201_CREATED)
def cadastrar_usuario(usuario_data: UsuarioCreate, db: Session = Depends(get_db)):
    email = normalizar_email(str(usuario_data.email))
    usuario_existente = db.query(Usuario).filter(Usuario.email == email).first()
    if usuario_existente:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="E-mail já cadastrado no sistema."
        )

    novo_usuario = Usuario(
        nome=usuario_data.nome,
        email=email,
        hashed_password=hash_password(usuario_data.senha)
    )
    
    db.add(novo_usuario)
    db.commit()
    db.refresh(novo_usuario)
    return novo_usuario

@router.post("/login", response_model=Token)
def login_usuario(credentials: UsuarioLogin, db: Session = Depends(get_db)):
    email = normalizar_email(str(credentials.email))
    usuario = db.query(Usuario).filter(Usuario.email == email).first()
    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciais inválidas."
        )

    if not verify_password(credentials.senha, usuario.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciais inválidas."
        )

    if credentials.perfil and not perfil_corresponde(usuario, credentials.perfil):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Este acesso não pertence ao perfil selecionado.",
        )

    token_acesso = create_access_token(data={"sub": usuario.email, "id": usuario.id})

    return {
        "access_token": token_acesso,
        "token_type": "bearer",
        "user": UsuarioResponse(
            id=usuario.id,
            nome=usuario.nome,
            email=usuario.email,
            role=usuario.role,
            perfil=usuario.perfil,
            avatar_url=usuario.avatar_url,
            ativo=usuario.ativo,
            criado_em=usuario.criado_em,
        ),
    }

@router.post("/recuperar-senha", status_code=status.HTTP_202_ACCEPTED)
async def solicitar_recuperacao_senha(
    dados: RecuperarSenhaRequest,
    db: Session = Depends(get_db),
):
    base_url = (
        os.getenv("FRONTEND_URL", "").strip()
        or os.getenv("PUBLIC_BASE_URL", "").strip()
        or "http://localhost:5173"
    )
    reset_secret = get_password_reset_secret()
    email_settings = get_email_settings()
    if (
        not email_settings.RESEND_API_KEY
        and not email_settings.SMTP_HOST
        and not reset_secret
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="O serviço de recuperação de senha não está configurado.",
        )

    resposta = {
        "detail": (
            "Se o e-mail estiver cadastrado, enviaremos um link para redefinir "
            "a senha."
        )
    }
    usuario = (
        db.query(Usuario)
        .filter(Usuario.email == normalizar_email(str(dados.email)))
        .first()
    )
    if usuario is None:
        return resposta

    token = jwt.encode(
        {
            "sub": usuario.email,
            "purpose": "password_reset",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
        },
        reset_secret,
        algorithm=ALGORITHM,
    )
    link = (
        f"{base_url.rstrip('/')}/redefinir-senha?"
        f"{urlencode({'token': token})}"
    )
    try:
        await enviar_email_recuperacao_senha(usuario.email, link)
    except EmailDeliveryError as erro:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Não foi possível enviar o e-mail de recuperação.",
        ) from erro
    return resposta


@router.post("/reset-password")
def redefinir_senha(
    dados: RedefinirSenhaRequest,
    db: Session = Depends(get_db),
):
    try:
        claims = jwt.decode(
            dados.token,
            get_password_reset_secret(),
            algorithms=[ALGORITHM],
        )
    except JWTError as erro:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token de redefinição inválido ou expirado.",
        ) from erro

    email = claims.get("sub")
    if claims.get("purpose") != "password_reset" or not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token de redefinição inválido ou expirado.",
        )
    usuario = db.query(Usuario).filter(Usuario.email == email).first()
    if usuario is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token de redefinição inválido ou expirado.",
        )

    usuario.hashed_password = hash_password(dados.nova_senha)
    db.commit()
    return {"detail": "Senha redefinida com sucesso."}

@router.get("/me", response_model=UsuarioResponse)
def obter_usuario_logado(current_user: Usuario = Depends(get_current_user)):
    return current_user