import asyncio
import html
import ipaddress
import logging
import os
import re
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from html.parser import HTMLParser
from typing import Optional, Tuple
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.config import (
    EmailSettings,
    StoreBrandSettings,
    get_email_settings,
    get_store_brand_settings,
)


logger = logging.getLogger("uvicorn.error")
_RESEND_URL = "https://api.resend.com/emails"
_REQUEST_TIMEOUT = 5.0


class _TextoEmailParser(HTMLParser):
    _TAGS_DE_BLOCO = {"br", "div", "h1", "h2", "li", "p", "tr"}
    _TAGS_DE_CELULA = {"td", "th"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self.links: list[str | None] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._TAGS_DE_BLOCO:
            self.partes.append("\n")
        elif tag == "a":
            self.links.append(dict(attrs).get("href"))

    def handle_endtag(self, tag: str) -> None:
        if tag in self._TAGS_DE_BLOCO:
            self.partes.append("\n")
        elif tag in self._TAGS_DE_CELULA:
            self.partes.append(" | ")
        elif tag == "a" and self.links:
            href = self.links.pop()
            if href:
                self.partes.append(f" ({href})")

    def handle_data(self, data: str) -> None:
        self.partes.append(data)


class EmailDeliveryError(Exception):
    pass


@dataclass(frozen=True)
class ItemEmail:
    nome: str
    tamanho: str
    quantidade: int
    preco_unitario: float
    subtotal: float
    imagem_url: Optional[str]


@dataclass(frozen=True)
class DadosPedidoEmail:
    pedido_id: int
    cliente_nome: str
    cliente_email: str
    data_hora_compra: str
    metodo_pagamento: str
    itens: Tuple[ItemEmail, ...]
    endereco_entrega: Optional[str]
    total: float
    mp_transaction_id: Optional[str]
    modalidade_frete: Optional[str] = None
    prazo_entrega_dias: Optional[int] = None
    valor_frete: float = 0.0
    data_pagamento: Optional[str] = None
    data_limite_entrega: Optional[str] = None

    @property
    def transaction_id(self) -> Optional[str]:
        return self.mp_transaction_id


@dataclass(frozen=True)
class DadosPedidoCancelamentoEmail:
    pedido_id: int
    cliente_nome: str
    cliente_email: str
    itens: Tuple[ItemEmail, ...]
    total: float
    motivo_cancelamento: Optional[str]
    data_cancelamento: str
    pagamento_realizado: bool
    estoque_devolvido: bool


@dataclass(frozen=True)
class DadosStatusPedidoEmail:
    pedido_id: int
    cliente_nome: str
    cliente_email: str
    total: float
    status_entrega: str


def _escapar(valor: object) -> str:
    return html.escape(str(valor), quote=True)


def _html_para_texto(conteudo_html: str) -> str:
    parser = _TextoEmailParser()
    parser.feed(conteudo_html)
    texto = "".join(parser.partes)
    texto = re.sub(r"[ \t\r\f\v]+", " ", texto)
    texto = re.sub(r" *\n *", "\n", texto)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


def _formatar_moeda(valor: float) -> str:
    formatado = f"{valor:,.2f}"
    return f"R$ {formatado.replace(',', '_').replace('.', ',').replace('_', '.')}"


def _host_local(host: Optional[str]) -> bool:
    if not host:
        return True
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalizar_imagem_url(imagem_url: Optional[str]) -> Optional[str]:
    valor = (imagem_url or "").strip()
    if not valor:
        return None

    try:
        url = urlsplit(valor)
    except ValueError:
        return None
    if url.scheme.lower() in {"http", "https"} and url.netloc:
        return None if _host_local(url.hostname) else valor
    if url.scheme or url.netloc:
        return None

    base = (
        os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
        or os.getenv("FRONTEND_URL", "").strip().rstrip("/")
    )
    if not base:
        return None
    try:
        base_url = urlsplit(base)
    except ValueError:
        return None
    if (
        base_url.scheme.lower() not in {"http", "https"}
        or not base_url.netloc
        or _host_local(base_url.hostname)
    ):
        return None
    return urljoin(f"{base}/", valor.lstrip("/"))


def _linhas_itens(dados: DadosPedidoEmail) -> str:
    linhas = []
    for item in dados.itens:
        nome = _escapar(item.nome)
        tamanho = _escapar(item.tamanho)
        quantidade = _escapar(item.quantidade)
        unitario = _formatar_moeda(item.preco_unitario)
        subtotal = _formatar_moeda(item.subtotal)
        linhas.append(
            "<tr>"
            f'<td style="padding:12px;border-bottom:1px solid #232d38;color:#ffffff;">{nome}</td>'
            f'<td style="padding:12px;border-bottom:1px solid #232d38;color:#cbd5e1;">{tamanho}</td>'
            f'<td style="padding:12px;border-bottom:1px solid #232d38;color:#cbd5e1;text-align:center;">{quantidade}</td>'
            f'<td style="padding:12px;border-bottom:1px solid #232d38;color:#cbd5e1;text-align:right;">{unitario}</td>'
            f'<td style="padding:12px;border-bottom:1px solid #232d38;color:#ffffff;text-align:right;">{subtotal}</td>'
            "</tr>"
        )
    return "".join(linhas)


def _tabela_itens(dados: DadosPedidoEmail) -> str:
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'style="width:100%;border-collapse:collapse;margin:16px 0;">'
        "<thead><tr>"
        '<th style="padding:10px 12px;color:#cbd5e1;text-align:left;border-bottom:1px solid #232d38;">Item</th>'
        '<th style="padding:10px 12px;color:#cbd5e1;text-align:left;border-bottom:1px solid #232d38;">Tamanho</th>'
        '<th style="padding:10px 12px;color:#cbd5e1;text-align:center;border-bottom:1px solid #232d38;">Qtd.</th>'
        '<th style="padding:10px 12px;color:#cbd5e1;text-align:right;border-bottom:1px solid #232d38;">Unitário</th>'
        '<th style="padding:10px 12px;color:#cbd5e1;text-align:right;border-bottom:1px solid #232d38;">Subtotal</th>'
        "</tr></thead>"
        f"<tbody>{_linhas_itens(dados)}</tbody>"
        "</table>"
    )


def _miniatura_item(item: ItemEmail) -> str:
    imagem_url = normalizar_imagem_url(item.imagem_url)
    if imagem_url:
        return (
            f'<img src="{_escapar(imagem_url)}" alt="{_escapar(item.nome)}" '
            'width="72" height="72" style="display:block;width:72px;height:72px;'
            'object-fit:cover;border-radius:8px;border:1px solid #232d38;">'
        )
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" width="72" '
        'height="72" style="width:72px;height:72px;background-color:#0b0f14;'
        'border:1px solid #232d38;border-radius:8px;">'
        '<tr><td align="center" valign="middle" style="color:#10b981;'
        'font-size:15px;font-weight:700;">WM</td></tr></table>'
    )


def _linhas_itens_cliente(
    dados: DadosPedidoEmail | DadosPedidoCancelamentoEmail,
) -> str:
    linhas = []
    for item in dados.itens:
        nome = _escapar(item.nome)
        tamanho = _escapar(item.tamanho)
        quantidade = _escapar(item.quantidade)
        linhas.append(
            '<tr><td width="88" valign="top" style="width:88px;padding:12px 8px 12px 0;'
            'border-bottom:1px solid #232d38;">'
            f"{_miniatura_item(item)}</td>"
            '<td valign="top" style="padding:12px 0;border-bottom:1px solid #232d38;">'
            '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
            'style="width:100%;border-collapse:collapse;">'
            f'<tr><td colspan="2" style="padding:0 0 7px;color:#ffffff;'
            f'font-size:15px;font-weight:700;">{nome}</td></tr>'
            f'<tr><td colspan="2" style="padding:0 0 7px;color:#cbd5e1;'
            f'font-size:13px;">Tamanho: {tamanho} &nbsp;|&nbsp; Quantidade: {quantidade}</td></tr>'
            f'<tr><td style="padding:0;color:#cbd5e1;font-size:12px;">'
            f'Unitário: {_formatar_moeda(item.preco_unitario)}</td>'
            f'<td align="right" style="padding:0;color:#10b981;font-size:13px;'
            f'font-weight:700;">Subtotal: {_formatar_moeda(item.subtotal)}</td></tr>'
            "</table></td></tr>"
        )
    return "".join(linhas)


def _tabela_itens_cliente(
    dados: DadosPedidoEmail | DadosPedidoCancelamentoEmail,
) -> str:
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="width:100%;border-collapse:collapse;margin:16px 0;">'
        f"<tbody>{_linhas_itens_cliente(dados)}</tbody></table>"
    )


def _linha_informacao(rotulo: str, valor: str) -> str:
    return (
        '<tr><td valign="top" style="padding:8px 10px 8px 0;color:#cbd5e1;'
        'font-size:13px;">'
        f"{_escapar(rotulo)}</td>"
        '<td valign="top" style="padding:8px 0;color:#ffffff;font-size:13px;'
        'line-height:1.5;">'
        f"{_escapar(valor)}</td></tr>"
    )


def _layout_email(
    conteudo: str,
    conteudo_em_linhas: bool = False,
) -> str:
    brand: StoreBrandSettings = get_store_brand_settings()
    nome_loja = _escapar(brand.STORE_NAME)
    logo = (
        f'<img src="{_escapar(brand.STORE_LOGO_URL)}" alt="Logo de {nome_loja}" '
        'width="72" height="72" style="display:block;width:72px;height:72px;'
        'margin:0 auto 12px;border:2px solid #10b981;border-radius:50%;'
        'object-fit:cover;">'
        if brand.STORE_LOGO_URL
        else ""
    )
    corpo = (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'width="100%" style="width:100%;border-collapse:collapse;">'
        f"<tbody>{conteudo}</tbody></table>"
        if conteudo_em_linhas
        else (
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            'width="100%" style="width:100%;border-collapse:collapse;">'
            f'<tr><td style="padding:8px 0;color:#cbd5e1;">{conteudo}</td></tr>'
            "</table>"
        )
    )
    return (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "</head>"
        '<body bgcolor="#0b0f14" style="margin:0;padding:24px 12px;'
        'background-color:#0b0f14;font-family:Arial,Helvetica,sans-serif;'
        'color:#cbd5e1;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'width="100%" bgcolor="#0b0f14" style="width:100%;background-color:#0b0f14;">'
        '<tr><td align="center" style="padding:0;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'width="680" bgcolor="#141a21" style="width:100%;max-width:680px;'
        'background-color:#141a21;border:1px solid #232d38;border-radius:12px;">'
        '<tr><td style="padding:28px 24px;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'width="100%" style="width:100%;border-collapse:collapse;">'
        f'<tr><td align="center" style="padding:0 0 24px;color:#ffffff;'
        f'font-size:21px;font-weight:700;letter-spacing:1px;">{logo}'
        f"{nome_loja}</td></tr></table>"
        f"{corpo}"
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'width="100%" style="width:100%;border-collapse:collapse;">'
        f'<tr><td style="padding:28px 0 0;color:#cbd5e1;font-size:13px;">'
        f"Equipe {nome_loja}</td></tr></table>"
        "</td></tr></table></td></tr></table></body></html>"
    )


def _secao_email_lojista(titulo: str, conteudo: str) -> str:
    return (
        '<tr><td style="padding:10px 0;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'width="100%" style="width:100%;background-color:#0b0f14;'
        'border:1px solid #232d38;border-radius:8px;">'
        f'<tr><td style="padding:14px 16px 8px;color:#10b981;'
        f'font-size:14px;font-weight:700;">{_escapar(titulo)}</td></tr>'
        f'<tr><td style="padding:4px 16px 14px;">{conteudo}</td></tr>'
        "</table></td></tr>"
    )


def gerar_email_confirmacao_cliente(dados: DadosPedidoEmail) -> str:
    endereco = dados.endereco_entrega or "Retirada na loja"
    transacao = dados.mp_transaction_id or "Não informado"
    conteudo = (
        '<div style="display:inline-block;margin-top:18px;padding:7px 12px;'
        'border-radius:20px;background-color:#10b981;color:#052e16;'
        'font-size:13px;font-weight:700;">Pagamento Confirmado</div>'
        f'<h1 style="margin:22px 0 10px;color:#ffffff;font-size:23px;">'
        f'Olá, {_escapar(dados.cliente_nome)}!</h1>'
        f'<p style="margin:0;color:#cbd5e1;line-height:1.6;">'
        f'Seu pedido <strong style="color:#ffffff;">#{dados.pedido_id}</strong> '
        "foi confirmado. Confira os detalhes:</p>"
        f"{_tabela_itens_cliente(dados)}"
        '<div style="margin-top:20px;padding:16px;background-color:#0b0f14;'
        'border:1px solid #232d38;border-radius:8px;">'
        '<div style="margin-bottom:8px;color:#cbd5e1;font-size:13px;'
        'font-weight:700;">Informações da compra</div>'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="width:100%;border-collapse:collapse;">'
        f"{_linha_informacao('Pedido', f'#{dados.pedido_id}')}"
        f"{_linha_informacao('Data/Hora', dados.data_hora_compra)}"
        f"{_linha_informacao('Forma de pagamento', dados.metodo_pagamento)}"
        f"{_linha_informacao('Código da transação', transacao)}"
        f"{_linha_informacao('Endereço de entrega', endereco)}"
        "</table>"
        '<p style="margin:16px 0 0;padding-top:14px;border-top:1px solid #232d38;'
        'text-align:right;color:#cbd5e1;">Total pago: '
        f'<strong style="color:#10b981;font-size:20px;">'
        f"{_formatar_moeda(dados.total)}</strong></p></div>"
    )
    return _layout_email(conteudo)


def gerar_email_novo_pedido_cliente(dados: DadosPedidoEmail) -> str:
    conteudo = (
        '<div style="display:inline-block;margin-top:18px;padding:7px 12px;'
        'border-radius:20px;background-color:#10b981;color:#052e16;'
        'font-size:13px;font-weight:700;">PEDIDO RECEBIDO</div>'
        f'<h1 style="margin:22px 0 10px;color:#ffffff;font-size:23px;">'
        f'Olá, {_escapar(dados.cliente_nome)}!</h1>'
        '<p style="margin:0;color:#cbd5e1;line-height:1.6;">'
        f'Recebemos seu pedido <strong style="color:#ffffff;">'
        f'#{dados.pedido_id}</strong>. O pagamento está aguardando confirmação.'
        '</p>'
        f"{_tabela_itens_cliente(dados)}"
        '<p style="margin:16px 0 0;text-align:right;color:#cbd5e1;">'
        "Total do pedido: "
        f'<strong style="color:#10b981;font-size:20px;">'
        f"{_formatar_moeda(dados.total)}</strong></p>"
    )
    return _layout_email(conteudo)


def gerar_email_novo_pedido_lojista(dados: DadosPedidoEmail) -> str:
    conteudo = (
        '<div style="display:inline-block;margin-top:18px;padding:7px 12px;'
        'border-radius:20px;background-color:#10b981;color:#052e16;'
        'font-size:13px;font-weight:700;">NOVO PEDIDO • AGUARDANDO PAGAMENTO'
        '</div>'
        f'<h1 style="margin:22px 0 10px;color:#ffffff;font-size:23px;">'
        f'Pedido #{dados.pedido_id}</h1>'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="width:100%;border-collapse:collapse;">'
        f"{_linha_informacao('Cliente', dados.cliente_nome)}"
        f"{_linha_informacao('E-mail', dados.cliente_email)}"
        f"{_linha_informacao('Data/Hora', dados.data_hora_compra)}"
        f"{_linha_informacao('Forma de pagamento', dados.metodo_pagamento)}"
        f"{_linha_informacao('Endereço de entrega', dados.endereco_entrega or 'Retirada na loja')}"
        "</table>"
        f"{_tabela_itens_cliente(dados)}"
        '<p style="margin:16px 0 0;text-align:right;color:#cbd5e1;">'
        "Total do pedido: "
        f'<strong style="color:#10b981;font-size:20px;">'
        f"{_formatar_moeda(dados.total)}</strong></p>"
    )
    return _layout_email(conteudo)


def gerar_email_status_pedido(
    dados: DadosStatusPedidoEmail,
    para_lojista: bool = False,
) -> str:
    status_texto = {
        "enviado": "está a caminho",
        "entregue": "foi entregue",
    }.get(dados.status_entrega, dados.status_entrega)
    if para_lojista:
        saudacao = (
            f'O pedido <strong style="color:#ffffff;">#{dados.pedido_id}</strong> '
            f'de {_escapar(dados.cliente_nome)} {status_texto}.'
        )
    else:
        saudacao = (
            f'Seu pedido <strong style="color:#ffffff;">#{dados.pedido_id}</strong> '
            f'{status_texto}.'
        )
    titulo = (
        "Atualização do pedido"
        if para_lojista
        else f"Olá, {_escapar(dados.cliente_nome)}!"
    )
    conteudo = (
        '<div style="display:inline-block;margin-top:18px;padding:7px 12px;'
        'border-radius:20px;background-color:#10b981;color:#052e16;'
        'font-size:13px;font-weight:700;">ATUALIZAÇÃO DO PEDIDO</div>'
        f'<h1 style="margin:22px 0 10px;color:#ffffff;font-size:23px;">'
        f"{titulo}</h1>"
        '<p style="margin:0;color:#cbd5e1;line-height:1.6;">'
        f"{saudacao}</p>"
        '<p style="margin:16px 0 0;text-align:right;color:#cbd5e1;">'
        "Total do pedido: "
        f'<strong style="color:#10b981;font-size:20px;">'
        f"{_formatar_moeda(dados.total)}</strong></p>"
    )
    return _layout_email(conteudo)


def gerar_email_alerta_lojista(dados: DadosPedidoEmail) -> str:
    endereco = dados.endereco_entrega or "Retirada na loja"
    modalidade = dados.modalidade_frete or "Retirada na loja"
    prazo = (
        f"{dados.prazo_entrega_dias} dias"
        if dados.prazo_entrega_dias is not None
        else "Não informado"
    )
    transacao = dados.transaction_id or "Não informado"
    limite_entrega = dados.data_limite_entrega or "Não informada"
    endereco_html = (
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'width="100%" style="width:100%;border-collapse:collapse;">'
        '<tr><td style="padding:8px 0;color:#cbd5e1;font-size:13px;">'
        "Endereço completo de entrega</td></tr>"
        f'<tr><td style="padding:12px;background-color:#141a21;'
        'border:1px solid #232d38;border-radius:6px;color:#ffffff;'
        f'font-size:15px;line-height:1.5;">{_escapar(endereco)}</td></tr>'
        "</table>"
    )
    prazo_html = (
        '<tr><td valign="top" style="padding:8px 10px 8px 0;color:#cbd5e1;'
        'font-size:13px;">Data Limite de Entrega</td>'
        '<td valign="top" style="padding:8px 0;color:#10b981;'
        'font-size:13px;font-weight:700;">'
        f"{_escapar(limite_entrega)}</td></tr>"
    )
    frete_html = (
        _linha_informacao("Valor do frete", _formatar_moeda(dados.valor_frete))
        if dados.valor_frete > 0
        else ""
    )
    conteudo = (
        '<tr><td style="padding:0 0 14px;">'
        '<table role="presentation" cellpadding="0" cellspacing="0">'
        '<tr><td style="padding:7px 12px;background-color:#10b981;'
        'border-radius:20px;color:#052e16;font-size:12px;font-weight:700;">'
        "NOVA VENDA • AGUARDANDO ENVIO</td></tr></table></td></tr>"
        f'<tr><td style="padding:0 0 4px;color:#ffffff;font-size:24px;'
        f'font-weight:700;">Pedido #{dados.pedido_id}</td></tr>'
        f'<tr><td style="padding:0 0 14px;color:#cbd5e1;font-size:13px;">'
        f'Data da compra: {_escapar(dados.data_hora_compra)}</td></tr>'
        + _secao_email_lojista(
            "1. Dados do Comprador e Entrega",
            '<table role="presentation" cellpadding="0" cellspacing="0" '
            'width="100%" style="width:100%;border-collapse:collapse;">'
            f"{_linha_informacao('Nome do cliente', dados.cliente_nome)}"
            f"{_linha_informacao('E-mail', dados.cliente_email)}"
            "</table>"
            f"{endereco_html}"
            '<table role="presentation" cellpadding="0" cellspacing="0" '
            'width="100%" style="width:100%;border-collapse:collapse;margin-top:8px;">'
            f"{_linha_informacao('Modalidade de frete', modalidade)}"
            f"{_linha_informacao('Prazo estimado', prazo)}"
            f"{prazo_html}"
            "</table>",
        )
        + _secao_email_lojista(
            "2. Itens para Separação",
            _tabela_itens_cliente(dados),
        )
        + _secao_email_lojista(
            "3. Resumo Financeiro e Pagamento",
            '<table role="presentation" cellpadding="0" cellspacing="0" '
            'width="100%" style="width:100%;border-collapse:collapse;">'
            f"{_linha_informacao('Forma de pagamento', dados.metodo_pagamento)}"
            f"{_linha_informacao('Data do pagamento', dados.data_pagamento or 'Não informada')}"
            f"{_linha_informacao('ID da transação do Mercado Pago', transacao)}"
            f"{frete_html}"
            '<tr><td style="padding:14px 0 0;border-top:1px solid #232d38;'
            'color:#cbd5e1;font-size:14px;">Total Pago</td>'
            f'<td align="right" style="padding:14px 0 0;border-top:1px solid #232d38;'
            f'color:#10b981;font-size:20px;font-weight:700;">'
            f'{_formatar_moeda(dados.total)}</td></tr></table>',
        )
    )
    return _layout_email(conteudo, conteudo_em_linhas=True)


def assunto_alerta_lojista(dados: DadosPedidoEmail) -> str:
    return (
        f"Nova Venda Realizada - Pedido #{dados.pedido_id} "
        f"({_formatar_moeda(dados.total)})"
    )


def assunto_cancelamento_cliente(dados: DadosPedidoCancelamentoEmail) -> str:
    return f"Pedido #{dados.pedido_id} Cancelado - WM Imports"


def assunto_cancelamento_lojista(dados: DadosPedidoCancelamentoEmail) -> str:
    return f"Venda Cancelada - Pedido #{dados.pedido_id} - WM Imports"


def gerar_email_cancelamento_cliente(
    dados: DadosPedidoCancelamentoEmail,
) -> str:
    aviso_estorno = (
        "Como o pedido estava pago, o estorno do valor deve ser processado "
        "pelo meio de pagamento utilizado."
        if dados.pagamento_realizado
        else "Nenhum pagamento havia sido confirmado para este pedido."
    )
    motivo = (
        _linha_informacao("Motivo do cancelamento", dados.motivo_cancelamento)
        if dados.motivo_cancelamento
        else ""
    )
    conteudo = (
        '<div style="display:inline-block;margin-top:18px;padding:7px 12px;'
        'border-radius:20px;background-color:#10b981;color:#052e16;'
        'font-size:13px;font-weight:700;">Pedido Cancelado</div>'
        f'<h1 style="margin:22px 0 10px;color:#ffffff;font-size:23px;">'
        f'Olá, {_escapar(dados.cliente_nome)}!</h1>'
        '<p style="margin:0;color:#cbd5e1;line-height:1.6;">'
        f'Seu pedido <strong style="color:#ffffff;">#{dados.pedido_id}</strong> '
        "foi cancelado.</p>"
        f"{_tabela_itens_cliente(dados)}"
        '<div style="margin-top:20px;padding:16px;background-color:#0b0f14;'
        'border:1px solid #232d38;border-radius:8px;">'
        '<div style="margin-bottom:8px;color:#cbd5e1;font-size:13px;'
        'font-weight:700;">Informações do cancelamento</div>'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="width:100%;border-collapse:collapse;">'
        f"{_linha_informacao('Pedido', f'#{dados.pedido_id}')}"
        f"{_linha_informacao('Data do cancelamento', dados.data_cancelamento)}"
        f"{motivo}"
        "</table>"
        '<p style="margin:16px 0 0;padding-top:14px;border-top:1px solid #232d38;'
        'color:#cbd5e1;line-height:1.6;">'
        f"{_escapar(aviso_estorno)}</p>"
        '<p style="margin:14px 0 0;text-align:right;color:#cbd5e1;">'
        "Total do pedido: "
        f'<strong style="color:#10b981;font-size:20px;">'
        f"{_formatar_moeda(dados.total)}</strong></p></div>"
    )
    return _layout_email(conteudo)


def gerar_email_cancelamento_lojista(
    dados: DadosPedidoCancelamentoEmail,
) -> str:
    aviso_estoque = (
        "As quantidades dos itens foram devolvidas ao estoque."
        if dados.estoque_devolvido
        else "O estoque não foi alterado, pois o pedido não estava pago."
    )
    motivo = (
        _linha_informacao("Motivo do cancelamento", dados.motivo_cancelamento)
        if dados.motivo_cancelamento
        else ""
    )
    conteudo = (
        '<div style="display:inline-block;margin-top:18px;padding:7px 12px;'
        'border-radius:20px;background-color:#10b981;color:#052e16;'
        'font-size:13px;font-weight:700;">Venda Cancelada</div>'
        f'<h1 style="margin:22px 0 10px;color:#ffffff;font-size:23px;">'
        f'Pedido #{dados.pedido_id}</h1>'
        '<p style="margin:0;color:#cbd5e1;line-height:1.7;">'
        f'<strong style="color:#ffffff;">Comprador:</strong> '
        f'{_escapar(dados.cliente_nome)}<br>'
        f'<strong style="color:#ffffff;">E-mail:</strong> '
        f'{_escapar(dados.cliente_email)}</p>'
        f"{_tabela_itens_cliente(dados)}"
        '<div style="margin-top:20px;padding:16px;background-color:#0b0f14;'
        'border:1px solid #232d38;border-radius:8px;">'
        '<div style="margin-bottom:8px;color:#cbd5e1;font-size:13px;'
        'font-weight:700;">Informações do cancelamento</div>'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="width:100%;border-collapse:collapse;">'
        f"{_linha_informacao('Data do cancelamento', dados.data_cancelamento)}"
        f"{motivo}"
        "</table>"
        '<p style="margin:16px 0 0;padding-top:14px;border-top:1px solid #232d38;'
        'color:#10b981;line-height:1.6;">'
        f"{_escapar(aviso_estoque)}</p>"
        '<p style="margin:14px 0 0;text-align:right;color:#cbd5e1;">'
        "Total do pedido: "
        f'<strong style="color:#10b981;font-size:20px;">'
        f"{_formatar_moeda(dados.total)}</strong></p></div>"
    )
    return _layout_email(conteudo)


def _enviar_email_smtp(
    settings: EmailSettings,
    email_from: str,
    destinatario: str,
    assunto: str,
    conteudo_html: str,
) -> None:
    if not settings.SMTP_HOST:
        raise EmailDeliveryError("SMTP_HOST não configurado.")

    mensagem = EmailMessage()
    mensagem["From"] = email_from
    mensagem["To"] = destinatario
    mensagem["Subject"] = assunto
    mensagem.set_content(_html_para_texto(conteudo_html))
    mensagem.add_alternative(conteudo_html, subtype="html")

    smtp_ssl = settings.SMTP_PORT == 465
    smtp_client = smtplib.SMTP_SSL if smtp_ssl else smtplib.SMTP
    with smtp_client(
        settings.SMTP_HOST,
        settings.SMTP_PORT,
        timeout=_REQUEST_TIMEOUT,
    ) as servidor:
        if not smtp_ssl and settings.SMTP_USE_TLS:
            servidor.starttls(context=ssl.create_default_context())
        if settings.SMTP_USERNAME:
            servidor.login(
                settings.SMTP_USERNAME,
                settings.SMTP_PASSWORD or "",
            )
        servidor.send_message(mensagem)


async def _enviar_email(
    settings: EmailSettings,
    destinatario: str,
    assunto: str,
    conteudo_html: str,
) -> None:
    brand = get_store_brand_settings()
    email_from = settings.EMAIL_FROM or (
        settings.SMTP_USERNAME
        if settings.SMTP_HOST and not settings.RESEND_API_KEY
        else None
    )
    if not email_from:
        email_from = f"{brand.STORE_NAME} <onboarding@resend.dev>"
    if settings.RESEND_API_KEY:
        try:
            async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
                resposta = await client.post(
                    _RESEND_URL,
                    headers={
                        "Authorization": f"Bearer {settings.RESEND_API_KEY}"
                    },
                    json={
                        "from": email_from,
                        "to": [destinatario],
                        "subject": assunto,
                        "html": conteudo_html,
                        "text": _html_para_texto(conteudo_html),
                    },
                )
            if resposta.status_code >= 400:
                raise EmailDeliveryError(
                    f"Resend retornou HTTP {resposta.status_code}: "
                    f"{resposta.text}"
                )
        except httpx.HTTPError as erro:
            raise EmailDeliveryError(
                "Falha de comunicação com o Resend."
            ) from erro
        logger.info(
            "E-mail enviado pelo Resend para %s, assunto=%s.",
            destinatario,
            assunto,
        )
        return

    if settings.SMTP_HOST:
        try:
            await asyncio.to_thread(
                _enviar_email_smtp,
                settings,
                email_from,
                destinatario,
                assunto,
                conteudo_html,
            )
        except (OSError, smtplib.SMTPException, ValueError) as erro:
            raise EmailDeliveryError(
                f"Falha ao enviar e-mail via SMTP ({settings.SMTP_HOST})."
            ) from erro
        logger.info(
            "E-mail enviado por SMTP para %s, assunto=%s.",
            destinatario,
            assunto,
        )
        return

    raise EmailDeliveryError(
        "Nenhum provedor configurado; defina RESEND_API_KEY ou SMTP_HOST."
    )


def _configuracao_email_para_notificacao(
    contexto: str,
) -> EmailSettings | None:
    try:
        settings = get_email_settings()
    except ValueError:
        logger.exception(
            "Configuração inválida de e-mail; notificação não enviada (%s).",
            contexto,
        )
        return None
    if not settings.RESEND_API_KEY and not settings.SMTP_HOST:
        logger.warning(
            "Nenhum provedor de e-mail configurado; defina RESEND_API_KEY "
            "ou SMTP_HOST. Notificação não enviada (%s).",
            contexto,
        )
        return None
    return settings


def _email_lojista(settings: EmailSettings, contexto: str) -> str | None:
    destinatario = settings.LOJISTA_EMAIL or settings.ADMIN_EMAIL
    if not destinatario:
        logger.warning(
            "Destinatário do lojista não configurado; defina LOJISTA_EMAIL "
            "ou ADMIN_EMAIL. Notificação não enviada (%s).",
            contexto,
        )
    return destinatario


async def _enviar_notificacoes(
    settings: EmailSettings,
    dados_pedido_id: int,
    destinatarios: list[tuple[str, str, str]],
    contexto: str,
    delay_entre_envios: float = 0,
) -> None:
    for indice, (destinatario, assunto, conteudo) in enumerate(destinatarios):
        if indice and delay_entre_envios and settings.RESEND_API_KEY:
            await asyncio.sleep(delay_entre_envios)
        try:
            await _enviar_email(settings, destinatario, assunto, conteudo)
        except Exception:
            logger.exception(
                "Falha no envio de e-mail (%s) do pedido %s para %s.",
                contexto,
                dados_pedido_id,
                destinatario,
            )


async def enviar_email_recuperacao_senha(
    destinatario: str,
    link_redefinicao: str,
) -> None:
    try:
        settings = get_email_settings()
    except ValueError as erro:
        raise EmailDeliveryError("SMTP_PORT inválida.") from erro
    if not settings.RESEND_API_KEY and not settings.SMTP_HOST:
        logger.warning(
            "Nenhum provedor de e-mail configurado; defina RESEND_API_KEY "
            "ou SMTP_HOST. E-mail de recuperação não enviado."
        )
        raise EmailDeliveryError(
            "Defina RESEND_API_KEY ou SMTP_HOST para enviar e-mails."
        )
    link = _escapar(link_redefinicao)
    conteudo = _layout_email(
        '<h1 style="color:#ffffff;">Redefinição de senha</h1>'
        '<p style="color:#cbd5e1;line-height:1.7;">'
        "Recebemos uma solicitação para redefinir a senha da sua conta. "
        "Use o link abaixo em até 15 minutos:</p>"
        f'<p><a href="{link}" style="display:inline-block;padding:12px 20px;'
        'background-color:#10b981;color:#052e16;border-radius:6px;'
        'font-weight:700;text-decoration:none;">Redefinir senha</a></p>'
        '<p style="color:#cbd5e1;">Se você não solicitou essa alteração, '
        "ignore este e-mail.</p>"
    )

    try:
        await _enviar_email(
            settings,
            destinatario,
            "Redefinição de senha - WM Imports",
            conteudo,
        )
    except Exception as erro:
        logger.exception(
            "Não foi possível enviar e-mail de recuperação para %s.",
            destinatario,
        )
        if isinstance(erro, EmailDeliveryError):
            raise
        raise EmailDeliveryError(
            "Falha ao enviar o e-mail de recuperação."
        ) from erro


async def enviar_notificacoes_pedido(dados: DadosPedidoEmail) -> None:
    settings = _configuracao_email_para_notificacao(
        f"pagamento confirmado, pedido {dados.pedido_id}"
    )
    if settings is None:
        return
    destinatario_lojista = _email_lojista(
        settings,
        f"pagamento confirmado, pedido {dados.pedido_id}",
    )
    destinatarios = [
        (
            dados.cliente_email,
            f"Pagamento confirmado - Pedido #{dados.pedido_id}",
            gerar_email_confirmacao_cliente(dados),
        )
    ]
    if destinatario_lojista:
        destinatarios.append(
            (
                destinatario_lojista,
                assunto_alerta_lojista(dados),
                gerar_email_alerta_lojista(dados),
            )
        )
    await _enviar_notificacoes(
        settings,
        dados.pedido_id,
        destinatarios,
        "pagamento confirmado",
    )


async def enviar_notificacoes_novo_pedido(dados: DadosPedidoEmail) -> None:
    contexto = f"novo pedido {dados.pedido_id}"
    settings = _configuracao_email_para_notificacao(contexto)
    if settings is None:
        return
    destinatario_lojista = _email_lojista(settings, contexto)
    destinatarios = [
        (
            dados.cliente_email,
            f"Pedido recebido - Pedido #{dados.pedido_id}",
            gerar_email_novo_pedido_cliente(dados),
        )
    ]
    if destinatario_lojista:
        destinatarios.append(
            (
                destinatario_lojista,
                f"Novo pedido recebido - Pedido #{dados.pedido_id}",
                gerar_email_novo_pedido_lojista(dados),
            )
        )
    await _enviar_notificacoes(
        settings,
        dados.pedido_id,
        destinatarios,
        "novo pedido",
    )


async def enviar_notificacao_status_pedido(
    dados: DadosStatusPedidoEmail,
) -> None:
    contexto = f"atualização de status, pedido {dados.pedido_id}"
    settings = _configuracao_email_para_notificacao(contexto)
    if settings is None:
        return
    destinatario_lojista = _email_lojista(settings, contexto)
    status_texto = {
        "enviado": "enviado",
        "entregue": "entregue",
    }.get(dados.status_entrega, dados.status_entrega)
    destinatarios = [
        (
            dados.cliente_email,
            f"Pedido #{dados.pedido_id} {status_texto} - WM Imports",
            gerar_email_status_pedido(dados),
        )
    ]
    if destinatario_lojista:
        destinatarios.append(
            (
                destinatario_lojista,
                f"Pedido #{dados.pedido_id} atualizado - WM Imports",
                gerar_email_status_pedido(dados, para_lojista=True),
            )
        )
    await _enviar_notificacoes(
        settings,
        dados.pedido_id,
        destinatarios,
        "atualização de status",
    )


async def enviar_notificacoes_cancelamento(
    dados: DadosPedidoCancelamentoEmail,
) -> None:
    contexto = f"cancelamento, pedido {dados.pedido_id}"
    settings = _configuracao_email_para_notificacao(contexto)
    if settings is None:
        return
    destinatario_lojista = _email_lojista(settings, contexto)
    destinatarios = [
        (
            dados.cliente_email,
            assunto_cancelamento_cliente(dados),
            gerar_email_cancelamento_cliente(dados),
        )
    ]
    if destinatario_lojista:
        destinatarios.append(
            (
                destinatario_lojista,
                assunto_cancelamento_lojista(dados),
                gerar_email_cancelamento_lojista(dados),
            )
        )
    await _enviar_notificacoes(
        settings,
        dados.pedido_id,
        destinatarios,
        "cancelamento",
        delay_entre_envios=0.6,
    )
