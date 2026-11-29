import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.v1.pagamentos import (
    _criar_pedido,
    obter_status_pagamento,
    pagar_com_cartao,
)
from app.db.database import Base
from app.db.models import (
    Produto,
    TamanhoEnum,
    Usuario,
    VariacaoProduto,
)
from app.schemas.pagamento import PagamentoCartaoCreate, PagamentoPixCreate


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

            consulta.assert_called_once_with(order_id)
            tarefas_duplicadas = BackgroundTasks()
            obter_status_pagamento(
                order_id, tarefas_duplicadas, self.session, usuario
            )
            self.assertEqual(variacao.estoque, 3)
            self.assertEqual(tarefas_duplicadas.tasks, [])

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
            dados_email.endereco_entrega,
            "Rua das Flores, 123, Centro, São Paulo - SP",
        )
        self.assertEqual(dados_email.total, 20.0)
        self.assertEqual(dados_email.mp_transaction_id, "PAY-CARD")


if __name__ == "__main__":
    unittest.main()
