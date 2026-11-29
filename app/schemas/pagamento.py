import re
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.db.models import TamanhoEnum


class ItemPedidoCreate(BaseModel):
    variacao_id: Optional[int] = Field(default=None, gt=0)
    produto_id: Optional[int] = Field(default=None, gt=0)
    tamanho: Optional[TamanhoEnum] = None
    quantidade: int = Field(gt=0)

    @model_validator(mode="after")
    def validar_variacao_ou_produto_tamanho(self):
        tem_variacao = self.variacao_id is not None
        tem_produto = self.produto_id is not None
        tem_tamanho = self.tamanho is not None

        if not tem_variacao and not (tem_produto and tem_tamanho):
            raise ValueError("Informe variacao_id ou o par produto_id e tamanho.")
        if tem_produto != tem_tamanho:
            raise ValueError("produto_id e tamanho devem ser informados juntos.")
        return self


class CheckoutBase(BaseModel):
    itens: List[ItemPedidoCreate] = Field(min_length=1)
    cpf: str
    endereco_entrega: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("cpf")
    @classmethod
    def validar_cpf(cls, valor: str) -> str:
        cpf = re.sub(r"\D", "", valor)
        if len(cpf) != 11 or len(set(cpf)) == 1:
            raise ValueError("Informe um CPF válido.")

        digitos = [int(digito) for digito in cpf]
        for tamanho in (9, 10):
            soma = sum(
                digitos[indice] * (tamanho + 1 - indice)
                for indice in range(tamanho)
            )
            digito = (soma * 10) % 11
            digito = 0 if digito == 10 else digito
            if digito != digitos[tamanho]:
                raise ValueError("Informe um CPF válido.")

        return cpf

    @field_validator("endereco_entrega")
    @classmethod
    def normalizar_endereco_entrega(cls, valor: Optional[str]) -> Optional[str]:
        if valor is None:
            return None
        endereco = valor.strip()
        return endereco or None


class PagamentoPixCreate(CheckoutBase):
    pass


class PagamentoCartaoCreate(CheckoutBase):
    token: str = Field(min_length=1)
    installments: int = Field(ge=1)
    payment_method_id: str = Field(min_length=1)


class PagamentoResponse(BaseModel):
    pedido_id: int
    payment_id: str
    status: str
    status_detail: Optional[str] = None
    pix_qr_code: Optional[str] = None
    pix_qr_code_base64: Optional[str] = None


class StatusPagamentoResponse(BaseModel):
    pedido_id: int
    payment_id: str
    status: str
    status_detail: Optional[str] = None
