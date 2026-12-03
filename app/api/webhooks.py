import hashlib
import hmac
import json
import logging
import os
from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.v1.pagamentos import (
    _baixar_estoque,
    _marcar_pedido_pago,
    _preparar_notificacao_pedido,
)
from app.db.database import get_db
from app.db.models import Pedido
from app.services.email_service import DadosPedidoEmail, enviar_notificacoes_pedido
from app.services.payment_service import (
    MercadoPagoAPIError,
    MercadoPagoConfigurationError,
    consultar_order,
    consultar_pagamento_legado,
)

logger = logging.getLogger(__name__)
router = APIRouter()


def _id_para_assinatura(data_id: str) -> str:
    return data_id.lower() if data_id.isalnum() else data_id


def _validar_assinatura(
    signature: Optional[str],
    request_id: Optional[str],
    data_id: str,
) -> None:
    secret = os.getenv("MP_WEBHOOK_SECRET", "").strip()
    if not secret:
        logger.warning(
            "MP_WEBHOOK_SECRET não está configurado; o evento será validado "
            "consultando o recurso diretamente no Mercado Pago."
        )
        return
    if not signature or not request_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Assinatura do webhook ausente ou inválida.",
        )

    fields = {}
    for field in signature.split(","):
        key, separator, value = field.strip().partition("=")
        if not separator or key in fields:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Assinatura do webhook ausente ou inválida.",
            )
        fields[key] = value
    timestamp = fields.get("ts")
    received_signature = fields.get("v1")
    if not timestamp or not received_signature:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Assinatura do webhook ausente ou inválida.",
        )

    manifest = (
        f"id:{_id_para_assinatura(data_id)};"
        f"request-id:{request_id};"
        f"ts:{timestamp};"
    )
    expected_signature = hmac.new(
        secret.encode("utf-8"),
        manifest.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected_signature, received_signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Assinatura do webhook ausente ou inválida.",
        )


def _obter_referencia_pedido(recurso: Dict[str, Any]) -> Optional[int]:
    external_reference = recurso.get("external_reference")
    if external_reference is None:
        return None
    try:
        return int(external_reference)
    except (TypeError, ValueError):
        return None


def _localizar_pedido(
    db: Session,
    tipo: str,
    data_id: str,
    recurso: Dict[str, Any],
) -> Optional[Pedido]:
    if tipo == "order":
        pedido = (
            db.query(Pedido)
            .filter(Pedido.mp_payment_id == data_id)
            .with_for_update()
            .first()
        )
        if pedido is not None:
            return pedido

    if tipo == "payment":
        pedido = (
            db.query(Pedido)
            .filter(Pedido.mp_transaction_id == data_id)
            .with_for_update()
            .first()
        )
        if pedido is not None:
            return pedido

    referencia = _obter_referencia_pedido(recurso)
    if referencia is not None:
        pedido = (
            db.query(Pedido)
            .filter(Pedido.id == referencia)
            .with_for_update()
            .first()
        )
        if pedido is None:
            return None
        if tipo == "order" and pedido.mp_payment_id not in {None, data_id}:
            return None
        if tipo == "payment" and pedido.mp_transaction_id not in {None, data_id}:
            return None
        return pedido
    return None


def _status_local(tipo: str, status_mp: Any) -> Optional[str]:
    if tipo == "order":
        return {
            "processed": "approved",
            "failed": "rejected",
            "expired": "rejected",
            "canceled": "cancelled",
            "cancelled": "cancelled",
            "refunded": "cancelled",
        }.get(status_mp)
    return {
        "approved": "approved",
        "rejected": "rejected",
        "cancelled": "cancelled",
        "canceled": "cancelled",
    }.get(status_mp)


def _processar_notificacao(
    tipo: str,
    data_id: str,
    db: Session,
) -> Tuple[bool, bool, Optional[DadosPedidoEmail]]:
    recurso = (
        consultar_order(data_id)
        if tipo == "order"
        else consultar_pagamento_legado(data_id)
    )
    pedido = _localizar_pedido(db, tipo, data_id, recurso)
    if pedido is None:
        logger.warning(
            "Webhook Mercado Pago sem pedido local correspondente: tipo=%s id=%s",
            tipo,
            data_id,
        )
        return False, False, None

    novo_status = _status_local(tipo, recurso.get("status"))
    if novo_status is None:
        return True, False, None

    if tipo == "payment":
        pedido.mp_transaction_id = str(recurso.get("id") or data_id)
    else:
        payments = (recurso.get("transactions") or {}).get("payments") or []
        if payments and isinstance(payments[0], dict) and payments[0].get("id"):
            pedido.mp_transaction_id = str(payments[0]["id"])

    if pedido.status_pagamento == "approved":
        if novo_status != "cancelled":
            pagamento_atualizado = _marcar_pedido_pago(pedido)
            dados_email = _preparar_notificacao_pedido(pedido, db)
            if dados_email is not None or pagamento_atualizado:
                db.commit()
            return (
                True,
                dados_email is not None or pagamento_atualizado,
                dados_email,
            )
    elif pedido.status_pagamento == novo_status:
        return True, False, None

    pedido.status_pagamento = novo_status

    if novo_status == "approved":
        _marcar_pedido_pago(pedido)
        _baixar_estoque(pedido, db)
    dados_email = _preparar_notificacao_pedido(pedido, db)
    db.commit()
    logger.info(
        "Pedido atualizado por webhook Mercado Pago: pedido_id=%s tipo=%s status=%s",
        pedido.id,
        tipo,
        novo_status,
    )
    return True, True, dados_email


def _recurso_nao_encontrado(erro: MercadoPagoAPIError) -> bool:
    mensagem = str(erro).casefold()
    return erro.status_code == 404 or any(
        trecho in mensagem
        for trecho in ("not found", "not_found", "não encontrado", "no encontrado")
    )


@router.post("/api/webhooks/mercadopago")
async def receber_webhook_mercadopago(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    try:
        body_data = await request.json()
    except (json.JSONDecodeError, ValueError):
        body_data = {}
    if not isinstance(body_data, dict):
        body_data = {}

    body_resource = body_data.get("data")
    if not isinstance(body_resource, dict):
        body_resource = {}
    data_id = request.query_params.get("data.id") or body_resource.get("id")
    if not isinstance(data_id, (str, int)) or not str(data_id).strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O webhook não contém data.id.",
        )
    data_id = str(data_id).strip()

    tipo = (
        request.query_params.get("type")
        or request.query_params.get("topic")
        or body_data.get("type")
        or ""
    ).strip().lower()
    if tipo == "orders":
        tipo = "order"
    if tipo == "payment" and data_id == "111225":
        logger.info(
            "Evento de teste do Mercado Pago ignorado: tipo=%s id=%s",
            tipo,
            data_id,
        )
        return {"status": "ignored_test_event"}

    _validar_assinatura(
        request.headers.get("x-signature"),
        request.headers.get("x-request-id"),
        data_id,
    )
    if tipo not in {"order", "payment"}:
        return {"received": True, "ignored": True}

    try:
        encontrado, atualizado, dados_email = _processar_notificacao(
            tipo, data_id, db
        )
    except MercadoPagoConfigurationError as erro:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(erro),
        ) from erro
    except MercadoPagoAPIError as erro:
        if _recurso_nao_encontrado(erro):
            logger.info(
                "Evento de teste ou recurso inexistente do Mercado Pago "
                "ignorado: tipo=%s id=%s",
                tipo,
                data_id,
            )
            return {"status": "ignored_test_event"}
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(erro),
        ) from erro

    if dados_email is not None:
        background_tasks.add_task(enviar_notificacoes_pedido, dados_email)

    return {
        "received": True,
        "matched": encontrado,
        "updated": atualizado,
    }
