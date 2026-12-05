import re
import unicodedata
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.db.models import TamanhoEnum


class VariacaoBase(BaseModel):
    tamanho: TamanhoEnum
    estoque: int

class VariacaoCreate(VariacaoBase):
    pass

class VariacaoResponse(VariacaoBase):
    id: int
    produto_id: int

    class Config:
        from_attributes = True

class ProdutoBase(BaseModel):
    nome: str
    descricao: Optional[str] = None
    preco: float
    desconto_percentual: float = Field(default=0, ge=0, le=100)
    imagem_capa: Optional[str] = None
    imagem_url: Optional[str] = None
    imagens: List[str] = Field(default_factory=list)
    imagens_galeria: List[str] = Field(default_factory=list)
    modelo_3d_url: Optional[str] = None
    ativo: bool = True

class ProdutoCreate(ProdutoBase):
    time_id: int
    variacoes: List[VariacaoCreate] = Field(default_factory=list)

class ProdutoUpdate(BaseModel):
    nome: Optional[str] = None
    descricao: Optional[str] = None
    preco: Optional[float] = None
    desconto_percentual: Optional[float] = Field(default=None, ge=0, le=100)
    imagem_capa: Optional[str] = None
    imagem_url: Optional[str] = None
    imagens: Optional[List[str]] = None
    imagens_galeria: Optional[List[str]] = None
    modelo_3d_url: Optional[str] = None
    ativo: Optional[bool] = None
    time_id: Optional[int] = None
    variacoes: Optional[List[VariacaoCreate]] = None

class ProdutoResponse(ProdutoBase):
    id: int
    time_id: int
    estoque: int = 0
    variacoes: List[VariacaoResponse] = Field(default_factory=list)

    @model_validator(mode="after")
    def preencher_imagens_anteriores(self):
        if not self.imagens:
            capa = self.imagem_url or self.imagem_capa
            self.imagens = ([capa] if capa else []) + self.imagens_galeria
        if self.imagens:
            self.imagem_url = self.imagens[0]
            self.imagem_capa = self.imagens[0]
            self.imagens_galeria = list(self.imagens)
        return self

    class Config:
        from_attributes = True

class CategoriaBase(BaseModel):
    nome: str
    slug: str

    @field_validator("nome")
    @classmethod
    def normalizar_nome(cls, valor: str) -> str:
        valor = " ".join(valor.strip().split())
        if not valor:
            raise ValueError("O nome da categoria não pode ser vazio.")
        return valor

    @field_validator("slug")
    @classmethod
    def normalizar_slug(cls, valor: str) -> str:
        valor = unicodedata.normalize("NFKD", valor.strip())
        valor = "".join(
            caractere for caractere in valor
            if not unicodedata.combining(caractere)
        )
        slug = re.sub(r"[^a-z0-9]+", "-", valor.lower()).strip("-")
        if not slug:
            raise ValueError("O slug da categoria não pode ser vazio.")
        return slug

class CategoriaResponse(CategoriaBase):
    id: int

    class Config:
        from_attributes = True