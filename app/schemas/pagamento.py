import re
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.db.models import TamanhoEnum
from app.schemas.frete import normalizar_cep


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
    nome: Optional[str] = Field(default=None, max_length=150)
    cpf: str
    valor_total: Optional[float] = Field(default=None, gt=0)
    total: Optional[float] = Field(default=None, gt=0)
    amount: Optional[float] = Field(default=None, gt=0)
    subtotal: Optional[float] = Field(default=None, ge=0)
    endereco_entrega: Optional[str] = Field(default=None, max_length=2000)
    cep: Optional[str] = None
    frete_id: Optional[str] = Field(default=None, min_length=1)
    frete_opcao: Optional[str] = Field(default=None, min_length=1)
    valor_frete: float = Field(default=0, ge=0)
    modalidade_frete: Optional[str] = Field(default=None, max_length=100)
    prazo_entrega_dias: Optional[int] = Field(default=None, ge=0)

    @field_validator("cep")
    @classmethod
    def validar_cep(cls, valor: Optional[str]) -> Optional[str]:
        if valor is None:
            return None
        return normalizar_cep(valor)

    @field_validator("nome")
    @classmethod
    def normalizar_nome(cls, valor: Optional[str]) -> Optional[str]:
        if valor is None:
            return None
        nome = " ".join(valor.split())
        return nome or None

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

    @field_validator("modalidade_frete")
    @classmethod
    def normalizar_modalidade_frete(cls, valor: Optional[str]) -> Optional[str]:
        if valor is None:
            return None
        modalidade = valor.strip()
        return modalidade or None

    @model_validator(mode="after")
    def validar_opcao_frete(self):
        if self.frete_id and self.frete_opcao and self.frete_id != self.frete_opcao:
            raise ValueError("frete_id e frete_opcao devem identificar a mesma opção.")
        if self.frete_id is None:
            self.frete_id = self.frete_opcao

        totais_enviados = [
            valor
            for valor in (self.valor_total, self.total, self.amount)
            if valor is not None
        ]
        if len({round(valor, 2) for valor in totais_enviados}) > 1:
            raise ValueError("Informe apenas um total ou valores iguais.")

        if bool(self.cep) != bool(self.frete_id):
            raise ValueError("Informe o CEP e a opção de frete juntos.")
        if self.valor_frete > 0 and not self.frete_id:
            raise ValueError("Selecione uma opção de frete válida.")
        return self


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
    mensagem: Optional[str] = None
    status_detail: Optional[str] = None
    pix_qr_code: Optional[str] = None
    pix_qr_code_base64: Optional[str] = None
    qr_code: Optional[str] = None
    ticket_url: Optional[str] = None
    pix_copia_cola: Optional[str] = None
    qr_code_base64: Optional[str] = None
    valor_frete: float = 0
    total: Optional[float] = None


class PagamentoPixResponse(PagamentoResponse):
    qr_code: Optional[str] = None
    qr_code_base64: Optional[str] = None


class PagamentoCartaoResponse(PagamentoResponse):
    mensagem: str


class StatusPagamentoResponse(BaseModel):
    pedido_id: int
    payment_id: str
    status: str
    status_detail: Optional[str] = None
    qr_code: Optional[str] = None
    qr_code_base64: Optional[str] = None
    ticket_url: Optional[str] = None
