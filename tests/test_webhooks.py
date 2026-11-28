import hashlib
import hmac
import json
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.pagamentos import _criar_pedido
from app.api.webhooks import router as webhooks_router
from app.db.database import Base, get_db
from app.db.models import (
    Pedido,
    Produto,
    TamanhoEnum,
    Usuario,
    VariacaoProduto,
)
from app.schemas.pagamento import PagamentoPixCreate


class MercadoPagoWebhookTests(unittest.TestCase):
    secret = "local-webhook-test-secret"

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
        self.app.include_router(webhooks_router)

        def override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        self.app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(self.app)

        user = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password="not-used",
        )
        product = Produto(
            time_id=1,
            nome="Camisa",
            preco=10.0,
            desconto_percentual=0.0,
            imagem_capa="camisa.png",
            ativo=True,
        )
        variation = VariacaoProduto(
            tamanho=TamanhoEnum.M,
            estoque=5,
            produto=product,
        )
        self.session.add_all([user, product, variation])
        self.session.commit()
        checkout = PagamentoPixCreate(
            itens=[{"variacao_id": variation.id, "quantidade": 2}],
            cpf="52998224725",
        )
        self.pedido = _criar_pedido(checkout, "pix", user, self.session)
        self.variation_id = variation.id

    def tearDown(self):
        self.client.close()
        self.session.close()
        self.engine.dispose()

    def _signed_headers(self, data_id, request_id="request-test-123"):
        timestamp = "1704908010"
        signed_id = data_id.lower() if data_id.isalnum() else data_id
        manifest = f"id:{signed_id};request-id:{request_id};ts:{timestamp};"
        signature = hmac.new(
            self.secret.encode(),
            manifest.encode(),
            hashlib.sha256,
        ).hexdigest()
        return {
            "x-signature": f"ts={timestamp},v1={signature}",
            "x-request-id": request_id,
        }

    def test_exact_webhook_path_requires_valid_signature(self):
        with patch.dict("os.environ", {"MP_WEBHOOK_SECRET": self.secret}):
            response = self.client.post(
                "/api/webhooks/mercadopago?type=orders&data.id=ORDABC",
                json={"type": "order", "data": {"id": "ORDABC"}},
                headers={
                    "x-signature": "ts=1,v1=invalid",
                    "x-request-id": "request-1",
                },
            )

        self.assertEqual(response.status_code, 401)

    def test_missing_secret_fails_closed(self):
        with patch.dict("os.environ", {}, clear=True):
            response = self.client.post(
                "/api/webhooks/mercadopago?type=order&data.id=ORD1",
                json={"data": {"id": "ORD1"}},
                headers=self._signed_headers("ORD1"),
            )

        self.assertEqual(response.status_code, 503)

    def test_order_notification_approves_order_and_decrements_stock_once(self):
        order_id = "ORDABC123"
        self.pedido.mp_payment_id = order_id
        self.session.commit()
        event = {
            "type": "order",
            "data": {"id": order_id},
        }
        order_resource = {
            "id": order_id,
            "external_reference": str(self.pedido.id),
            "status": "processed",
            "transactions": {"payments": [{"id": "PAY123"}]},
        }

        with patch.dict("os.environ", {"MP_WEBHOOK_SECRET": self.secret}):
            with patch(
                "app.api.webhooks.consultar_order",
                return_value=order_resource,
            ) as get_order:
                first_response = self.client.post(
                    "/api/webhooks/mercadopago?type=orders",
                    content=json.dumps(event),
                    headers=self._signed_headers(order_id),
                )
                second_response = self.client.post(
                    "/api/webhooks/mercadopago?type=orders&data.id=ORDABC123",
                    content=json.dumps(event),
                    headers=self._signed_headers(order_id, "request-test-456"),
                )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(first_response.json()["updated"], True)
        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(second_response.json()["updated"], False)
        self.assertEqual(get_order.call_count, 2)

        self.session.expire_all()
        pedido = self.session.query(Pedido).filter_by(id=self.pedido.id).one()
        variacao = self.session.get(VariacaoProduto, self.variation_id)
        self.assertEqual(pedido.status_pagamento, "approved")
        self.assertEqual(pedido.mp_transaction_id, "PAY123")
        self.assertTrue(pedido.estoque_baixado)
        self.assertEqual(variacao.estoque, 3)

    def test_refund_after_approval_marks_order_cancelled(self):
        order_id = "ORD-REFUND"
        self.pedido.mp_payment_id = order_id
        self.pedido.status_pagamento = "approved"
        self.pedido.estoque_baixado = True
        self.session.get(VariacaoProduto, self.variation_id).estoque = 3
        self.session.commit()

        with patch.dict("os.environ", {"MP_WEBHOOK_SECRET": self.secret}):
            with patch(
                "app.api.webhooks.consultar_order",
                return_value={
                    "id": order_id,
                    "external_reference": str(self.pedido.id),
                    "status": "refunded",
                },
            ):
                response = self.client.post(
                    f"/api/webhooks/mercadopago?type=order&data.id={order_id}",
                    json={"type": "order", "data": {"id": order_id}},
                    headers=self._signed_headers(order_id),
                )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["updated"])
        self.session.expire_all()
        pedido = self.session.query(Pedido).filter_by(id=self.pedido.id).one()
        self.assertEqual(pedido.status_pagamento, "cancelled")
        self.assertEqual(
            self.session.get(VariacaoProduto, self.variation_id).estoque,
            3,
        )

    def test_payment_event_finds_order_by_external_reference(self):
        payment_id = "PAY123"
        resource = {
            "id": payment_id,
            "external_reference": str(self.pedido.id),
            "status": "approved",
        }
        with patch.dict("os.environ", {"MP_WEBHOOK_SECRET": self.secret}):
            with patch(
                "app.api.webhooks.consultar_pagamento_legado",
                return_value=resource,
            ) as get_payment:
                response = self.client.post(
                    f"/api/webhooks/mercadopago?type=payment&data.id={payment_id}",
                    json={"type": "payment", "data": {"id": payment_id}},
                    headers=self._signed_headers(payment_id),
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["updated"], True)
        get_payment.assert_called_once_with(payment_id)
        self.session.expire_all()
        pedido = self.session.query(Pedido).filter_by(id=self.pedido.id).one()
        self.assertEqual(pedido.status_pagamento, "approved")
        self.assertEqual(pedido.mp_transaction_id, payment_id)


if __name__ == "__main__":
    unittest.main()
