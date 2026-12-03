import asyncio
import html
import ipaddress
import logging
import os
from dataclasses import dataclass
from typing import Optional, Tuple
from urllib.parse import urljoin, urlsplit

import httpx


logger = logging.getLogger("uvicorn.error")
_RESEND_URL = "https://api.resend.com/emails"
_DEFAULT_EMAIL_FROM = "WM Imports <onboarding@resend.dev>"
_REQUEST_TIMEOUT = 5.0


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


def _escapar(valor: object) -> str:
    return html.escape(str(valor), quote=True)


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
            f'<td style="padding:12px;border-bottom:1px solid #1F2937;color:#F9FAFB;">{nome}</td>'
            f'<td style="padding:12px;border-bottom:1px solid #1F2937;color:#D1D5DB;">{tamanho}</td>'
            f'<td style="padding:12px;border-bottom:1px solid #1F2937;color:#D1D5DB;text-align:center;">{quantidade}</td>'
            f'<td style="padding:12px;border-bottom:1px solid #1F2937;color:#D1D5DB;text-align:right;">{unitario}</td>'
            f'<td style="padding:12px;border-bottom:1px solid #1F2937;color:#F9FAFB;text-align:right;">{subtotal}</td>'
            "</tr>"
        )
    return "".join(linhas)


def _tabela_itens(dados: DadosPedidoEmail) -> str:
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'style="width:100%;border-collapse:collapse;margin:16px 0;">'
        "<thead><tr>"
        '<th style="padding:10px 12px;color:#9CA3AF;text-align:left;border-bottom:1px solid #1F2937;">Item</th>'
        '<th style="padding:10px 12px;color:#9CA3AF;text-align:left;border-bottom:1px solid #1F2937;">Tamanho</th>'
        '<th style="padding:10px 12px;color:#9CA3AF;text-align:center;border-bottom:1px solid #1F2937;">Qtd.</th>'
        '<th style="padding:10px 12px;color:#9CA3AF;text-align:right;border-bottom:1px solid #1F2937;">Unitário</th>'
        '<th style="padding:10px 12px;color:#9CA3AF;text-align:right;border-bottom:1px solid #1F2937;">Subtotal</th>'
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
            'object-fit:cover;border-radius:8px;border:1px solid #1F2937;">'
        )
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" width="72" '
        'height="72" style="width:72px;height:72px;background-color:#0B0F17;'
        'border:1px solid #1F2937;border-radius:8px;">'
        '<tr><td align="center" valign="middle" style="color:#10B981;'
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
            'border-bottom:1px solid #1F2937;">'
            f"{_miniatura_item(item)}</td>"
            '<td valign="top" style="padding:12px 0;border-bottom:1px solid #1F2937;">'
            '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
            'style="width:100%;border-collapse:collapse;">'
            f'<tr><td colspan="2" style="padding:0 0 7px;color:#F9FAFB;'
            f'font-size:15px;font-weight:700;">{nome}</td></tr>'
            f'<tr><td colspan="2" style="padding:0 0 7px;color:#D1D5DB;'
            f'font-size:13px;">Tamanho: {tamanho} &nbsp;|&nbsp; Quantidade: {quantidade}</td></tr>'
            f'<tr><td style="padding:0;color:#9CA3AF;font-size:12px;">'
            f'Unitário: {_formatar_moeda(item.preco_unitario)}</td>'
            f'<td align="right" style="padding:0;color:#10B981;font-size:13px;'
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
        '<tr><td valign="top" style="padding:8px 10px 8px 0;color:#9CA3AF;'
        'font-size:13px;">'
        f"{_escapar(rotulo)}</td>"
        '<td valign="top" style="padding:8px 0;color:#F9FAFB;font-size:13px;'
        'line-height:1.5;">'
        f"{_escapar(valor)}</td></tr>"
    )


def _layout_email(conteudo: str) -> str:
    return (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "</head>"
        '<body style="margin:0;padding:24px 12px;background-color:#0B0F17;'
        'font-family:Arial,Helvetica,sans-serif;color:#F9FAFB;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:680px;margin:0 auto;background-color:#111827;'
        'border:1px solid #1F2937;border-radius:12px;">'
        '<tr><td style="padding:28px 24px;">'
        '<div style="font-size:21px;font-weight:700;letter-spacing:1px;color:#FFFFFF;">'
        "WM_IMPORTS</div>"
        f"{conteudo}"
        '<p style="margin:28px 0 0;color:#9CA3AF;font-size:13px;">'
        "Equipe WM Imports</p>"
        "</td></tr></table></body></html>"
    )


def _layout_email_tabelar(conteudo: str) -> str:
    return (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "</head>"
        '<body style="margin:0;padding:24px 12px;background-color:#0B0F17;'
        'font-family:Arial,Helvetica,sans-serif;color:#F9FAFB;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'width="100%" style="width:100%;max-width:680px;margin:0 auto;'
        'background-color:#111827;border:1px solid #1F2937;border-radius:12px;">'
        '<tr><td style="padding:24px;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'width="100%" style="width:100%;border-collapse:collapse;">'
        '<tr><td style="padding:0 0 18px;color:#FFFFFF;font-size:21px;'
        'font-weight:700;letter-spacing:1px;">WM_IMPORTS</td></tr>'
        f"{conteudo}"
        '<tr><td style="padding:24px 0 0;color:#9CA3AF;font-size:13px;">'
        "Equipe WM Imports</td></tr>"
        "</table></td></tr></table></body></html>"
    )


def _secao_email_lojista(titulo: str, conteudo: str) -> str:
    return (
        '<tr><td style="padding:10px 0;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'width="100%" style="width:100%;background-color:#0B0F17;'
        'border:1px solid #1F2937;border-radius:8px;">'
        f'<tr><td style="padding:14px 16px 8px;color:#10B981;'
        f'font-size:14px;font-weight:700;">{_escapar(titulo)}</td></tr>'
        f'<tr><td style="padding:4px 16px 14px;">{conteudo}</td></tr>'
        "</table></td></tr>"
    )


def gerar_email_confirmacao_cliente(dados: DadosPedidoEmail) -> str:
    endereco = dados.endereco_entrega or "Retirada na loja"
    transacao = dados.mp_transaction_id or "Não informado"
    conteudo = (
        '<div style="display:inline-block;margin-top:18px;padding:7px 12px;'
        'border-radius:20px;background-color:#064E3B;color:#6EE7B7;'
        'font-size:13px;font-weight:700;">Pagamento Confirmado</div>'
        f'<h1 style="margin:22px 0 10px;color:#FFFFFF;font-size:23px;">'
        f'Olá, {_escapar(dados.cliente_nome)}!</h1>'
        f'<p style="margin:0;color:#D1D5DB;line-height:1.6;">'
        f'Seu pedido <strong style="color:#FFFFFF;">#{dados.pedido_id}</strong> '
        "foi confirmado. Confira os detalhes:</p>"
        f"{_tabela_itens_cliente(dados)}"
        '<div style="margin-top:20px;padding:16px;background-color:#0B0F17;'
        'border:1px solid #1F2937;border-radius:8px;">'
        '<div style="margin-bottom:8px;color:#9CA3AF;font-size:13px;'
        'font-weight:700;">Informações da compra</div>'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="width:100%;border-collapse:collapse;">'
        f"{_linha_informacao('Pedido', f'#{dados.pedido_id}')}"
        f"{_linha_informacao('Data/Hora', dados.data_hora_compra)}"
        f"{_linha_informacao('Forma de pagamento', dados.metodo_pagamento)}"
        f"{_linha_informacao('Código da transação', transacao)}"
        f"{_linha_informacao('Endereço de entrega', endereco)}"
        "</table>"
        '<p style="margin:16px 0 0;padding-top:14px;border-top:1px solid #1F2937;'
        'text-align:right;color:#D1D5DB;">Total pago: '
        f'<strong style="color:#10B981;font-size:20px;">'
        f"{_formatar_moeda(dados.total)}</strong></p></div>"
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
        '<tr><td style="padding:8px 0;color:#9CA3AF;font-size:13px;">'
        "Endereço completo de entrega</td></tr>"
        f'<tr><td style="padding:12px;background-color:#111827;'
        'border:1px solid #1F2937;border-radius:6px;color:#FFFFFF;'
        f'font-size:15px;line-height:1.5;">{_escapar(endereco)}</td></tr>'
        "</table>"
    )
    prazo_html = (
        '<tr><td valign="top" style="padding:8px 10px 8px 0;color:#9CA3AF;'
        'font-size:13px;">Data Limite de Entrega</td>'
        '<td valign="top" style="padding:8px 0;color:#F59E0B;'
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
        '<tr><td style="padding:7px 12px;background-color:#064E3B;'
        'border-radius:20px;color:#6EE7B7;font-size:12px;font-weight:700;">'
        "NOVA VENDA • AGUARDANDO ENVIO</td></tr></table></td></tr>"
        f'<tr><td style="padding:0 0 4px;color:#FFFFFF;font-size:24px;'
        f'font-weight:700;">Pedido #{dados.pedido_id}</td></tr>'
        f'<tr><td style="padding:0 0 14px;color:#9CA3AF;font-size:13px;">'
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
            '<tr><td style="padding:14px 0 0;border-top:1px solid #1F2937;'
            'color:#D1D5DB;font-size:14px;">Total Pago</td>'
            f'<td align="right" style="padding:14px 0 0;border-top:1px solid #1F2937;'
            f'color:#10B981;font-size:20px;font-weight:700;">'
            f'{_formatar_moeda(dados.total)}</td></tr></table>',
        )
    )
    return _layout_email_tabelar(conteudo)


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
        'border-radius:20px;background-color:#7F1D1D;color:#FECACA;'
        'font-size:13px;font-weight:700;">Pedido Cancelado</div>'
        f'<h1 style="margin:22px 0 10px;color:#FFFFFF;font-size:23px;">'
        f'Olá, {_escapar(dados.cliente_nome)}!</h1>'
        '<p style="margin:0;color:#D1D5DB;line-height:1.6;">'
        f'Seu pedido <strong style="color:#FFFFFF;">#{dados.pedido_id}</strong> '
        "foi cancelado.</p>"
        f"{_tabela_itens_cliente(dados)}"
        '<div style="margin-top:20px;padding:16px;background-color:#0B0F17;'
        'border:1px solid #1F2937;border-radius:8px;">'
        '<div style="margin-bottom:8px;color:#9CA3AF;font-size:13px;'
        'font-weight:700;">Informações do cancelamento</div>'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="width:100%;border-collapse:collapse;">'
        f"{_linha_informacao('Pedido', f'#{dados.pedido_id}')}"
        f"{_linha_informacao('Data do cancelamento', dados.data_cancelamento)}"
        f"{motivo}"
        "</table>"
        '<p style="margin:16px 0 0;padding-top:14px;border-top:1px solid #1F2937;'
        'color:#FECACA;line-height:1.6;">'
        f"{_escapar(aviso_estorno)}</p>"
        '<p style="margin:14px 0 0;text-align:right;color:#D1D5DB;">'
        "Total do pedido: "
        f'<strong style="color:#FCA5A5;font-size:20px;">'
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
        'border-radius:20px;background-color:#7F1D1D;color:#FECACA;'
        'font-size:13px;font-weight:700;">Venda Cancelada</div>'
        f'<h1 style="margin:22px 0 10px;color:#FFFFFF;font-size:23px;">'
        f'Pedido #{dados.pedido_id}</h1>'
        '<p style="margin:0;color:#D1D5DB;line-height:1.7;">'
        f'<strong style="color:#FFFFFF;">Comprador:</strong> '
        f'{_escapar(dados.cliente_nome)}<br>'
        f'<strong style="color:#FFFFFF;">E-mail:</strong> '
        f'{_escapar(dados.cliente_email)}</p>'
        f"{_tabela_itens_cliente(dados)}"
        '<div style="margin-top:20px;padding:16px;background-color:#0B0F17;'
        'border:1px solid #1F2937;border-radius:8px;">'
        '<div style="margin-bottom:8px;color:#9CA3AF;font-size:13px;'
        'font-weight:700;">Informações do cancelamento</div>'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="width:100%;border-collapse:collapse;">'
        f"{_linha_informacao('Data do cancelamento', dados.data_cancelamento)}"
        f"{motivo}"
        "</table>"
        '<p style="margin:16px 0 0;padding-top:14px;border-top:1px solid #1F2937;'
        'color:#FCA5A5;line-height:1.6;">'
        f"{_escapar(aviso_estoque)}</p>"
        '<p style="margin:14px 0 0;text-align:right;color:#D1D5DB;">'
        "Total do pedido: "
        f'<strong style="color:#FCA5A5;font-size:20px;">'
        f"{_formatar_moeda(dados.total)}</strong></p></div>"
    )
    return _layout_email(conteudo)


async def _enviar_email(
    client: httpx.AsyncClient,
    api_key: str,
    email_from: str,
    destinatario: str,
    assunto: str,
    conteudo_html: str,
) -> None:
    logger.info(
        "Iniciando envio de e-mail Resend para destinatário %s, assunto=%s.",
        destinatario,
        assunto,
    )
    try:
        resposta = await client.post(
            _RESEND_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "from": email_from,
                "to": [destinatario],
                "subject": assunto,
                "html": conteudo_html,
            },
        )
        if resposta.status_code >= 400:
            logger.error(
                "Resend falhou para %s: status_code=%s response=%s",
                destinatario,
                resposta.status_code,
                resposta.text,
            )
            return
        logger.info(
            "Resend respondeu status_code=%s para %s.",
            resposta.status_code,
            destinatario,
        )
    except httpx.HTTPError as erro:
        logger.error(
            "Erro HTTP ao enviar e-mail para %s: %s",
            destinatario,
            erro,
            exc_info=True,
        )
    except Exception:
        logger.error(
            "Falha inesperada ao enviar e-mail para %s.",
            destinatario,
            exc_info=True,
        )


async def enviar_email_recuperacao_senha(
    destinatario: str,
    link_redefinicao: str,
) -> None:
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    if not api_key:
        raise EmailDeliveryError("RESEND_API_KEY não configurada.")

    email_from = os.getenv("EMAIL_FROM", _DEFAULT_EMAIL_FROM).strip()
    if not email_from:
        email_from = _DEFAULT_EMAIL_FROM
    link = _escapar(link_redefinicao)
    conteudo = _layout_email(
        '<h1 style="color:#FFFFFF;">Redefinição de senha</h1>'
        '<p style="color:#D1D5DB;line-height:1.7;">'
        "Recebemos uma solicitação para redefinir a senha da sua conta. "
        "Use o link abaixo em até 15 minutos:</p>"
        f'<p><a href="{link}" style="color:#10B981;">Redefinir senha</a></p>'
        '<p style="color:#9CA3AF;">Se você não solicitou essa alteração, '
        "ignore este e-mail.</p>"
    )

    try:
        async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
            resposta = await client.post(
                _RESEND_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "from": email_from,
                    "to": [destinatario],
                    "subject": "Redefinição de senha - WM Imports",
                    "html": conteudo,
                },
            )
            resposta.raise_for_status()
    except httpx.HTTPError as erro:
        logger.error(
            "Não foi possível enviar e-mail de recuperação para %s.",
            destinatario,
            exc_info=True,
        )
        raise EmailDeliveryError(
            "Falha ao enviar o e-mail de recuperação."
        ) from erro


async def enviar_notificacoes_pedido(dados: DadosPedidoEmail) -> None:
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    if not api_key:
        logger.warning(
            "RESEND_API_KEY não configurada; e-mails do pedido %s não foram enviados.",
            dados.pedido_id,
        )
        return

    email_from = os.getenv("EMAIL_FROM", _DEFAULT_EMAIL_FROM).strip()
    if not email_from:
        email_from = _DEFAULT_EMAIL_FROM

    destinatarios = [
        (
            dados.cliente_email,
            f"Pagamento confirmado - Pedido #{dados.pedido_id}",
            gerar_email_confirmacao_cliente(dados),
        )
    ]
    email_lojista = os.getenv("LOJISTA_EMAIL", "").strip()
    if email_lojista:
        destinatarios.append(
            (
                email_lojista,
                assunto_alerta_lojista(dados),
                gerar_email_alerta_lojista(dados),
            )
        )
    else:
        logger.warning(
            "LOJISTA_EMAIL não configurado; alerta da venda do pedido %s não foi enviado.",
            dados.pedido_id,
        )

    try:
        async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
            await asyncio.gather(
                *(
                    _enviar_email(client, api_key, email_from, destinatario, assunto, conteudo)
                    for destinatario, assunto, conteudo in destinatarios
                )
            )
    except httpx.HTTPError:
        logger.exception(
            "Falha ao inicializar o cliente Resend para o pedido %s.",
            dados.pedido_id,
        )
    except Exception:
        logger.exception(
            "Falha inesperada ao processar e-mails do pedido %s.",
            dados.pedido_id,
        )


async def enviar_notificacoes_cancelamento(
    dados: DadosPedidoCancelamentoEmail,
) -> None:
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    if not api_key:
        logger.warning(
            "RESEND_API_KEY não configurada; e-mails de cancelamento do pedido "
            "%s não foram enviados.",
            dados.pedido_id,
        )
        return

    email_from = os.getenv("EMAIL_FROM", _DEFAULT_EMAIL_FROM).strip()
    if not email_from:
        email_from = _DEFAULT_EMAIL_FROM
    email_lojista = os.getenv("LOJISTA_EMAIL", "").strip()
    if not email_lojista:
        logger.warning(
            "LOJISTA_EMAIL não configurado; aviso de cancelamento do pedido %s "
            "não foi enviado ao lojista.",
            dados.pedido_id,
        )

    try:
        async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
            await _enviar_email(
                client,
                api_key,
                email_from,
                dados.cliente_email,
                assunto_cancelamento_cliente(dados),
                gerar_email_cancelamento_cliente(dados),
            )
            if email_lojista:
                await asyncio.sleep(0.6)
                await _enviar_email(
                    client,
                    api_key,
                    email_from,
                    email_lojista,
                    assunto_cancelamento_lojista(dados),
                    gerar_email_cancelamento_lojista(dados),
                )
    except httpx.HTTPError:
        logger.exception(
            "Falha ao inicializar o cliente Resend para o cancelamento do "
            "pedido %s.",
            dados.pedido_id,
        )
    except Exception:
        logger.exception(
            "Falha inesperada ao processar e-mails de cancelamento do pedido %s.",
            dados.pedido_id,
        )
