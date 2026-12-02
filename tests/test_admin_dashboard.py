import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.admin import router as admin_router
from app.api.v1.pagamentos import router as pagamentos_router
from app.core.security import create_access_token
from app.db.database import Base, get_db
from app.db.models import (
    ItemPedido,
    Pedido,
    Produto,
    TamanhoEnum,
    Usuario,
    VariacaoProduto,
)


class AdminDashboardTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.session = self.Session()
        self.admin = Usuario(
            nome="Admin WM",
            email="admin@example.com",
            hashed_password="not-used",
            role="admin",
        )
        self.cliente = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        self.produto = Produto(
            time_id=1,
            nome="Camisa Home",
            preco=50,
            imagem_capa="capa.png",
            imagem_url="https://cdn.example.com/camisa-home.webp",
            ativo=True,
        )
        self.variacao = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=10,
            produto=self.produto,
        )
        self.session.add_all([self.admin, self.cliente, self.produto])
        self.session.commit()

        self.app = FastAPI()
        self.app.include_router(admin_router, prefix="/api/v1")
        self.app.include_router(pagamentos_router, prefix="/api/v1")

        def override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        self.app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(self.app)
        token = create_access_token({"sub": self.admin.email})
        self.admin_headers = {"Authorization": f"Bearer {token}"}
        cliente_token = create_access_token({"sub": self.cliente.email})
        self.cliente_headers = {"Authorization": f"Bearer {cliente_token}"}

    def tearDown(self):
        self.client.close()
        self.session.close()
        self.engine.dispose()

    def criar_pedido(
        self,
        *,
        total=50.0,
        status_pagamento="approved",
        status_entrega="aguardando_envio",
        data_pagamento=None,
        data_limite_entrega=None,
        prazo_entrega_dias=None,
        modalidade_frete="PAC",
        mp_payment_id=None,
    ):
        pedido = Pedido(
            usuario_id=self.cliente.id,
            total=total,
            metodo_pagamento="pix",
            status_pagamento=status_pagamento,
            status_entrega=status_entrega,
            data_pagamento=data_pagamento,
            data_limite_entrega=data_limite_entrega,
            prazo_entrega_dias=prazo_entrega_dias,
            modalidade_frete=modalidade_frete,
            mp_payment_id=mp_payment_id,
            endereco_entrega="Rua das Flores, 123",
        )
        self.session.add(pedido)
        self.session.flush()
        self.session.add(
            ItemPedido(
                pedido_id=pedido.id,
                variacao_id=self.variacao.id,
                produto_id=self.produto.id,
                produto_nome=self.produto.nome,
                tamanho="M",
                quantidade=1,
                preco_unitario=total,
            )
        )
        self.session.commit()
        return pedido

    def test_dashboard_summary_counts_paid_delivery_and_current_month_revenue(self):
        agora = datetime.now(timezone.utc)
        mes_anterior = agora.replace(day=1) - timedelta(days=1)
        self.criar_pedido(total=30, data_pagamento=agora)
        self.criar_pedido(
            total=70,
            status_entrega="enviado",
            data_pagamento=agora,
        )
        self.criar_pedido(total=100, data_pagamento=mes_anterior)
        self.criar_pedido(
            total=200,
            status_pagamento="pending",
            data_pagamento=None,
        )

        response = self.client.get(
            "/api/v1/admin/dashboard/resumo",
            headers=self.admin_headers,
        )

        self.assertEqual(response.status_code, 200)
        resumo = response.json()
        self.assertEqual(resumo["pedidos_pendentes_envio"], 2)
        self.assertEqual(resumo["pedidos_enviados"], 1)
        self.assertEqual(resumo["total_vendas_pagas"], 3)
        self.assertEqual(resumo["faturamento_mes_atual"], 100.0)

    def test_monthly_revenue_groups_only_paid_orders_and_can_filter_month(self):
        ano = datetime.now(timezone.utc).year
        self.criar_pedido(
            total=40,
            data_pagamento=datetime(ano, 1, 15, tzinfo=timezone.utc),
        )
        self.criar_pedido(
            total=60,
            data_pagamento=datetime(ano, 1, 27, tzinfo=timezone.utc),
        )
        self.criar_pedido(
            total=90,
            data_pagamento=datetime(ano, 2, 10, tzinfo=timezone.utc),
        )
        self.criar_pedido(
            total=500,
            status_pagamento="pending",
            data_pagamento=None,
        )

        response = self.client.get(
            "/api/v1/admin/dashboard/faturamento-mensal",
            headers=self.admin_headers,
        )
        janeiro = response.json()[0]
        fevereiro = response.json()[1]
        self.assertEqual(response.status_code, 200)
        self.assertEqual(janeiro, {
            "mes": 1,
            "ano": ano,
            "label": f"Jan/{ano}",
            "total_faturado": 100.0,
            "quantidade_pedidos": 2,
        })
        self.assertEqual(fevereiro["total_faturado"], 90.0)
        self.assertEqual(fevereiro["quantidade_pedidos"], 1)

        filtered = self.client.get(
            f"/api/v1/admin/dashboard/faturamento-mensal?ano={ano}&mes=2",
            headers=self.admin_headers,
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(len(filtered.json()), 1)
        self.assertEqual(filtered.json()[0]["mes"], 2)

    def test_order_filters_include_customer_and_item_thumbnail(self):
        agora = datetime.now(timezone.utc)
        pedido = self.criar_pedido(
            data_pagamento=agora,
            data_limite_entrega=agora + timedelta(days=4),
        )
        pedido_prazo_proximo = self.criar_pedido(
            data_pagamento=agora,
            data_limite_entrega=agora + timedelta(days=1),
        )
        self.criar_pedido(
            status_pagamento="pending",
            data_pagamento=None,
        )

        response = self.client.get(
            "/api/v1/admin/pedidos"
            "?status=pago&status_entrega=aguardando_envio&busca=Ana",
            headers=self.admin_headers,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item["id"] for item in response.json()],
            [pedido_prazo_proximo.id, pedido.id],
        )
        resultado = response.json()[0]
        self.assertEqual(resultado["id"], pedido_prazo_proximo.id)
        self.assertEqual(resultado["status"], "pago")
        self.assertEqual(resultado["cliente"]["nome"], "Ana Silva")
        self.assertEqual(resultado["cliente"]["email"], "ana@example.com")
        self.assertEqual(
            resultado["itens"][0]["imagem_url"],
            "https://cdn.example.com/camisa-home.webp",
        )
        self.assertEqual(resultado["itens"][0]["produto_id"], self.produto.id)
        self.assertEqual(resultado["modalidade_frete"], "PAC")

    def test_status_confirmation_sets_utc_payment_date_and_delivery_deadline(self):
        pedido = self.criar_pedido(
            status_pagamento="pending",
            data_pagamento=None,
            prazo_entrega_dias=4,
            mp_payment_id="PAYMENT-DEADLINE",
        )
        payment_time = datetime.now(timezone.utc)
        with patch(
            "app.api.v1.pagamentos.consultar_pagamento",
            return_value={"status": "approved"},
        ), patch(
            "app.api.v1.pagamentos.enviar_notificacoes_pedido",
            new_callable=AsyncMock,
        ):
            response = self.client.get(
                f"/api/v1/pagamentos/{pedido.mp_payment_id}/status",
                headers={"Authorization": f"Bearer {create_access_token({'sub': self.cliente.email})}"},
            )

        self.assertEqual(response.status_code, 200)
        self.session.expire_all()
        salvo = self.session.get(Pedido, pedido.id)
        self.assertEqual(salvo.status_entrega, "aguardando_envio")
        self.assertIsNotNone(salvo.data_pagamento)
        self.assertGreaterEqual(
            salvo.data_pagamento.replace(tzinfo=timezone.utc),
            payment_time,
        )
        self.assertEqual(
            salvo.data_limite_entrega - salvo.data_pagamento,
            timedelta(days=4),
        )

    def test_delivery_transitions_are_sequential_and_record_timestamps(self):
        pedido = self.criar_pedido(data_pagamento=datetime.now(timezone.utc))
        pedido_pendente = self.criar_pedido(
            status_pagamento="pending",
            data_pagamento=None,
        )
        pagamento_pendente = self.client.patch(
            f"/api/v1/admin/pedidos/{pedido_pendente.id}/status-entrega",
            headers=self.admin_headers,
            json={"status_entrega": "enviado"},
        )
        self.assertEqual(pagamento_pendente.status_code, 409)

        enviado = self.client.patch(
            f"/api/v1/admin/pedidos/{pedido.id}/status-entrega",
            headers=self.admin_headers,
            json={"status_entrega": "enviado"},
        )
        self.assertEqual(enviado.status_code, 200)
        self.assertEqual(enviado.json()["status_entrega"], "enviado")
        self.assertIsNotNone(enviado.json()["data_envio"])

        entregue = self.client.patch(
            f"/api/v1/admin/pedidos/{pedido.id}/status-entrega",
            headers=self.admin_headers,
            json={"status_entrega": "entregue"},
        )
        self.assertEqual(entregue.status_code, 200)
        self.assertEqual(entregue.json()["status_entrega"], "entregue")
        self.assertIsNotNone(entregue.json()["data_entrega"])
        self.assertIsNotNone(entregue.json()["data_envio"])

        invalid_transition = self.client.patch(
            f"/api/v1/admin/pedidos/{pedido.id}/status-entrega",
            headers=self.admin_headers,
            json={"status_entrega": "enviado"},
        )
        self.assertEqual(invalid_transition.status_code, 409)

    def test_dashboard_and_delivery_routes_require_admin_or_lojista(self):
        response = self.client.get(
            "/api/v1/admin/dashboard/resumo",
            headers=self.cliente_headers,
        )

        self.assertEqual(response.status_code, 403)
        self.admin.role = "lojista"
        self.session.commit()
        lojista_response = self.client.get(
            "/api/v1/admin/dashboard/resumo",
            headers=self.admin_headers,
        )
        self.assertEqual(lojista_response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
