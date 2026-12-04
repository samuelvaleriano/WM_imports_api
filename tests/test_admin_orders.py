import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.admin import router as admin_router
from app.core.security import require_admin
from app.db.database import Base, get_db
from app.db.models import ItemPedido, Pedido, Produto, Usuario


class AdminOrderTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.session = self.Session()
        self.app = FastAPI()
        self.app.include_router(admin_router, prefix="/api/v1")
        self.admin = Usuario(
            nome="Admin",
            email="admin@example.com",
            hashed_password="not-used",
            role="admin",
        )

        def override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        self.app.dependency_overrides[get_db] = override_get_db
        self.app.dependency_overrides[require_admin] = lambda: self.admin
        self.client = TestClient(self.app)

        self.customer = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        self.product = Produto(
            time_id=1,
            nome="Camisa de teste",
            preco=100,
            imagem_capa="https://cdn.example.com/camisa.jpg",
            imagem_url="https://cdn.example.com/camisa.jpg",
            ativo=True,
        )
        self.session.add_all([self.admin, self.customer, self.product])
        self.session.flush()
        self.pedido = Pedido(
            usuario_id=self.customer.id,
            total=120,
            valor_frete=20,
            metodo_pagamento="pix",
            status_pagamento="approved",
            status_entrega="aguardando_envio",
            modalidade_frete="Expresso (SEDEX)",
            prazo_entrega_dias=3,
            data_pagamento=datetime.now(timezone.utc),
            data_limite_entrega=datetime.now(timezone.utc) + timedelta(days=3),
            endereco_entrega="Rua das Flores, 123 - São Paulo/SP",
            itens=[
                ItemPedido(
                    variacao_id=1,
                    produto_id=self.product.id,
                    produto_nome=self.product.nome,
                    tamanho="M",
                    quantidade=1,
                    preco_unitario=100,
                )
            ],
        )
        self.session.add(self.pedido)
        self.session.commit()
        self.session.refresh(self.pedido)

    def tearDown(self):
        self.client.close()
        self.session.close()
        self.engine.dispose()

    def test_orders_include_customer_address_shipping_and_product_thumbnail(self):
        response = self.client.get(
            "/api/v1/admin/pedidos",
            params={
                "status": "pago",
                "status_entrega": "aguardando_envio",
            },
        )

        self.assertEqual(response.status_code, 200)
        order = response.json()[0]
        self.assertEqual(order["cliente"]["nome"], "Ana Silva")
        self.assertEqual(order["endereco_entrega"], "Rua das Flores, 123 - São Paulo/SP")
        self.assertEqual(order["modalidade_frete"], "Expresso (SEDEX)")
        self.assertEqual(order["prazo_entrega_dias"], 3)
        self.assertEqual(order["valor_frete"], 20)
        self.assertEqual(
            order["itens"][0]["imagem_url"],
            "https://cdn.example.com/camisa.jpg",
        )

    def test_delivery_status_transitions_persist_and_update_dashboard_counts(self):
        shipped = self.client.patch(
            f"/api/v1/admin/pedidos/{self.pedido.id}/status-entrega",
            json={"status_entrega": "enviado"},
        )
        self.assertEqual(shipped.status_code, 200)
        self.assertEqual(shipped.json()["status_entrega"], "enviado")
        self.assertIsNotNone(shipped.json()["data_envio"])

        delivered = self.client.patch(
            f"/api/v1/admin/pedidos/{self.pedido.id}/status-entrega",
            json={"status_entrega": "entregue"},
        )
        self.assertEqual(delivered.status_code, 200)
        self.assertEqual(delivered.json()["status_entrega"], "entregue")
        self.assertIsNotNone(delivered.json()["data_entrega"])

        self.session.expire_all()
        self.assertEqual(self.session.get(Pedido, self.pedido.id).status_entrega, "entregue")

        summary = self.client.get("/api/v1/admin/dashboard/resumo")
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.json()["pedidos_pendentes_envio"], 0)
        self.assertEqual(summary.json()["pedidos_enviados"], 1)
        self.assertEqual(summary.json()["pedidos_entregues"], 1)
        self.assertEqual(summary.json()["quantidade_vendas"], 1)

    def test_delivery_cannot_skip_shipping(self):
        response = self.client.patch(
            f"/api/v1/admin/pedidos/{self.pedido.id}/status-entrega",
            json={"status_entrega": "entregue"},
        )

        self.assertEqual(response.status_code, 409)

    def test_delivery_status_change_schedules_customer_notification(self):
        with patch(
            "app.api.v1.admin.enviar_notificacao_status_pedido",
            new_callable=AsyncMock,
        ) as enviar:
            response = self.client.patch(
                f"/api/v1/admin/pedidos/{self.pedido.id}/status-entrega",
                json={"status_entrega": "enviado"},
            )

        self.assertEqual(response.status_code, 200)
        enviar.assert_awaited_once()
        dados_email = enviar.await_args.args[0]
        self.assertEqual(dados_email.pedido_id, self.pedido.id)
        self.assertEqual(dados_email.cliente_email, "ana@example.com")
        self.assertEqual(dados_email.status_entrega, "enviado")

    def test_order_detail_and_monthly_revenue_are_database_backed(self):
        detail = self.client.get(f"/api/v1/admin/pedidos/{self.pedido.id}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["id"], self.pedido.id)

        now = datetime.now(timezone.utc)
        revenue = self.client.get(
            "/api/v1/admin/dashboard/faturamento-mensal",
            params={"ano": now.year},
        )
        self.assertEqual(revenue.status_code, 200)
        self.assertEqual(len(revenue.json()), 12)
        current_month = next(
            month for month in revenue.json() if month["mes"] == now.month
        )
        self.assertEqual(current_month["total_faturado"], 120)
        self.assertEqual(current_month["quantidade_pedidos"], 1)


if __name__ == "__main__":
    unittest.main()
