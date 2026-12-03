from sqlalchemy.orm import Session

from app.db.models import Pedido, Produto


def status_financeiro_publico(status_pagamento: str) -> str:
    if status_pagamento == "approved":
        return "pago"
    if status_pagamento in {"pending", "in_process", "created"}:
        return "pendente"
    return "cancelado"


def serializar_itens_pedidos(
    pedidos: list[Pedido],
    db: Session,
) -> dict[int, list[dict]]:
    produtos_ids = {
        item.produto_id for pedido in pedidos for item in pedido.itens
    }
    produtos = (
        {
            produto.id: produto
            for produto in db.query(Produto).filter(Produto.id.in_(produtos_ids)).all()
        }
        if produtos_ids
        else {}
    )
    return {
        pedido.id: [
            {
                "produto_id": item.produto_id,
                "nome": item.produto_nome,
                "tamanho": item.tamanho,
                "quantidade": item.quantidade,
                "preco_unitario": item.preco_unitario,
                "imagem_url": (
                    produtos[item.produto_id].imagem_url
                    or produtos[item.produto_id].imagem_capa
                    if item.produto_id in produtos
                    else None
                ),
            }
            for item in pedido.itens
        ]
        for pedido in pedidos
    }
