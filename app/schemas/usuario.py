from datetime import datetime
from typing import Optional

from pydantic import (
    AliasChoices,
    BaseModel,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

class UsuarioCreate(BaseModel):
    nome: Optional[str] = None
    email: EmailStr
    senha: str = Field(validation_alias=AliasChoices("senha", "password"))

class UsuarioLogin(BaseModel):
    email: EmailStr
    senha: str = Field(validation_alias=AliasChoices("senha", "password"))
    perfil: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("perfil", "role", "tipo", "tipo_usuario"),
    )

class UsuarioResponse(BaseModel):
    id: int
    nome: Optional[str] = None
    email: EmailStr
    role: str
    perfil: str
    avatar_url: Optional[str] = None
    ativo: bool
    criado_em: datetime

    class Config:
        from_attributes = True


class Token(BaseModel):
    access_token: str
    token_type: str
    user: UsuarioResponse


class UsuarioPerfilUpdate(BaseModel):
    nome: str | None = Field(default=None, max_length=100)
    avatar_url: str | None = Field(default=None, max_length=1000)

    @field_validator("nome")
    @classmethod
    def validar_nome(cls, valor: str | None) -> str:
        if valor is None or not valor.strip():
            raise ValueError("O nome não pode ficar vazio.")
        return valor.strip()

    @field_validator("avatar_url")
    @classmethod
    def normalizar_avatar_url(cls, valor: str | None) -> str | None:
        if valor is None:
            return None
        return valor.strip() or None

    @model_validator(mode="after")
    def validar_campos_informados(self):
        if not self.model_fields_set:
            raise ValueError("Informe ao menos um campo para atualizar.")
        return self


class AlterarSenhaRequest(BaseModel):
    senha_atual: str
    nova_senha: str = Field(min_length=6, max_length=72)


class RecuperarSenhaRequest(BaseModel):
    email: EmailStr


class RedefinirSenhaRequest(BaseModel):
    token: str = Field(min_length=1)
    nova_senha: str = Field(min_length=6, max_length=72)