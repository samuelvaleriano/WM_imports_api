from collections import defaultdict
from datetime import datetime, timedelta, timezone
import logging
from typing import Dict, Optional, Tuple

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.database import get_db
from app.db.models import ItemPedido, Pedido, Produto, Usuario, VariacaoProduto
from app.schemas.pagamento import (
    PagamentoCartaoCreate,
    PagamentoCartaoResponse,
    PagamentoPixCreate,
    PagamentoPixResponse,
    StatusPagamentoResponse,
)
from app.services.email_service import (
    DadosPedidoEmail,
    ItemEmail,
    enviar_notificacoes_novo_pedido,
    enviar_notificacoes_pedido,
    normalizar_imagem_url,
)
from app.services.inventory_service import sincronizar_estoque_produto
from app.services.payment_service import (
    MercadoPagoAPIError,
    MercadoPagoConfigurationError,
    consultar_pagamento,
    criar_pagamento_cartao,
    criar_pagamento_pix,
    extrair_dados_pix,
    validar_configuracao_mp,
)
from app.services.frete_service import (
    FreteConfigurationError,
    calcular_opcoes_frete,
)

logger = logging.getLogger(__name__)
mp_logger = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/pagamentos", tags=["Pagamentos"])


def _normalizar_modalidade_frete(valor: str) -> str:
    return " ".join(valor.split()).casefold()


def _validar_pagador(
    usuario: Usuario,
    nome_checkout: Optional[str] = None,
) -> Tuple[str, str]:
    try:
        email = str(TypeAdapter(EmailStr).validate_python((usuario.email or "").strip()))
    except ValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="O e-mail cadastrado não é válido para o pagamento.",
        ) from error

    nome = " ".join((nome_checkout or usuario.nome or "").split())
    if len(nome.split()) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Informe nome e sobrenome para o pagamento.",
        )
    return email, nome


def _status_erro_gateway(erro: MercadoPagoAPIError) -> int:
    if erro.status_code == 402:
        return status.HTTP_400_BAD_REQUEST
    if erro.status_code in {400, 422}:
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    return status.HTTP_502_BAD_GATEWAY


def _registrar_pix_sem_qr(
    pagamento: Dict[str, object],
    qr_code: Optional[str],
    contexto: str,
) -> None:
    if pagamento.get("status") != "action_required" or qr_code:
        return
    transacoes = pagamento.get("transactions")
    pagamentos = (
        transacoes.get("payments")
        if isinstance(transacoes, dict)
        else None
    )
    primeiro_pagamento = (
        pagamentos[0]
        if isinstance(pagamentos, list)
        and pagamentos
        and isinstance(pagamentos[0], dict)
        else {}
    )
    mp_logger.warning(
        "Mercado Pago retornou action_required sem qr_code no fluxo %s; "
        "status_detail=%s, chaves de transactions.payments[0]=%s",
        contexto,
        pagamento.get("status_detail"),
        sorted(primeiro_pagamento.keys()),
    )


def _mensagem_pagamento(status_pagamento: str) -> str:
    if status_pagamento == "approved":
        return "Pagamento aprovado."
    if status_pagamento in {"pending", "in_process", "created"}:
        return "Pagamento enviado e aguardando confirmação."
    return f"Pagamento finalizado com status: {status_pagamento}."


def _criar_pedido(
    dados_checkout: PagamentoPixCreate | PagamentoCartaoCreate,
    metodo_pagamento: str,
    usuario: Usuario,
    db: Session,
) -> Pedido:
    quantidades: Dict[int, int] = defaultdict(int)
    for item in dados_checkout.itens:
        if item.variacao_id is not None:
            variacao = (
                db.query(VariacaoProduto)
                .filter(VariacaoProduto.id == item.variacao_id)
                .with_for_update()
                .first()
            )
        else:
            variacao = (
                db.query(VariacaoProduto)
                .filter(
                    VariacaoProduto.produto_id == item.produto_id,
                    VariacaoProduto.tamanho == item.tamanho,
                )
                .with_for_update()
                .first()
            )
        if variacao is None:
            identificacao = (
                f"variação {item.variacao_id}"
                if item.variacao_id is not None
                else f"produto {item.produto_id} no tamanho {item.tamanho.value}"
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Não existe {identificacao}.",
            )
        if (
            item.produto_id is not None
            and variacao.produto_id != item.produto_id
        ) or (
            item.tamanho is not None
            and variacao.tamanho != item.tamanho
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "A variação informada não corresponde ao produto e tamanho "
                    "solicitados."
                ),
            )
        quantidades[variacao.id] += item.quantidade

    variacoes: Dict[int, Tuple[VariacaoProduto, Produto, int, float]] = {}
    total = 0.0
    for variacao_id, quantidade in quantidades.items():
        variacao = (
            db.query(VariacaoProduto)
            .filter(VariacaoProduto.id == variacao_id)
            .with_for_update()
            .first()
        )
        if variacao is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Variação {variacao_id} não encontrada.",
            )
        produto = db.query(Produto).filter(Produto.id == variacao.produto_id).first()
        if produto is None or not produto.ativo:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"O produto da variação {variacao_id} não está disponível.",
            )
        if produto.preco <= 0 or produto.desconto_percentual < 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"O preço de {produto.nome} não está configurado corretamente.",
            )
        if (variacao.estoque or 0) < quantidade:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Estoque insuficiente para {produto.nome} ({variacao.tamanho.value}).",
            )

        preco = round(produto.preco * (1 - produto.desconto_percentual / 100), 2)
        total += preco * quantidade
        variacoes[variacao_id] = (variacao, produto, quantidade, preco)

    subtotal = round(total, 2)
    valor_frete = 0.0
    modalidade_frete = dados_checkout.modalidade_frete
    prazo_entrega_dias = dados_checkout.prazo_entrega_dias
    if dados_checkout.cep and dados_checkout.frete_id:
        try:
            opcoes_frete = calcular_opcoes_frete(dados_checkout.cep, subtotal)
        except FreteConfigurationError as error:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(error),
            ) from error
        opcao_frete = next(
            (
                opcao
                for opcao in opcoes_frete
                if opcao.id == dados_checkout.frete_id
            ),
            None,
        )
        if opcao_frete is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A opção de frete informada não é válida.",
            )
        valor_frete = opcao_frete.valor
        if modalidade_frete is not None:
            modalidades_validas = {
                _normalizar_modalidade_frete(opcao_frete.id),
                _normalizar_modalidade_frete(opcao_frete.nome),
            }
            if _normalizar_modalidade_frete(modalidade_frete) not in modalidades_validas:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="A modalidade de frete informada não corresponde à opção.",
                )
        else:
            modalidade_frete = opcao_frete.nome
        if valor_frete == 0:
            modalidade_frete = opcao_frete.nome
        if prazo_entrega_dias is None:
            prazo_entrega_dias = opcao_frete.prazo_dias
        if (
            "valor_frete" in dados_checkout.model_fields_set
            and round(dados_checkout.valor_frete, 2) != round(valor_frete, 2)
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="O valor do frete mudou; recalcule as opções antes de pagar.",
            )

    total = round(subtotal + valor_frete, 2)
    subtotal_informado = dados_checkout.subtotal
    if (
        subtotal_informado is not None
        and round(subtotal_informado, 2) != subtotal
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="O subtotal mudou; atualize o carrinho antes de pagar.",
        )
    total_informado = (
        dados_checkout.valor_total
        if dados_checkout.valor_total is not None
        else dados_checkout.total
        if dados_checkout.total is not None
        else dados_checkout.amount
    )
    if total_informado is not None and round(total_informado, 2) != total:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="O total mudou; atualize o carrinho antes de pagar.",
        )
    if total <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="O valor do pedido deve ser maior que zero.",
        )

    pedido = Pedido(
        usuario_id=usuario.id,
        total=total,
        valor_frete=valor_frete,
        metodo_pagamento=metodo_pagamento,
        status_pagamento="pending",
        endereco_entrega=dados_checkout.endereco_entrega,
        modalidade_frete=modalidade_frete,
        prazo_entrega_dias=prazo_entrega_dias,
    )
    db.add(pedido)
    db.flush()
    for variacao, produto, quantidade, preco in variacoes.values():
        pedido.itens.append(
            ItemPedido(
                variacao_id=variacao.id,
                produto_id=produto.id,
                produto_nome=produto.nome,
                tamanho=variacao.tamanho.value,
                quantidade=quantidade,
                preco_unitario=preco,
            )
        )
    db.commit()
    db.refresh(pedido)
    return pedido


def _registrar_falha_pagamento(pedido: Pedido, db: Session) -> None:
    pedido.status_pagamento = "failed"
    db.commit()


def _marcar_pedido_pago(pedido: Pedido) -> bool:
    atualizado = False
    if pedido.data_pagamento is None:
        pedido.data_pagamento = datetime.now(timezone.utc)
        pedido.status_entrega = "aguardando_envio"
        atualizado = True
    if (
        pedido.data_limite_entrega is None
        and pedido.data_pagamento is not None
        and pedido.prazo_entrega_dias is not None
        and pedido.prazo_entrega_dias > 0
    ):
        pedido.data_limite_entrega = pedido.data_pagamento + timedelta(
            days=pedido.prazo_entrega_dias
        )
        atualizado = True
    if pedido.status_entrega is None:
        pedido.status_entrega = "aguardando_envio"
        atualizado = True
    return atualizado


def _baixar_estoque(pedido: Pedido, db: Session) -> None:
    if pedido.estoque_baixado:
        return
    produto_ids = {item.produto_id for item in pedido.itens}
    for item in pedido.itens:
        variacao = (
            db.query(VariacaoProduto)
            .filter(VariacaoProduto.id == item.variacao_id)
            .with_for_update()
            .first()
        )
        if variacao is not None:
            variacao.estoque = (variacao.estoque or 0) - item.quantidade
    for produto_id in produto_ids:
        if sincronizar_estoque_produto(db, produto_id) is None:
            raise RuntimeError(
                f"Produto {produto_id} não encontrado ao sincronizar estoque."
            )
    pedido.estoque_baixado = True


def _formatar_data_hora_pedido(data_compra: Optional[datetime]) -> str:
    if data_compra is None:
        return "Data não informada"
    fuso_brasilia = timezone(timedelta(hours=-3))
    if data_compra.tzinfo is None:
        data_compra = data_compra.replace(tzinfo=fuso_brasilia)
    else:
        data_compra = data_compra.astimezone(fuso_brasilia)
    return data_compra.strftime("%d/%m/%Y às %H:%M")


def _formatar_data_pagamento(data: Optional[datetime]) -> Optional[str]:
    if data is None:
        return None
    data_utc = (
        data.replace(tzinfo=timezone.utc)
        if data.tzinfo is None
        else data.astimezone(timezone.utc)
    )
    return _formatar_data_hora_pedido(data_utc)


def _formatar_data_limite_entrega(data: Optional[datetime]) -> Optional[str]:
    data_hora = _formatar_data_pagamento(data)
    return data_hora.split(" às ", 1)[0] if data_hora else None


def _montar_dados_email_pedido(
    pedido: Pedido,
    db: Session,
) -> Optional[DadosPedidoEmail]:
    usuario = db.query(Usuario).filter(Usuario.id == pedido.usuario_id).first()
    if usuario is None:
        logger.error(
            "Não foi possível preparar e-mail: usuário do pedido %s não encontrado.",
            pedido.id,
        )
        return None

    itens_pedido = tuple(pedido.itens)
    produto_ids = {item.produto_id for item in itens_pedido}
    imagens_por_produto = {
        produto_id: imagem_url or imagem_capa
        for produto_id, imagem_url, imagem_capa in (
            db.query(Produto.id, Produto.imagem_url, Produto.imagem_capa)
            .filter(Produto.id.in_(produto_ids))
            .all()
        )
    } if produto_ids else {}
    metodo_pagamento = {
        "pix": "PIX",
        "credit_card": "Cartão de Crédito",
    }.get(pedido.metodo_pagamento, str(pedido.metodo_pagamento))
    endereco_entrega = (pedido.endereco_entrega or "").strip()

    dados = DadosPedidoEmail(
        pedido_id=int(pedido.id),
        cliente_nome=str(usuario.nome or "Cliente"),
        cliente_email=str(usuario.email),
        data_hora_compra=_formatar_data_hora_pedido(pedido.criado_em),
        metodo_pagamento=metodo_pagamento,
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
                imagem_url=normalizar_imagem_url(
                    str(imagens_por_produto[item.produto_id])
                    if imagens_por_produto.get(item.produto_id)
                    else None
                ),
            )
            for item in itens_pedido
        ),
        endereco_entrega=endereco_entrega or "Retirada na loja",
        total=float(pedido.total),
        mp_transaction_id=(
            str(pedido.mp_transaction_id or pedido.mp_payment_id)
            if pedido.mp_transaction_id or pedido.mp_payment_id
            else None
        ),
        modalidade_frete=(pedido.modalidade_frete or "").strip() or None,
        prazo_entrega_dias=(
            int(pedido.prazo_entrega_dias)
            if pedido.prazo_entrega_dias is not None
            else None
        ),
        valor_frete=float(pedido.valor_frete or 0),
        data_pagamento=_formatar_data_pagamento(pedido.data_pagamento),
        data_limite_entrega=_formatar_data_limite_entrega(
            pedido.data_limite_entrega
        ),
    )
    return dados


def _preparar_notificacao_pedido(
    pedido: Pedido,
    db: Session,
) -> Optional[DadosPedidoEmail]:
    if (
        pedido.status_pagamento != "approved"
        or pedido.notificacao_pagamento_enfileirada
    ):
        return None
    dados = _montar_dados_email_pedido(pedido, db)
    if dados is None:
        return None
    pedido.notificacao_pagamento_enfileirada = True
    return dados


def _preparar_notificacao_novo_pedido(
    pedido: Pedido,
    db: Session,
) -> Optional[DadosPedidoEmail]:
    if pedido.status_pagamento not in {
        "action_required",
        "pending",
        "in_process",
        "created",
    }:
        return None
    return _montar_dados_email_pedido(pedido, db)


@router.post(
    "/pix",
    response_model=PagamentoPixResponse,
    status_code=status.HTTP_201_CREATED,
)
def pagar_com_pix(
    checkout: PagamentoPixCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> PagamentoPixResponse:
    email, nome = _validar_pagador(usuario, checkout.nome)
    try:
        validar_configuracao_mp()
    except MercadoPagoConfigurationError as erro:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(erro),
        ) from erro
    pedido = _criar_pedido(checkout, "pix", usuario, db)
    try:
        pagamento = criar_pagamento_pix(
            valor_total=pedido.total,
            descricao=f"WM Imports - Pedido {pedido.id}",
            email=email,
            nome=nome,
            cpf=checkout.cpf,
            pedido_id=pedido.id,
        )
    except MercadoPagoConfigurationError as erro:
        _registrar_falha_pagamento(pedido, db)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(erro),
        ) from erro
    except MercadoPagoAPIError as erro:
        _registrar_falha_pagamento(pedido, db)
        raise HTTPException(
            status_code=_status_erro_gateway(erro),
            detail=str(erro),
        ) from erro

    payment_id = pagamento.get("id")
    if not payment_id:
        _registrar_falha_pagamento(pedido, db)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="O Mercado Pago não retornou o identificador do pagamento.",
        )

    pedido.mp_payment_id = str(payment_id)
    dados_pix = extrair_dados_pix(pagamento)
    _registrar_pix_sem_qr(
        pagamento,
        dados_pix["qr_code"],
        "criação síncrona",
    )
    if not dados_pix["qr_code"] or not dados_pix["qr_code_base64"]:
        try:
            order_atualizada = consultar_pagamento(str(payment_id))
        except (MercadoPagoAPIError, MercadoPagoConfigurationError) as erro:
            logger.warning(
                "Não foi possível consultar imediatamente o QR Code PIX "
                "do pedido %s: %s",
                pedido.id,
                erro,
            )
        else:
            dados_pix_consulta = extrair_dados_pix(order_atualizada)
            _registrar_pix_sem_qr(
                order_atualizada,
                dados_pix_consulta["qr_code"],
                "consulta imediata",
            )
            dados_pix = {
                campo: dados_pix[campo] or dados_pix_consulta[campo]
                for campo in ("qr_code", "qr_code_base64", "ticket_url")
            }
            pagamento["status"] = order_atualizada.get(
                "status", pagamento.get("status")
            )
            pagamento["status_detail"] = order_atualizada.get(
                "status_detail", pagamento.get("status_detail")
            )

    transacoes = pagamento.get("transactions") or {}
    pagamentos = transacoes.get("payments") if isinstance(transacoes, dict) else None
    if (
        isinstance(pagamentos, list)
        and pagamentos
        and isinstance(pagamentos[0], dict)
        and pagamentos[0].get("id")
    ):
        pedido.mp_transaction_id = str(pagamentos[0]["id"])
    pedido.status_pagamento = str(pagamento.get("status", "pending"))
    pedido.pix_qr_code = dados_pix["qr_code"]
    pedido.pix_qr_code_base64 = dados_pix["qr_code_base64"]
    pedido.pix_ticket_url = dados_pix["ticket_url"]
    if pedido.status_pagamento in {"rejected", "failed"}:
        detalhe = (
            pagamento.get("status_detail")
            or pagamento.get("message")
            or "Pagamento PIX recusado pelo Mercado Pago."
        )
        _registrar_falha_pagamento(pedido, db)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(detalhe),
        )
    if pedido.status_pagamento == "approved":
        _marcar_pedido_pago(pedido)
        _baixar_estoque(pedido, db)
    dados_email = _preparar_notificacao_pedido(pedido, db)
    dados_novo_pedido = (
        None
        if dados_email is not None
        else _preparar_notificacao_novo_pedido(pedido, db)
    )
    db.commit()
    if dados_email is not None:
        background_tasks.add_task(enviar_notificacoes_pedido, dados_email)
    elif dados_novo_pedido is not None:
        background_tasks.add_task(
            enviar_notificacoes_novo_pedido,
            dados_novo_pedido,
        )
    return PagamentoPixResponse(
        pedido_id=pedido.id,
        payment_id=pedido.mp_payment_id,
        status=pedido.status_pagamento,
        status_detail=pagamento.get("status_detail"),
        pix_qr_code=pedido.pix_qr_code,
        pix_qr_code_base64=pedido.pix_qr_code_base64,
        qr_code=pedido.pix_qr_code,
        ticket_url=pedido.pix_ticket_url,
        pix_copia_cola=pedido.pix_qr_code,
        qr_code_base64=pedido.pix_qr_code_base64,
        valor_frete=pedido.valor_frete,
        total=pedido.total,
    )


@router.post(
    "/cartao",
    response_model=PagamentoCartaoResponse,
    status_code=status.HTTP_201_CREATED,
)
def pagar_com_cartao(
    checkout: PagamentoCartaoCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> PagamentoCartaoResponse:
    email, nome = _validar_pagador(usuario, checkout.nome)
    try:
        validar_configuracao_mp()
    except MercadoPagoConfigurationError as erro:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(erro),
        ) from erro
    pedido = _criar_pedido(checkout, "credit_card", usuario, db)
    try:
        pagamento = criar_pagamento_cartao(
            valor_total=pedido.total,
            descricao=f"WM Imports - Pedido {pedido.id}",
            email=email,
            nome=nome,
            cpf=checkout.cpf,
            token=checkout.token,
            installments=checkout.installments,
            payment_method_id=checkout.payment_method_id,
            pedido_id=pedido.id,
        )
    except MercadoPagoConfigurationError as erro:
        _registrar_falha_pagamento(pedido, db)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(erro),
        ) from erro
    except MercadoPagoAPIError as erro:
        _registrar_falha_pagamento(pedido, db)
        raise HTTPException(
            status_code=_status_erro_gateway(erro),
            detail=str(erro),
        ) from erro

    payment_id = pagamento.get("id")
    if not payment_id:
        _registrar_falha_pagamento(pedido, db)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="O Mercado Pago não retornou o identificador do pagamento.",
        )

    pedido = (
        db.query(Pedido)
        .filter(Pedido.id == pedido.id)
        .with_for_update()
        .populate_existing()
        .first()
    )
    if pedido is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pedido não encontrado após o processamento do pagamento.",
        )

    pedido.mp_payment_id = str(payment_id)
    transacoes = pagamento.get("transactions") or {}
    pagamentos = transacoes.get("payments") if isinstance(transacoes, dict) else None
    if (
        isinstance(pagamentos, list)
        and pagamentos
        and isinstance(pagamentos[0], dict)
        and pagamentos[0].get("id")
    ):
        pedido.mp_transaction_id = str(pagamentos[0]["id"])
    status_mp = str(pagamento.get("status", "pending"))
    if status_mp in {"rejected", "failed"}:
        detalhe = (
            pagamento.get("status_detail")
            or pagamento.get("message")
            or "Pagamento recusado pelo Mercado Pago."
        )
        pedido.mp_payment_id = str(payment_id)
        _registrar_falha_pagamento(pedido, db)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(detalhe),
        )
    if pedido.status_pagamento != "approved" or status_mp == "approved":
        pedido.status_pagamento = status_mp
    if pedido.status_pagamento == "approved":
        _marcar_pedido_pago(pedido)
        _baixar_estoque(pedido, db)
    dados_email = _preparar_notificacao_pedido(pedido, db)
    dados_novo_pedido = (
        None
        if dados_email is not None
        else _preparar_notificacao_novo_pedido(pedido, db)
    )
    db.commit()
    if dados_email is not None:
        background_tasks.add_task(enviar_notificacoes_pedido, dados_email)
    elif dados_novo_pedido is not None:
        background_tasks.add_task(
            enviar_notificacoes_novo_pedido,
            dados_novo_pedido,
        )
    return PagamentoCartaoResponse(
        pedido_id=pedido.id,
        payment_id=pedido.mp_payment_id,
        status=pedido.status_pagamento,
        mensagem=_mensagem_pagamento(pedido.status_pagamento),
        status_detail=pagamento.get("status_detail"),
        valor_frete=pedido.valor_frete,
        total=pedido.total,
    )


@router.get(
    "/{payment_id}/status",
    response_model=StatusPagamentoResponse,
)
def obter_status_pagamento(
    payment_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(get_current_user),
) -> StatusPagamentoResponse:
    pedido = (
        db.query(Pedido)
        .filter(
            Pedido.mp_payment_id == payment_id,
            Pedido.usuario_id == usuario.id,
        )
        .with_for_update()
        .first()
    )
    if pedido is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "Pagamento não encontrado para o usuário autenticado. "
                "Consulte o pagamento na mesma conta que iniciou o pedido."
            ),
        )

    try:
        pagamento = consultar_pagamento(payment_id)
    except MercadoPagoConfigurationError as erro:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(erro),
        ) from erro
    except MercadoPagoAPIError as erro:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(erro),
        ) from erro

    status_pagamento = pagamento.get("status")
    if not status_pagamento:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="O Mercado Pago não retornou o status do pagamento.",
        )

    dados_pix = extrair_dados_pix(pagamento)
    _registrar_pix_sem_qr(pagamento, dados_pix["qr_code"], "consulta de status")
    pedido.pix_qr_code = dados_pix["qr_code"] or pedido.pix_qr_code
    pedido.pix_qr_code_base64 = (
        dados_pix["qr_code_base64"] or pedido.pix_qr_code_base64
    )
    pedido.pix_ticket_url = dados_pix["ticket_url"] or pedido.pix_ticket_url
    pedido.status_pagamento = str(status_pagamento)
    if pedido.status_pagamento == "approved":
        _marcar_pedido_pago(pedido)
        if not pedido.estoque_baixado:
            _baixar_estoque(pedido, db)
    dados_email = _preparar_notificacao_pedido(pedido, db)
    db.commit()
    if dados_email is not None:
        background_tasks.add_task(enviar_notificacoes_pedido, dados_email)
    return StatusPagamentoResponse(
        pedido_id=pedido.id,
        payment_id=payment_id,
        status=pedido.status_pagamento,
        status_detail=pagamento.get("status_detail"),
        qr_code=pedido.pix_qr_code,
        qr_code_base64=pedido.pix_qr_code_base64,
        ticket_url=pedido.pix_ticket_url,
    )
