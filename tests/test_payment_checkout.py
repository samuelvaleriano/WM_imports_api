import asyncio
import os
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.v1.pagamentos import (
    _criar_pedido,
    obter_status_pagamento,
    pagar_com_cartao,
    pagar_com_pix,
)
from app.api.v1.frete import calcular_frete
from app.db.database import Base
from app.db.models import (
    Pedido,
    Produto,
    TamanhoEnum,
    Usuario,
    VariacaoProduto,
)
from app.schemas.pagamento import PagamentoCartaoCreate, PagamentoPixCreate
from app.schemas.frete import CalcularFreteRequest
from app.services.payment_service import MercadoPagoAPIError


class PaymentCheckoutTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_order_total_comes_from_database_and_stock_waits_for_approval(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=10.0,
            desconto_percentual=20.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=5,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao])
        self.session.commit()

        checkout = PagamentoPixCreate(
            itens=[
                {"variacao_id": variacao.id, "quantidade": 1},
                {"variacao_id": variacao.id, "quantidade": 1},
            ],
            cpf="529.982.247-25",
        )
        pedido = _criar_pedido(checkout, "pix", usuario, self.session)

        self.assertEqual(pedido.total, 16.0)
        self.assertEqual(len(pedido.itens), 1)
        self.assertEqual(pedido.itens[0].quantidade, 2)
        self.assertEqual(variacao.estoque, 5)

    def test_order_total_includes_server_calculated_freight(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=20.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=2,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao])
        self.session.commit()

        checkout = PagamentoPixCreate(
            itens=[{"variacao_id": variacao.id, "quantidade": 1}],
            cpf="52998224725",
            total=38.9,
            subtotal=20,
            cep="01001-000",
            frete_opcao="pac",
        )
        with patch.dict(os.environ, {"FRETE_GRATIS_MINIMO": ""}):
            pedido = _criar_pedido(checkout, "pix", usuario, self.session)

        self.assertEqual(pedido.valor_frete, 18.9)
        self.assertEqual(pedido.total, 38.9)

    def test_pix_response_recovers_and_includes_orders_qr_fields(self):
        usuario = Usuario(
            nome="Ana",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=20.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=2,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao])
        self.session.commit()
        checkout = PagamentoPixCreate(
            itens=[{"variacao_id": variacao.id, "quantidade": 1}],
            nome="  Ana   da Silva  ",
            cpf="52998224725",
            valor_total=38.9,
            subtotal=20,
            cep="01001-000",
            frete_opcao="pac",
        )
        pagamento_mock = {
            "id": "ORDER-PIX",
            "status": "action_required",
            "status_detail": "waiting_transfer",
            "transactions": {
                "payments": [
                    {
                        "id": "PAY-PIX",
                        "payment_method": {
                            "id": "pix",
                            "type": "bank_transfer",
                        },
                    }
                ]
            },
        }
        pagamento_consultado = {
            "id": "ORDER-PIX",
            "status": "action_required",
            "status_detail": "waiting_transfer",
            "transactions": {
                "payments": [
                    {
                        "id": "PAY-PIX",
                        "payment_method": {
                            "id": "pix",
                            "type": "bank_transfer",
                            "qr_code": "pix-copy-paste",
                            "qr_code_base64": "encoded-qr",
                            "external_resource_url": "https://mp.example/ticket",
                        },
                    }
                ]
            },
        }
        tarefas = BackgroundTasks()

        with patch.dict(os.environ, {"FRETE_GRATIS_MINIMO": ""}):
            with patch("app.api.v1.pagamentos.validar_configuracao_mp"):
                with patch(
                    "app.api.v1.pagamentos.criar_pagamento_pix",
                    return_value=pagamento_mock,
                ) as criar_pix:
                    with patch(
                        "app.api.v1.pagamentos.consultar_pagamento",
                        return_value=pagamento_consultado,
                    ) as consultar:
                        resposta = pagar_com_pix(
                            checkout,
                            tarefas,
                            self.session,
                            usuario,
                        )

        self.assertEqual(resposta.qr_code, "pix-copy-paste")
        self.assertEqual(resposta.pix_copia_cola, "pix-copy-paste")
        self.assertEqual(resposta.qr_code_base64, "encoded-qr")
        self.assertEqual(resposta.ticket_url, "https://mp.example/ticket")
        self.assertEqual(resposta.pix_qr_code, resposta.qr_code)
        self.assertEqual(resposta.pedido_id, 1)
        self.assertEqual(resposta.valor_frete, 18.9)
        self.assertEqual(resposta.total, 38.9)
        self.assertEqual(len(tarefas.tasks), 1)
        self.assertEqual(
            tarefas.tasks[0].func.__name__,
            "enviar_notificacoes_novo_pedido",
        )
        self.assertEqual(resposta.model_dump()["qr_code"], "pix-copy-paste")
        self.assertEqual(resposta.model_dump()["qr_code_base64"], "encoded-qr")
        self.assertEqual(
            resposta.model_dump()["ticket_url"],
            "https://mp.example/ticket",
        )
        self.assertEqual(criar_pix.call_args.kwargs["valor_total"], 38.9)
        self.assertEqual(criar_pix.call_args.kwargs["nome"], "Ana da Silva")
        consultar.assert_called_once_with("ORDER-PIX")
        pedido_salvo = self.session.query(Pedido).filter_by(id=1).one()
        self.assertEqual(pedido_salvo.pix_qr_code, "pix-copy-paste")
        self.assertEqual(pedido_salvo.pix_qr_code_base64, "encoded-qr")
        self.assertEqual(pedido_salvo.pix_ticket_url, "https://mp.example/ticket")

    def test_card_receives_order_total_including_freight(self):
        usuario = Usuario(
            nome="Ana",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=20.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=2,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao])
        self.session.commit()
        checkout = PagamentoCartaoCreate(
            itens=[{"variacao_id": variacao.id, "quantidade": 1}],
            nome="Ana Silva",
            cpf="52998224725",
            amount=38.9,
            subtotal=20,
            cep="01001-000",
            frete_opcao="pac",
            token="token-seguro",
            installments=1,
            payment_method_id="visa",
        )

        with patch.dict(os.environ, {"FRETE_GRATIS_MINIMO": ""}):
            with patch("app.api.v1.pagamentos.validar_configuracao_mp"):
                with patch(
                    "app.api.v1.pagamentos.criar_pagamento_cartao",
                    return_value={"id": "ORDER-CARD-FRETE", "status": "pending"},
                ) as criar_cartao:
                    resposta = pagar_com_cartao(
                        checkout,
                        BackgroundTasks(),
                        self.session,
                        usuario,
                    )

        self.assertEqual(resposta.total, 38.9)
        self.assertEqual(resposta.valor_frete, 18.9)
        self.assertEqual(
            resposta.mensagem,
            "Pagamento enviado e aguardando confirmação.",
        )
        self.assertEqual(criar_cartao.call_args.kwargs["valor_total"], 38.9)
        self.assertEqual(criar_cartao.call_args.kwargs["nome"], "Ana Silva")

    def test_free_shipping_quote_allows_pix_and_card_checkout(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=100.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=4,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao])
        self.session.commit()

        with patch.dict(os.environ, {"FRETE_GRATIS_MINIMO": "100"}):
            cotacao = calcular_frete(
                CalcularFreteRequest(
                    cep="01001-000",
                    subtotal=99.999999,
                )
            )
            opcao_frete = cotacao.opcoes[0]
            self.assertEqual(opcao_frete.valor, 0.0)

            for metodo in ("pix", "cartao"):
                with self.subTest(metodo=metodo):
                    dados_checkout = {
                        "itens": [
                            {"variacao_id": variacao.id, "quantidade": 1}
                        ],
                        "cpf": "52998224725",
                        "subtotal": 100.0,
                        "valor_total": 100.0,
                        "cep": cotacao.cep,
                        "frete_id": opcao_frete.id,
                        "valor_frete": opcao_frete.valor,
                        "modalidade_frete": "  ECONÔMICO   (pac) ",
                    }
                    with patch("app.api.v1.pagamentos.validar_configuracao_mp"):
                        if metodo == "pix":
                            checkout = PagamentoPixCreate(**dados_checkout)
                            with patch(
                                "app.api.v1.pagamentos.criar_pagamento_pix",
                                return_value={
                                    "id": "ORDER-PIX-FREE",
                                    "status": "pending",
                                    "point_of_interaction": {
                                        "transaction_data": {
                                            "qr_code": "pix-copy-paste",
                                            "qr_code_base64": "encoded-qr",
                                        }
                                    },
                                },
                            ):
                                resposta = pagar_com_pix(
                                    checkout,
                                    BackgroundTasks(),
                                    self.session,
                                    usuario,
                                )
                        else:
                            checkout = PagamentoCartaoCreate(
                                **dados_checkout,
                                token="token-seguro",
                                installments=1,
                                payment_method_id="visa",
                            )
                            with patch(
                                "app.api.v1.pagamentos.criar_pagamento_cartao",
                                return_value={
                                    "id": "ORDER-CARD-FREE",
                                    "status": "pending",
                                },
                            ):
                                resposta = pagar_com_cartao(
                                    checkout,
                                    BackgroundTasks(),
                                    self.session,
                                    usuario,
                                )

                    self.assertEqual(resposta.valor_frete, 0.0)
                    self.assertEqual(resposta.total, 100.0)
                    pedido = self.session.query(Pedido).filter_by(
                        mp_payment_id=(
                            "ORDER-PIX-FREE"
                            if metodo == "pix"
                            else "ORDER-CARD-FREE"
                        )
                    ).one()
                    self.assertEqual(pedido.modalidade_frete, opcao_frete.nome)

    def test_card_decline_returns_gateway_detail_and_saves_failed_order(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=20.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=2,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao])
        self.session.commit()
        checkout = PagamentoCartaoCreate(
            itens=[{"variacao_id": variacao.id, "quantidade": 1}],
            cpf="52998224725",
            token="token-seguro",
            installments=1,
            payment_method_id="visa",
        )

        with patch("app.api.v1.pagamentos.validar_configuracao_mp"):
            with patch(
                "app.api.v1.pagamentos.criar_pagamento_cartao",
                return_value={
                    "id": "ORDER-CARD-DECLINED",
                    "status": "rejected",
                    "status_detail": "cc_rejected_other_reason",
                },
            ):
                with self.assertRaises(HTTPException) as erro:
                    pagar_com_cartao(
                        checkout,
                        BackgroundTasks(),
                        self.session,
                        usuario,
                    )

        self.assertEqual(erro.exception.status_code, 400)
        self.assertEqual(erro.exception.detail, "cc_rejected_other_reason")
        pedido = self.session.query(Pedido).filter_by(
            mp_payment_id="ORDER-CARD-DECLINED"
        ).one()
        self.assertEqual(pedido.status_pagamento, "failed")

    def test_card_gateway_validation_error_returns_real_message_as_422(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=20.0,
            imagem_capa="camisa.png",
            ativo=True,
            variacoes=[
                VariacaoProduto(tamanho=TamanhoEnum.M, estoque=2),
            ],
        )
        self.session.add_all([usuario, produto])
        self.session.commit()
        checkout = PagamentoCartaoCreate(
            itens=[
                {
                    "variacao_id": produto.variacoes[0].id,
                    "quantidade": 1,
                }
            ],
            cpf="52998224725",
            token="token-seguro",
            installments=1,
            payment_method_id="visa",
        )
        mensagem = "Mercado Pago respondeu HTTP 400. Invalid payer data."

        with patch("app.api.v1.pagamentos.validar_configuracao_mp"):
            with patch(
                "app.api.v1.pagamentos.criar_pagamento_cartao",
                side_effect=MercadoPagoAPIError(mensagem, status_code=400),
            ):
                with self.assertRaises(HTTPException) as erro:
                    pagar_com_cartao(
                        checkout,
                        BackgroundTasks(),
                        self.session,
                        usuario,
                    )

        self.assertEqual(erro.exception.status_code, 422)
        self.assertEqual(erro.exception.detail, mensagem)

    def test_payment_rejects_invalid_payer_email_and_incomplete_name(self):
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=20.0,
            imagem_capa="camisa.png",
            ativo=True,
            variacoes=[
                VariacaoProduto(tamanho=TamanhoEnum.M, estoque=2),
            ],
        )
        invalid_users = [
            Usuario(
                nome="Ana Silva",
                email="not-an-email",
                hashed_password="not-used",
            ),
            Usuario(
                nome="Ana",
                email="ana@example.com",
                hashed_password="not-used",
            ),
        ]
        self.session.add_all([produto, *invalid_users])
        self.session.commit()
        variacao_id = produto.variacoes[0].id
        checkout = PagamentoPixCreate(
            itens=[{"variacao_id": variacao_id, "quantidade": 1}],
            cpf="52998224725",
        )

        for usuario in invalid_users:
            with self.subTest(email=usuario.email, nome=usuario.nome):
                with self.assertRaises(HTTPException) as erro:
                    pagar_com_pix(
                        checkout,
                        BackgroundTasks(),
                        self.session,
                        usuario,
                    )
                self.assertEqual(erro.exception.status_code, 422)

        self.assertEqual(self.session.query(Pedido).count(), 0)

    def test_checkout_resolves_exact_product_and_size(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=10.0,
            desconto_percentual=0.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao_p = VariacaoProduto(
            tamanho=TamanhoEnum.P,
            estoque=5,
            produto=produto,
        )
        variacao_m = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=0,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao_p, variacao_m])
        self.session.commit()

        checkout = PagamentoPixCreate(
            itens=[
                {
                    "produto_id": produto.id,
                    "tamanho": "M",
                    "quantidade": 1,
                }
            ],
            cpf="52998224725",
        )
        with self.assertRaises(HTTPException) as erro:
            _criar_pedido(checkout, "pix", usuario, self.session)

        self.assertEqual(erro.exception.status_code, 409)
        self.assertIn("Estoque insuficiente", erro.exception.detail)
        self.assertEqual(variacao_p.estoque, 5)
        self.assertEqual(variacao_m.estoque, 0)

    def test_checkout_rejects_mismatched_variation_and_product_size(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=10.0,
            desconto_percentual=0.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        outro_produto = Produto(
            time_id=2,
            nome="Outra camisa",
            preco=10.0,
            desconto_percentual=0.0,
            imagem_capa="outra.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=5,
            produto=produto,
        )
        self.session.add_all([usuario, produto, outro_produto, variacao])
        self.session.commit()

        checkout = PagamentoPixCreate(
            itens=[
                {
                    "variacao_id": variacao.id,
                    "produto_id": outro_produto.id,
                    "tamanho": "M",
                    "quantidade": 1,
                }
            ],
            cpf="52998224725",
        )
        with self.assertRaises(HTTPException) as erro:
            _criar_pedido(checkout, "pix", usuario, self.session)

        self.assertEqual(erro.exception.status_code, 422)

    def test_approved_status_decrements_stock_only_once(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        outro_usuario = Usuario(
            nome="Bruno",
            email="bruno@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=10.0,
            desconto_percentual=0.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=5,
            produto=produto,
        )
        self.session.add_all([usuario, outro_usuario, produto, variacao])
        self.session.commit()
        checkout = PagamentoPixCreate(
            itens=[{"variacao_id": variacao.id, "quantidade": 2}],
            cpf="52998224725",
        )
        pedido = _criar_pedido(checkout, "pix", usuario, self.session)
        pedido.modalidade_frete = "PAC"
        pedido.prazo_entrega_dias = 1
        order_id = "ORDTST01M8AQV89XC3XMBZRN8QB33VHN"
        pedido.mp_payment_id = order_id
        pedido.status_pagamento = "approved"
        self.session.commit()

        with patch(
            "app.api.v1.pagamentos.consultar_pagamento",
            return_value={"status": "approved"},
        ) as consulta:
            with self.assertRaises(HTTPException) as erro:
                obter_status_pagamento(
                    order_id, BackgroundTasks(), self.session, outro_usuario
                )
            self.assertEqual(erro.exception.status_code, 404)
            consulta.assert_not_called()

            tarefas_email = BackgroundTasks()
            resultado = obter_status_pagamento(
                order_id, tarefas_email, self.session, usuario
            )
            self.assertEqual(resultado.status, "approved")
            self.assertEqual(variacao.estoque, 3)
            self.assertEqual(len(tarefas_email.tasks), 1)
            self.assertTrue(pedido.notificacao_pagamento_enfileirada)
            dados_email = tarefas_email.tasks[0].args[0]
            self.assertEqual(dados_email.modalidade_frete, "PAC")
            self.assertEqual(dados_email.prazo_entrega_dias, 1)
            self.assertIsNotNone(dados_email.data_pagamento)
            self.assertIsNotNone(dados_email.data_limite_entrega)

            consulta.assert_called_once_with(order_id)
            tarefas_duplicadas = BackgroundTasks()
            obter_status_pagamento(
                order_id, tarefas_duplicadas, self.session, usuario
            )
            self.assertEqual(variacao.estoque, 3)
            self.assertEqual(tarefas_duplicadas.tasks, [])

    def test_payment_status_returns_and_persists_orders_pix_data(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        self.session.add(usuario)
        self.session.commit()
        order_id = "ORDTST-PIX-STATUS"
        pedido = Pedido(
            usuario_id=usuario.id,
            total=25.5,
            metodo_pagamento="pix",
            status_pagamento="action_required",
            mp_payment_id=order_id,
        )
        self.session.add(pedido)
        self.session.commit()
        resposta_mercado_pago = {
            "id": order_id,
            "status": "action_required",
            "status_detail": "waiting_transfer",
            "transactions": {
                "payments": [
                    {
                        "id": "PAY-STATUS",
                        "payment_method": {
                            "id": "pix",
                            "type": "bank_transfer",
                            "qr_code": "status-pix-copy-paste",
                            "qr_code_base64": "status-encoded-qr",
                            "ticket_url": "https://mp.example/status-ticket",
                        },
                    }
                ]
            },
        }

        with patch(
            "app.api.v1.pagamentos.consultar_pagamento",
            return_value=resposta_mercado_pago,
        ):
            resposta = obter_status_pagamento(
                order_id,
                BackgroundTasks(),
                self.session,
                usuario,
            )

        payload = resposta.model_dump()
        self.assertEqual(payload["qr_code"], "status-pix-copy-paste")
        self.assertEqual(payload["qr_code_base64"], "status-encoded-qr")
        self.assertEqual(
            payload["ticket_url"],
            "https://mp.example/status-ticket",
        )
        pedido_salvo = self.session.query(Pedido).filter_by(id=pedido.id).one()
        self.assertEqual(pedido_salvo.pix_qr_code, "status-pix-copy-paste")
        self.assertEqual(pedido_salvo.pix_qr_code_base64, "status-encoded-qr")
        self.assertEqual(
            pedido_salvo.pix_ticket_url,
            "https://mp.example/status-ticket",
        )

    def test_card_immediate_approval_schedules_email_with_primitive_snapshot(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=10.0,
            desconto_percentual=0.0,
            imagem_capa="camisa.png",
            imagem_url="https://cdn.example.com/camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=5,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao])
        self.session.commit()

        checkout = PagamentoCartaoCreate(
            itens=[{"variacao_id": variacao.id, "quantidade": 2}],
            cpf="52998224725",
            token="token-seguro",
            installments=1,
            payment_method_id="visa",
            endereco_entrega="Rua das Flores, 123, Centro, São Paulo - SP",
            modalidade_frete="SEDEX",
            prazo_entrega_dias=2,
        )
        tarefas = BackgroundTasks()
        resposta_mp = {
            "id": "ORDER-CARD",
            "status": "approved",
            "transactions": {"payments": [{"id": "PAY-CARD"}]},
        }

        with patch("app.api.v1.pagamentos.validar_configuracao_mp"):
            with patch(
                "app.api.v1.pagamentos.criar_pagamento_cartao",
                return_value=resposta_mp,
            ):
                with patch(
                    "app.api.v1.pagamentos.enviar_notificacoes_pedido",
                    new_callable=AsyncMock,
                ) as enviar:
                    resposta = pagar_com_cartao(
                        checkout, tarefas, self.session, usuario
                    )
                    self.assertEqual(resposta.status, "approved")
                    self.assertEqual(len(tarefas.tasks), 1)
                    asyncio.run(tarefas())

        enviar.assert_awaited_once()
        dados_email = enviar.await_args.args[0]
        self.assertEqual(dados_email.pedido_id, resposta.pedido_id)
        self.assertEqual(dados_email.cliente_nome, "Ana Silva")
        self.assertEqual(dados_email.cliente_email, "ana@example.com")
        self.assertRegex(
            dados_email.data_hora_compra,
            r"\d{2}/\d{2}/\d{4} às \d{2}:\d{2}",
        )
        self.assertEqual(dados_email.metodo_pagamento, "Cartão de Crédito")
        self.assertEqual(dados_email.itens[0].nome, "Camisa")
        self.assertEqual(dados_email.itens[0].tamanho, "M")
        self.assertEqual(dados_email.itens[0].quantidade, 2)
        self.assertEqual(dados_email.itens[0].preco_unitario, 10.0)
        self.assertEqual(dados_email.itens[0].subtotal, 20.0)
        self.assertEqual(
            dados_email.itens[0].imagem_url,
            "https://cdn.example.com/camisa.png",
        )
        self.assertEqual(
            dados_email.endereco_entrega,
            "Rua das Flores, 123, Centro, São Paulo - SP",
        )
        self.assertEqual(dados_email.total, 20.0)
        self.assertEqual(dados_email.mp_transaction_id, "PAY-CARD")
        self.assertEqual(dados_email.transaction_id, "PAY-CARD")
        self.assertEqual(dados_email.modalidade_frete, "SEDEX")
        self.assertEqual(dados_email.prazo_entrega_dias, 2)
        self.assertEqual(dados_email.valor_frete, 0.0)
        self.assertRegex(
            dados_email.data_pagamento,
            r"\d{2}/\d{2}/\d{4} às \d{2}:\d{2}",
        )
        self.assertRegex(dados_email.data_limite_entrega, r"\d{2}/\d{2}/\d{4}")
        pedido_pago = self.session.query(Pedido).filter_by(
            mp_payment_id="ORDER-CARD"
        ).one()
        self.assertEqual(pedido_pago.modalidade_frete, "SEDEX")
        self.assertEqual(pedido_pago.prazo_entrega_dias, 2)
        self.assertEqual(pedido_pago.status_entrega, "aguardando_envio")
        self.assertIsNotNone(pedido_pago.data_pagamento)
        self.assertEqual(
            pedido_pago.data_limite_entrega - pedido_pago.data_pagamento,
            timedelta(days=2),
        )

    def test_card_pending_order_schedules_new_order_notifications(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=10.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=5,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao])
        self.session.commit()
        checkout = PagamentoCartaoCreate(
            itens=[{"variacao_id": variacao.id, "quantidade": 1}],
            cpf="52998224725",
            token="token-seguro",
            installments=1,
            payment_method_id="visa",
        )
        tarefas = BackgroundTasks()
        with patch("app.api.v1.pagamentos.validar_configuracao_mp"):
            with patch(
                "app.api.v1.pagamentos.criar_pagamento_cartao",
                return_value={"id": "ORDER-PENDING", "status": "pending"},
            ):
                with patch(
                    "app.api.v1.pagamentos.enviar_notificacoes_novo_pedido",
                    new_callable=AsyncMock,
                ) as enviar:
                    resposta = pagar_com_cartao(
                        checkout, tarefas, self.session, usuario
                    )
                    self.assertEqual(resposta.status, "pending")
                    self.assertEqual(len(tarefas.tasks), 1)
                    asyncio.run(tarefas())

        enviar.assert_awaited_once()
        dados_email = enviar.await_args.args[0]
        self.assertEqual(dados_email.pedido_id, resposta.pedido_id)
        self.assertEqual(dados_email.cliente_email, "ana@example.com")
        self.assertEqual(dados_email.itens[0].nome, "Camisa")

    def test_pix_immediate_approval_schedules_payment_notifications(self):
        usuario = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=10.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=5,
            produto=produto,
        )
        self.session.add_all([usuario, produto, variacao])
        self.session.commit()
        checkout = PagamentoPixCreate(
            itens=[{"variacao_id": variacao.id, "quantidade": 1}],
            cpf="52998224725",
        )
        tarefas = BackgroundTasks()
        resposta_gateway = {
            "id": "ORDER-PIX-APPROVED",
            "status": "approved",
            "transactions": {
                "payments": [
                    {
                        "id": "PAY-PIX-APPROVED",
                        "payment_method": {
                            "id": "pix",
                            "type": "bank_transfer",
                            "qr_code": "pix-copy-paste",
                            "qr_code_base64": "encoded-qr",
                            "external_resource_url": "https://mp.example/ticket",
                        },
                    }
                ]
            },
        }
        with patch("app.api.v1.pagamentos.validar_configuracao_mp"):
            with patch(
                "app.api.v1.pagamentos.criar_pagamento_pix",
                return_value=resposta_gateway,
            ):
                with patch(
                    "app.api.v1.pagamentos.enviar_notificacoes_pedido",
                    new_callable=AsyncMock,
                ) as enviar:
                    resposta = pagar_com_pix(
                        checkout, tarefas, self.session, usuario
                    )
                    self.assertEqual(resposta.status, "approved")
                    self.assertEqual(len(tarefas.tasks), 1)
                    asyncio.run(tarefas())

        enviar.assert_awaited_once()
        self.assertEqual(enviar.await_args.args[0].cliente_email, "ana@example.com")


if __name__ == "__main__":
    unittest.main()
