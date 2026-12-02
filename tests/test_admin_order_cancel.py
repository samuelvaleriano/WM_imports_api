import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.admin import router as admin_router
from app.api.v1.produtos import router as produtos_router
from app.api.v1.pagamentos import _baixar_estoque
from app.core.security import require_admin
from app.db.database import Base, get_db
from app.db.models import (
    ItemPedido,
    Pedido,
    Produto,
    TamanhoEnum,
    Usuario,
    VariacaoProduto,
)


class AdminOrderCancellationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False)
        self.session = self.Session()
        self.admin = Usuario(
            nome="Admin WM",
            email="admin@example.com",
            hashed_password="not-used",
            role="admin",
        )
        self.customer = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        self.product = Produto(
            time_id=1,
            nome="Camisa Home",
            preco=100,
            imagem_capa="capa.png",
            imagem_url="https://cdn.example.com/camisa-home.webp",
            estoque=11,
            ativo=True,
        )
        self.variation_p = VariacaoProduto(
            tamanho=TamanhoEnum.P,
            estoque=4,
            produto=self.product,
        )
        self.variation_m = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=7,
            produto=self.product,
        )
        self.session.add_all(
            [
                self.admin,
                self.customer,
                self.product,
                self.variation_p,
                self.variation_m,
            ]
        )
        self.session.commit()

        self.app = FastAPI()
        self.app.include_router(admin_router, prefix="/api/v1")
        self.app.include_router(produtos_router, prefix="/api/v1")

        def override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        self.app.dependency_overrides[get_db] = override_get_db
        self.app.dependency_overrides[require_admin] = lambda: self.admin
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.session.close()
        self.engine.dispose()

    def criar_pedido(
        self,
        *,
        status_pagamento="approved",
        status_entrega="enviado",
        email_cancelamento_enviado=False,
        estoque_baixado=None,
    ):
        pago = status_pagamento == "approved"
        pedido = Pedido(
            usuario_id=self.customer.id,
            total=300,
            valor_frete=20,
            metodo_pagamento="pix",
            status_pagamento=status_pagamento,
            status_entrega=status_entrega,
            data_pagamento=datetime.now(timezone.utc) if pago else None,
            estoque_baixado=pago if estoque_baixado is None else estoque_baixado,
            email_cancelamento_enviado=email_cancelamento_enviado,
            endereco_entrega="Rua das Flores, 123",
        )
        self.session.add(pedido)
        self.session.flush()
        pedido.itens.extend(
            [
                ItemPedido(
                    variacao_id=self.variation_p.id,
                    produto_id=self.product.id,
                    produto_nome=self.product.nome,
                    tamanho="P",
                    quantidade=2,
                    preco_unitario=100,
                ),
                ItemPedido(
                    variacao_id=self.variation_m.id,
                    produto_id=self.product.id,
                    produto_nome=self.product.nome,
                    tamanho="M",
                    quantidade=1,
                    preco_unitario=100,
                ),
            ]
        )
        self.session.commit()
        return pedido

    def test_paid_order_cancel_restocks_and_schedules_snapshot_emails(self):
        pedido = self.criar_pedido()
        with patch(
            "app.api.v1.admin.enviar_notificacoes_cancelamento",
            new_callable=AsyncMock,
        ) as enviar:
            response = self.client.post(
                f"/api/v1/admin/pedidos/{pedido.id}/cancelar",
                json={"motivo_cancelamento": "  Cliente desistiu  "},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "cancelado")
        self.assertEqual(response.json()["motivo_cancelamento"], "Cliente desistiu")
        self.assertTrue(response.json()["email_cancelamento_enviado"])
        self.assertIsNotNone(response.json()["data_cancelamento"])

        self.session.expire_all()
        salvo = self.session.get(Pedido, pedido.id)
        self.assertEqual(salvo.status_pagamento, "cancelled")
        self.assertFalse(salvo.estoque_baixado)
        self.assertEqual(self.session.get(VariacaoProduto, self.variation_p.id).estoque, 6)
        self.assertEqual(self.session.get(VariacaoProduto, self.variation_m.id).estoque, 8)

        enviar.assert_awaited_once()
        snapshot = enviar.await_args.args[0]
        self.assertEqual(snapshot.pedido_id, pedido.id)
        self.assertEqual(snapshot.cliente_nome, "Ana Silva")
        self.assertEqual(snapshot.cliente_email, "ana@example.com")
        self.assertEqual(snapshot.motivo_cancelamento, "Cliente desistiu")
        self.assertTrue(snapshot.pagamento_realizado)
        self.assertTrue(snapshot.estoque_devolvido)
        self.assertEqual(snapshot.itens[0].quantidade, 2)
        self.assertEqual(
            snapshot.itens[0].imagem_url,
            "https://cdn.example.com/camisa-home.webp",
        )

    def test_cancelled_and_delivered_orders_are_rejected(self):
        cancelled = self.criar_pedido(status_pagamento="cancelled")
        response_cancelled = self.client.post(
            f"/api/v1/admin/pedidos/{cancelled.id}/cancelar"
        )
        self.assertEqual(response_cancelled.status_code, 400)
        self.assertEqual(response_cancelled.json()["detail"], "Pedido já está cancelado")

        delivered = self.criar_pedido(status_entrega="entregue")
        response_delivered = self.client.post(
            f"/api/v1/admin/pedidos/{delivered.id}/cancelar"
        )
        self.assertEqual(response_delivered.status_code, 400)
        self.assertEqual(
            response_delivered.json()["detail"],
            "Não é possível cancelar um pedido que já foi entregue",
        )

    def test_missing_order_returns_404(self):
        response = self.client.post("/api/v1/admin/pedidos/999/cancelar")

        self.assertEqual(response.status_code, 404)

    def test_cancelled_payment_is_removed_from_dashboard_and_monthly_revenue(self):
        pedido = self.criar_pedido()
        with patch(
            "app.api.v1.admin.enviar_notificacoes_cancelamento",
            new_callable=AsyncMock,
        ):
            cancelamento = self.client.post(
                f"/api/v1/admin/pedidos/{pedido.id}/cancelar"
            )
        self.assertEqual(cancelamento.status_code, 200)

        resumo = self.client.get("/api/v1/admin/dashboard/resumo").json()
        self.assertEqual(resumo["total_vendas_pagas"], 0)
        self.assertEqual(resumo["pedidos_pendentes_envio"], 0)
        self.assertEqual(resumo["pedidos_enviados"], 0)
        self.assertEqual(resumo["faturamento_mes_atual"], 0)

        agora = datetime.now(timezone.utc)
        faturamento = self.client.get(
            "/api/v1/admin/dashboard/faturamento-mensal",
            params={"ano": agora.year, "mes": agora.month},
        )
        self.assertEqual(faturamento.status_code, 200)
        self.assertEqual(faturamento.json()[0]["total_faturado"], 0)
        self.assertEqual(faturamento.json()[0]["quantidade_pedidos"], 0)

    def test_cancelling_unpaid_order_does_not_change_stock_and_body_is_optional(self):
        pedido = self.criar_pedido(status_pagamento="pending")
        with patch(
            "app.api.v1.admin.enviar_notificacoes_cancelamento",
            new_callable=AsyncMock,
        ):
            response = self.client.post(
                f"/api/v1/admin/pedidos/{pedido.id}/cancelar"
            )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["motivo_cancelamento"])
        self.assertEqual(
            self.session.get(VariacaoProduto, self.variation_p.id).estoque,
            4,
        )
        self.assertEqual(
            self.session.get(VariacaoProduto, self.variation_m.id).estoque,
            7,
        )

    def test_cancellation_email_is_not_scheduled_twice(self):
        pedido = self.criar_pedido(email_cancelamento_enviado=True)
        with patch(
            "app.api.v1.admin.enviar_notificacoes_cancelamento",
            new_callable=AsyncMock,
        ) as enviar:
            response = self.client.post(
                f"/api/v1/admin/pedidos/{pedido.id}/cancelar"
            )

        self.assertEqual(response.status_code, 200)
        enviar.assert_not_awaited()

    def test_cancellation_does_not_reactivate_manually_archived_product(self):
        pedido = self.criar_pedido()
        self.product.ativo = False
        self.product.inativo_por_estoque = False
        self.session.commit()

        with patch(
            "app.api.v1.admin.enviar_notificacoes_cancelamento",
            new_callable=AsyncMock,
        ):
            response = self.client.post(
                f"/api/v1/admin/pedidos/{pedido.id}/cancelar"
            )

        self.assertEqual(response.status_code, 200)
        self.session.refresh(self.product)
        self.assertFalse(self.product.ativo)

    def test_sold_out_product_restores_size_total_and_catalog_availability(self):
        self.variation_p.estoque = 2
        self.variation_m.estoque = 1
        self.product.estoque = 3
        self.session.commit()
        pedido = self.criar_pedido(estoque_baixado=False)
        _baixar_estoque(pedido, self.session)
        self.session.commit()

        self.session.refresh(self.product)
        self.assertEqual(self.variation_p.estoque, 0)
        self.assertEqual(self.variation_m.estoque, 0)
        self.assertEqual(self.product.estoque, 0)
        self.assertFalse(self.product.ativo)
        self.assertTrue(self.product.inativo_por_estoque)
        self.assertEqual(self.client.get("/api/v1/produtos/").json(), [])

        with patch(
            "app.api.v1.admin.enviar_notificacoes_cancelamento",
            new_callable=AsyncMock,
        ):
            response = self.client.post(
                f"/api/v1/admin/pedidos/{pedido.id}/cancelar"
            )

        self.assertEqual(response.status_code, 200)
        self.session.expire_all()
        produto = self.session.get(Produto, self.product.id)
        self.assertEqual(self.session.get(VariacaoProduto, self.variation_p.id).estoque, 2)
        self.assertEqual(self.session.get(VariacaoProduto, self.variation_m.id).estoque, 1)
        self.assertEqual(produto.estoque, 3)
        self.assertTrue(produto.ativo)
        self.assertFalse(produto.inativo_por_estoque)

        produtos = self.client.get("/api/v1/produtos/").json()
        self.assertEqual([produto["id"] for produto in produtos], [self.product.id])
        self.assertEqual(produtos[0]["estoque"], 3)
        stats = self.client.get("/api/v1/admin/dashboard/stats").json()
        self.assertEqual(stats["activeProducts"], 1)
        self.assertEqual(stats["totalStock"], 3)


if __name__ == "__main__":
    unittest.main()
