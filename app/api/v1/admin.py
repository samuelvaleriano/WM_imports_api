import os
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from sqlalchemy import String, cast, extract, func, or_
from sqlalchemy.orm import Session, selectinload

from app.core.security import hash_password, require_admin
from app.db.database import get_db
from app.db.models import (
    Categoria,
    HeroBanner,
    Pedido,
    Produto,
    Subcategoria,
    Time,
    Usuario,
    VariacaoProduto,
)
from app.schemas.admin import (
    AtualizarBanners,
    HeroBannerResponse,
    PedidoCancelamentoRequest,
    PedidoAdminResponse,
    PedidoStatusEntregaUpdate,
)
from app.schemas.usuario import UsuarioCreate, UsuarioResponse
from app.services.email_service import (
    DadosPedidoCancelamentoEmail,
    ItemEmail,
    enviar_notificacoes_cancelamento,
)
from app.services.inventory_service import sincronizar_estoque_produto

router = APIRouter(
    prefix="/admin",
    tags=["Administração"],
)

MAX_IMAGE_SIZE = 5 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/png": ".png", "image/webp": ".webp"}
MESES_ABREVIADOS = (
    "Jan",
    "Fev",
    "Mar",
    "Abr",
    "Mai",
    "Jun",
    "Jul",
    "Ago",
    "Set",
    "Out",
    "Nov",
    "Dez",
)


def _status_financeiro_publico(status_pagamento: str) -> str:
    if status_pagamento == "approved":
        return "pago"
    if status_pagamento in {"pending", "in_process", "created"}:
        return "pendente"
    return "cancelado"


def _limite_mes(ano: int, mes: int) -> tuple[datetime, datetime]:
    inicio = datetime(ano, mes, 1, tzinfo=timezone.utc)
    if mes == 12:
        fim = datetime(ano + 1, 1, 1, tzinfo=timezone.utc)
    else:
        fim = datetime(ano, mes + 1, 1, tzinfo=timezone.utc)
    return inicio, fim


def _serializar_pedidos(
    pedidos: list[Pedido],
    db: Session,
) -> list[dict]:
    usuario_ids = {pedido.usuario_id for pedido in pedidos}
    produto_ids = {
        item.produto_id for pedido in pedidos for item in pedido.itens
    }
    usuarios = {
        usuario.id: usuario
        for usuario in db.query(Usuario).filter(Usuario.id.in_(usuario_ids)).all()
    }
    produtos = {
        produto.id: produto
        for produto in db.query(Produto).filter(Produto.id.in_(produto_ids)).all()
    }

    resultado = []
    for pedido in pedidos:
        cliente = usuarios[pedido.usuario_id]
        resultado.append(
            {
                "id": pedido.id,
                "status": _status_financeiro_publico(pedido.status_pagamento),
                "status_entrega": pedido.status_entrega,
                "total": pedido.total,
                "valor_frete": pedido.valor_frete,
                "endereco_entrega": pedido.endereco_entrega,
                "modalidade_frete": pedido.modalidade_frete,
                "prazo_entrega_dias": pedido.prazo_entrega_dias,
                "created_at": pedido.criado_em,
                "data_pagamento": pedido.data_pagamento,
                "data_limite_entrega": pedido.data_limite_entrega,
                "data_envio": pedido.data_envio,
                "data_entrega": pedido.data_entrega,
                "motivo_cancelamento": pedido.motivo_cancelamento,
                "data_cancelamento": pedido.data_cancelamento,
                "email_cancelamento_enviado": pedido.email_cancelamento_enviado,
                "cliente": {"nome": cliente.nome, "email": cliente.email},
                "itens": [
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
                ],
            }
        )
    return resultado


@router.post("/upload")
def fazer_upload_imagem(
    arquivo: UploadFile = File(...),
    _admin: Usuario = Depends(require_admin),
):
    if arquivo.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Formato inválido. Envie uma imagem PNG ou WEBP.",
        )

    conteudo = arquivo.file.read(MAX_IMAGE_SIZE + 1)
    if len(conteudo) > MAX_IMAGE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="A imagem não pode ultrapassar 5 MB.",
        )

    supabase_url = os.getenv("SUPABASE_URL")
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    bucket = os.getenv("SUPABASE_STORAGE_BUCKET", "product-images")
    if not supabase_url or not service_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Upload não configurado: defina SUPABASE_URL e SUPABASE_SERVICE_ROLE_KEY.",
        )

    object_name = f"products/{uuid4().hex}{ALLOWED_IMAGE_TYPES[arquivo.content_type]}"
    upload_url = (
        f"{supabase_url.rstrip('/')}/storage/v1/object/"
        f"{bucket}/{PurePosixPath(object_name)}"
    )
    try:
        resposta = httpx.put(
            upload_url,
            content=conteudo,
            headers={
                "Authorization": f"Bearer {service_key}",
                "apikey": service_key,
                "Content-Type": arquivo.content_type,
                "x-upsert": "false",
            },
            timeout=30,
        )
        resposta.raise_for_status()
    except httpx.HTTPError as erro:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Não foi possível enviar a imagem para o Supabase Storage.",
        ) from erro

    public_url = (
        f"{supabase_url.rstrip('/')}/storage/v1/object/public/"
        f"{bucket}/{object_name}"
    )
    return {
        "url": public_url,
        "imagem_url": public_url,
        "nome": object_name,
        "tipo": arquivo.content_type,
        "tamanho": len(conteudo),
    }


@router.get("/hero-banner", response_model=HeroBannerResponse)
def obter_hero_banner(
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    banners = db.query(HeroBanner).order_by(HeroBanner.id).all()
    return {"campanhas": banners}


@router.patch("/hero-banner", response_model=HeroBannerResponse)
def salvar_hero_banner(
    banner_data: AtualizarBanners,
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    ids_recebidos = set()
    for campanha_data in banner_data.campanhas:
        frase = campanha_data.frase_promocional.strip()
        if not frase:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="A frase promocional não pode ser vazia.",
            )

        if campanha_data.id is None:
            banner = HeroBanner()
            db.add(banner)
        else:
            banner = db.query(HeroBanner).filter(
                HeroBanner.id == campanha_data.id
            ).first()
            if banner is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Campanha {campanha_data.id} não encontrada.",
                )
            ids_recebidos.add(campanha_data.id)

        banner.imagem_url = str(campanha_data.imagem_url)
        banner.frase_promocional = frase
        banner.badge = campanha_data.badge
        banner.titulo = campanha_data.titulo
        banner.subtitulo = campanha_data.subtitulo
        banner.link = campanha_data.link
        banner.texto_botao = campanha_data.texto_botao
        if campanha_data.id is None:
            db.flush()
        ids_recebidos.add(banner.id)

    for banner in db.query(HeroBanner).all():
        if banner.id not in ids_recebidos:
            db.delete(banner)

    db.commit()
    banners_salvos = db.query(HeroBanner).order_by(HeroBanner.id).all()
    return {"campanhas": banners_salvos}


@router.post("/users", response_model=UsuarioResponse, status_code=status.HTTP_201_CREATED)
def criar_lojista(
    usuario_data: UsuarioCreate,
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    email = str(usuario_data.email).strip().lower()
    usuario_existente = (
        db.query(Usuario).filter(Usuario.email == email).first()
    )
    if usuario_existente:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="E-mail já cadastrado no sistema.",
        )

    lojista = Usuario(
        nome=usuario_data.nome,
        email=email,
        hashed_password=hash_password(usuario_data.senha),
        role="admin",
    )
    db.add(lojista)
    db.commit()
    db.refresh(lojista)
    return lojista


@router.get("/catalog/categories")
def listar_categorias(
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    return db.query(Categoria).order_by(Categoria.nome).all()


@router.get("/catalog/subcategories")
def listar_subcategorias(
    categoria_id: int | None = None,
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    consulta = db.query(Subcategoria)
    if categoria_id is not None:
        consulta = consulta.filter(Subcategoria.categoria_id == categoria_id)
    return consulta.order_by(Subcategoria.nome).all()


@router.get("/catalog/teams")
def listar_times(
    subcategoria_id: int | None = None,
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    consulta = db.query(Time)
    if subcategoria_id is not None:
        consulta = consulta.filter(Time.subcategoria_id == subcategoria_id)
    return consulta.order_by(Time.nome).all()


@router.get("/dashboard/stats")
def obter_estatisticas_dashboard(
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    total_produtos = db.query(func.count(Produto.id)).scalar() or 0
    produtos_ativos = (
        db.query(func.count(Produto.id))
        .filter(Produto.ativo.is_(True))
        .scalar()
        or 0
    )
    total_usuarios = db.query(func.count(Usuario.id)).scalar() or 0
    total_categorias = db.query(func.count(Categoria.id)).scalar() or 0
    estoque_total = db.query(func.coalesce(func.sum(Produto.estoque), 0)).scalar() or 0
    produtos_estoque_baixo = (
        db.query(func.count(func.distinct(VariacaoProduto.produto_id)))
        .filter(VariacaoProduto.estoque <= 5)
        .scalar()
        or 0
    )

    return {
        "totalProducts": total_produtos,
        "activeProducts": produtos_ativos,
        "totalUsers": total_usuarios,
        "totalCategories": total_categorias,
        "totalStock": estoque_total,
        "lowStockProducts": produtos_estoque_baixo,
    }


@router.get("/dashboard/resumo")
def obter_resumo_dashboard(
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    pagos = Pedido.status_pagamento == "approved"
    pedidos_pendentes_envio = (
        db.query(func.count(Pedido.id))
        .filter(pagos, Pedido.status_entrega == "aguardando_envio")
        .scalar()
        or 0
    )
    pedidos_enviados = (
        db.query(func.count(Pedido.id))
        .filter(pagos, Pedido.status_entrega.in_(("enviado", "entregue")))
        .scalar()
        or 0
    )
    pedidos_entregues = (
        db.query(func.count(Pedido.id))
        .filter(pagos, Pedido.status_entrega == "entregue")
        .scalar()
        or 0
    )
    total_vendas_pagas = (
        db.query(func.count(Pedido.id)).filter(pagos).scalar() or 0
    )
    valor_vendas_pagas = (
        db.query(func.coalesce(func.sum(Pedido.total), 0.0))
        .filter(pagos)
        .scalar()
        or 0.0
    )

    agora = datetime.now(timezone.utc)
    inicio_mes, inicio_proximo_mes = _limite_mes(agora.year, agora.month)
    faturamento_mes_atual = (
        db.query(func.coalesce(func.sum(Pedido.total), 0.0))
        .filter(
            pagos,
            Pedido.data_pagamento >= inicio_mes,
            Pedido.data_pagamento < inicio_proximo_mes,
        )
        .scalar()
        or 0.0
    )
    return {
        "pedidos_pendentes_envio": pedidos_pendentes_envio,
        "pedidos_enviados": pedidos_enviados,
        "pedidos_entregues": pedidos_entregues,
        "quantidade_vendas": pedidos_enviados,
        "total_vendas_pagas": total_vendas_pagas,
        "ticket_medio": (
            float(valor_vendas_pagas) / total_vendas_pagas
            if total_vendas_pagas
            else 0.0
        ),
        "faturamento_mes_atual": float(faturamento_mes_atual),
    }


@router.get("/dashboard/faturamento-mensal")
def obter_faturamento_mensal(
    ano: int = Query(default_factory=lambda: datetime.now(timezone.utc).year),
    mes: int | None = Query(default=None, ge=1, le=12),
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    inicio_ano, fim_ano = _limite_mes(ano, 1)[0], _limite_mes(ano, 12)[1]
    inicio, fim = (
        _limite_mes(ano, mes) if mes is not None else (inicio_ano, fim_ano)
    )
    grupos = (
        db.query(
            extract("month", Pedido.data_pagamento).label("mes"),
            func.coalesce(func.sum(Pedido.total), 0.0).label("total_faturado"),
            func.count(Pedido.id).label("quantidade_pedidos"),
        )
        .filter(
            Pedido.status_pagamento == "approved",
            Pedido.data_pagamento >= inicio,
            Pedido.data_pagamento < fim,
        )
        .group_by(extract("month", Pedido.data_pagamento))
        .all()
    )
    faturamento_por_mes = {
        int(grupo.mes): (float(grupo.total_faturado), int(grupo.quantidade_pedidos))
        for grupo in grupos
    }
    meses = [mes] if mes is not None else range(1, 13)
    return [
        {
            "mes": numero_mes,
            "ano": ano,
            "label": f"{MESES_ABREVIADOS[numero_mes - 1]}/{ano}",
            "total_faturado": faturamento_por_mes.get(numero_mes, (0.0, 0))[0],
            "quantidade_pedidos": faturamento_por_mes.get(numero_mes, (0.0, 0))[1],
        }
        for numero_mes in meses
    ]


@router.get("/pedidos", response_model=list[PedidoAdminResponse])
def listar_pedidos(
    status_entrega: Literal[
        "aguardando_envio", "enviado", "entregue"
    ] | None = None,
    status: Literal["pago", "pendente", "cancelado"] | None = None,
    busca: str | None = None,
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    consulta = db.query(Pedido).options(selectinload(Pedido.itens))
    if status_entrega is not None:
        consulta = consulta.filter(Pedido.status_entrega == status_entrega)
    if status == "pago":
        consulta = consulta.filter(Pedido.status_pagamento == "approved")
    elif status == "pendente":
        consulta = consulta.filter(
            Pedido.status_pagamento.in_(("pending", "in_process", "created"))
        )
    elif status == "cancelado":
        consulta = consulta.filter(
            Pedido.status_pagamento.in_(
                (
                    "cancelled",
                    "canceled",
                    "rejected",
                    "failed",
                    "refunded",
                    "expired",
                )
            )
        )
    if busca and busca.strip():
        termo = f"%{busca.strip()}%"
        consulta = consulta.join(Usuario, Usuario.id == Pedido.usuario_id).filter(
            or_(
                Usuario.nome.ilike(termo),
                cast(Pedido.id, String).ilike(termo),
            )
        )
    if status_entrega == "aguardando_envio":
        pedidos = consulta.order_by(
            Pedido.data_limite_entrega.is_(None),
            Pedido.data_limite_entrega.asc(),
            Pedido.criado_em.desc(),
            Pedido.id.desc(),
        ).all()
    else:
        pedidos = consulta.order_by(
            Pedido.criado_em.desc(),
            Pedido.id.desc(),
        ).all()
    return _serializar_pedidos(pedidos, db)


@router.get(
    "/pedidos/{pedido_id}",
    response_model=PedidoAdminResponse,
)
def obter_pedido_admin(
    pedido_id: int,
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    pedido = (
        db.query(Pedido)
        .options(selectinload(Pedido.itens))
        .filter(Pedido.id == pedido_id)
        .first()
    )
    if pedido is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pedido não encontrado.",
        )
    return _serializar_pedidos([pedido], db)[0]


@router.patch(
    "/pedidos/{pedido_id}/status-entrega",
    response_model=PedidoAdminResponse,
)
def atualizar_status_entrega(
    pedido_id: int,
    atualizacao: PedidoStatusEntregaUpdate,
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    pedido = (
        db.query(Pedido)
        .options(selectinload(Pedido.itens))
        .filter(Pedido.id == pedido_id)
        .with_for_update()
        .first()
    )
    if pedido is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pedido não encontrado.",
        )
    if pedido.status_pagamento != "approved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A entrega só pode ser atualizada para pedidos pagos.",
        )
    if pedido.status_entrega == atualizacao.status_entrega:
        return _serializar_pedidos([pedido], db)[0]
    if (
        atualizacao.status_entrega == "enviado"
        and pedido.status_entrega != "aguardando_envio"
    ) or (
        atualizacao.status_entrega == "entregue"
        and pedido.status_entrega != "enviado"
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A transição de status de entrega não é válida.",
        )

    agora = datetime.now(timezone.utc)
    pedido.status_entrega = atualizacao.status_entrega
    if atualizacao.status_entrega == "enviado":
        pedido.data_envio = agora
    else:
        pedido.data_entrega = agora
    db.commit()
    db.refresh(pedido)
    return _serializar_pedidos([pedido], db)[0]


@router.post(
    "/pedidos/{pedido_id}/cancelar",
    response_model=PedidoAdminResponse,
)
def cancelar_pedido(
    pedido_id: int,
    background_tasks: BackgroundTasks,
    dados_cancelamento: PedidoCancelamentoRequest | None = Body(default=None),
    db: Session = Depends(get_db),
    _admin: Usuario = Depends(require_admin),
):
    pedido = (
        db.query(Pedido)
        .options(selectinload(Pedido.itens))
        .filter(Pedido.id == pedido_id)
        .with_for_update()
        .first()
    )
    if pedido is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pedido não encontrado.",
        )
    if _status_financeiro_publico(pedido.status_pagamento) == "cancelado":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Pedido já está cancelado",
        )
    if pedido.status_entrega == "entregue":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Não é possível cancelar um pedido que já foi entregue",
        )

    estava_pago = pedido.status_pagamento == "approved"
    motivo = (
        (dados_cancelamento.motivo_cancelamento or "").strip() or None
        if dados_cancelamento is not None
        else None
    )
    data_cancelamento = datetime.now(timezone.utc)

    if estava_pago:
        for item in pedido.itens:
            variacao = (
                db.query(VariacaoProduto)
                .filter(VariacaoProduto.id == item.variacao_id)
                .with_for_update()
                .first()
            )
            if variacao is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Não foi possível estornar o estoque: "
                        f"variação {item.variacao_id} não encontrada."
                    ),
                )
            variacao.estoque = (variacao.estoque or 0) + item.quantidade
        produto_ids = {item.produto_id for item in pedido.itens}
        for produto_id in produto_ids:
            produto = sincronizar_estoque_produto(db, produto_id)
            if produto is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Não foi possível estornar o estoque: "
                        f"produto {produto_id} não encontrado."
                    ),
                )
        pedido.estoque_baixado = False

    pedido.status_pagamento = "cancelled"
    pedido.motivo_cancelamento = motivo
    pedido.data_cancelamento = data_cancelamento

    dados_email = None
    if not pedido.email_cancelamento_enviado:
        cliente = (
            db.query(Usuario).filter(Usuario.id == pedido.usuario_id).first()
        )
        if cliente is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Não foi possível localizar o cliente do pedido.",
            )
        produto_ids = {item.produto_id for item in pedido.itens}
        produtos = {
            produto.id: produto
            for produto in db.query(Produto)
            .filter(Produto.id.in_(produto_ids))
            .all()
        }
        dados_email = DadosPedidoCancelamentoEmail(
            pedido_id=int(pedido.id),
            cliente_nome=str(cliente.nome or "Cliente"),
            cliente_email=str(cliente.email),
            itens=tuple(
                ItemEmail(
                    nome=str(item.produto_nome),
                    tamanho=str(item.tamanho),
                    quantidade=int(item.quantidade),
                    preco_unitario=float(item.preco_unitario),
                    subtotal=round(
                        float(item.preco_unitario) * int(item.quantidade),
                        2,
                    ),
                    imagem_url=(
                        str(
                            produtos[item.produto_id].imagem_url
                            or produtos[item.produto_id].imagem_capa
                        )
                        if item.produto_id in produtos
                        else None
                    ),
                )
                for item in pedido.itens
            ),
            total=float(pedido.total),
            motivo_cancelamento=motivo,
            data_cancelamento=data_cancelamento.strftime(
                "%d/%m/%Y às %H:%M UTC"
            ),
            pagamento_realizado=estava_pago,
            estoque_devolvido=estava_pago,
        )
        pedido.email_cancelamento_enviado = True

    db.commit()
    db.refresh(pedido)
    if dados_email is not None:
        background_tasks.add_task(enviar_notificacoes_cancelamento, dados_email)
    return _serializar_pedidos([pedido], db)[0]
