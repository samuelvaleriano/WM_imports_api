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


def _normalizar_imagem_url(imagem_url: Optional[str]) -> Optional[str]:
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

    base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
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
    imagem_url = _normalizar_imagem_url(item.imagem_url)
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


def _linhas_itens_cliente(dados: DadosPedidoEmail) -> str:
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


def _tabela_itens_cliente(dados: DadosPedidoEmail) -> str:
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
    endereco = dados.endereco_entrega or "Endereço de entrega não informado."
    transacao = dados.mp_transaction_id or "Não informado"
    conteudo = (
        '<div style="display:inline-block;margin-top:18px;padding:7px 12px;'
        'border-radius:20px;background-color:#064E3B;color:#6EE7B7;'
        'font-size:13px;font-weight:700;">Nova Venda Realizada</div>'
        f'<h1 style="margin:22px 0 10px;color:#FFFFFF;font-size:23px;">'
        f'Pedido #{dados.pedido_id}</h1>'
        '<p style="margin:0;color:#D1D5DB;line-height:1.7;">'
        f'<strong style="color:#FFFFFF;">Comprador:</strong> '
        f'{_escapar(dados.cliente_nome)}<br>'
        f'<strong style="color:#FFFFFF;">E-mail:</strong> '
        f'{_escapar(dados.cliente_email)}</p>'
        f"{_tabela_itens(dados)}"
        '<div style="margin-top:18px;padding:16px;background-color:#0B0F17;'
        'border:1px solid #1F2937;border-radius:8px;">'
        '<div style="margin-bottom:8px;color:#9CA3AF;font-size:13px;">'
        "Endereço de entrega ou retirada</div>"
        f'<div style="color:#F9FAFB;line-height:1.5;">{_escapar(endereco)}</div>'
        f'<div style="margin-top:14px;color:#D1D5DB;font-size:13px;">'
        f"Transação Mercado Pago: {_escapar(transacao)}</div>"
        "</div>"
        '<p style="margin:22px 0 0;text-align:right;color:#D1D5DB;">'
        f"Total pago: <strong style=\"color:#10B981;font-size:20px;\">"
        f"{_formatar_moeda(dados.total)}</strong></p>"
    )
    return _layout_email(conteudo)


def assunto_alerta_lojista(dados: DadosPedidoEmail) -> str:
    return (
        f"Nova Venda Realizada - Pedido #{dados.pedido_id} "
        f"({_formatar_moeda(dados.total)})"
    )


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
