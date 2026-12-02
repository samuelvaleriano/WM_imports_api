from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


class CampanhaBanner(BaseModel):
    id: int | None = None
    imagem_url: HttpUrl
    frase_promocional: str = Field(min_length=1, max_length=200)
    badge: str | None = Field(default=None, max_length=100)
    titulo: str | None = Field(default=None, max_length=200)
    subtitulo: str | None = Field(default=None, max_length=500)
    link: str | None = Field(default=None, max_length=500)
    texto_botao: str | None = Field(default=None, max_length=100)


class AtualizarBanners(BaseModel):
    campanhas: list[CampanhaBanner]


class HeroBannerResponse(BaseModel):
    campanhas: list[CampanhaBanner]


class PedidoStatusEntregaUpdate(BaseModel):
    status_entrega: Literal["enviado", "entregue"]


class PedidoCancelamentoRequest(BaseModel):
    motivo_cancelamento: str | None = None


class PedidoItemAdminResponse(BaseModel):
    produto_id: int
    nome: str
    tamanho: str
    quantidade: int
    preco_unitario: float
    imagem_url: str | None


class ClientePedidoAdminResponse(BaseModel):
    nome: str | None
    email: str


class PedidoAdminResponse(BaseModel):
    id: int
    status: str
    status_entrega: str
    total: float
    valor_frete: float = 0
    valor_frete: float
    endereco_entrega: str | None
    modalidade_frete: str | None
    prazo_entrega_dias: int | None
    created_at: datetime | None
    data_pagamento: datetime | None
    data_limite_entrega: datetime | None
    data_envio: datetime | None
    data_entrega: datetime | None
    motivo_cancelamento: str | None = None
    data_cancelamento: datetime | None = None
    email_cancelamento_enviado: bool = False
    cliente: ClientePedidoAdminResponse
    itens: list[PedidoItemAdminResponse]
