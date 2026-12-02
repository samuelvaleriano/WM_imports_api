import re

from pydantic import BaseModel, Field, field_validator


def normalizar_cep(valor: str) -> str:
    cep = valor.strip()
    if not re.fullmatch(r"\d{5}-?\d{3}", cep):
        raise ValueError("Informe um CEP válido com 8 dígitos.")
    return cep.replace("-", "")


class CalcularFreteRequest(BaseModel):
    cep: str
    subtotal: float = Field(default=0, ge=0)
    quantidade_itens: int = Field(default=1, ge=1)

    @field_validator("cep")
    @classmethod
    def validar_cep(cls, valor: str) -> str:
        return normalizar_cep(valor)


class OpcaoFrete(BaseModel):
    id: str
    nome: str
    prazo_dias: int
    valor: float


class CalcularFreteResponse(BaseModel):
    cep: str
    opcoes: list[OpcaoFrete]
