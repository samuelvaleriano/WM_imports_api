from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import Produto, VariacaoProduto


def sincronizar_estoque_produto(
    db: Session,
    produto_id: int,
) -> Produto | None:
    produto = (
        db.query(Produto)
        .filter(Produto.id == produto_id)
        .with_for_update()
        .first()
    )
    if produto is None:
        return None

    db.flush()
    estoque_total = (
        db.query(func.coalesce(func.sum(VariacaoProduto.estoque), 0))
        .filter(VariacaoProduto.produto_id == produto_id)
        .scalar()
    )
    produto.estoque = int(estoque_total or 0)

    if produto.estoque <= 0 and produto.ativo:
        produto.ativo = False
        produto.inativo_por_estoque = True
    elif produto.estoque > 0 and produto.inativo_por_estoque:
        produto.ativo = True
        produto.inativo_por_estoque = False

    return produto
