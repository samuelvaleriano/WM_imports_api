from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session, selectinload

from app.core.security import get_current_user
from app.db.database import get_db
from app.db.models import Pedido, Usuario
from app.services.order_serialization import (
    serializar_itens_pedidos,
    status_financeiro_publico,
)

router = APIRouter(prefix="/pedidos", tags=["Pedidos"])


@router.get("/meus")
def listar_pedidos_do_usuario(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    pedidos = (
        db.query(Pedido)
        .options(selectinload(Pedido.itens))
        .filter(Pedido.usuario_id == current_user.id)
        .order_by(Pedido.criado_em.desc(), Pedido.id.desc())
        .all()
    )
    itens_por_pedido = serializar_itens_pedidos(pedidos, db)
    pedidos_serializados = [
        {
            "id": pedido.id,
            "status": status_financeiro_publico(pedido.status_pagamento),
            "status_entrega": pedido.status_entrega,
            "total": pedido.total,
            "valor_frete": pedido.valor_frete,
            "modalidade_frete": pedido.modalidade_frete,
            "prazo_entrega_dias": pedido.prazo_entrega_dias,
            "endereco_entrega": pedido.endereco_entrega,
            "created_at": pedido.criado_em,
            "data_pagamento": pedido.data_pagamento,
            "data_limite_entrega": pedido.data_limite_entrega,
            "data_envio": pedido.data_envio,
            "data_entrega": pedido.data_entrega,
            "motivo_cancelamento": pedido.motivo_cancelamento,
            "itens": itens_por_pedido[pedido.id],
        }
        for pedido in pedidos
    ]

    contadores = {
        "a_pagar": sum(
            pedido["status"] == "pendente" for pedido in pedidos_serializados
        ),
        "preparando": sum(
            pedido["status"] == "pago"
            and pedido["status_entrega"] == "aguardando_envio"
            for pedido in pedidos_serializados
        ),
        "a_caminho": sum(
            pedido["status"] == "pago"
            and pedido["status_entrega"] == "enviado"
            for pedido in pedidos_serializados
        ),
        "entregues": sum(
            pedido["status"] == "pago"
            and pedido["status_entrega"] == "entregue"
            for pedido in pedidos_serializados
        ),
        "cancelados": sum(
            pedido["status"] == "cancelado" for pedido in pedidos_serializados
        ),
    }
    return {"contadores": contadores, "pedidos": pedidos_serializados}
