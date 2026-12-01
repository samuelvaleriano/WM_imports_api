import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.frete import router as frete_router
from app.api.v1.pagamentos import router as pagamentos_router


class FreteTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(frete_router, prefix="/api/v1")
        self.app.include_router(pagamentos_router, prefix="/api/v1")
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()

    def test_post_calculate_returns_economic_and_express_options(self):
        response = self.client.post(
            "/api/v1/frete/calcular",
            json={
                "cep": "01001-000",
                "subtotal": 50,
                "quantidade_itens": 2,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "cep": "01001000",
                "opcoes": [
                    {
                        "id": "pac",
                        "nome": "Econômico (PAC)",
                        "prazo_dias": 7,
                        "valor": 18.9,
                    },
                    {
                        "id": "sedex",
                        "nome": "Expresso (SEDEX)",
                        "prazo_dias": 2,
                        "valor": 29.9,
                    },
                ],
            },
        )

    def test_openapi_exposes_checkout_paths_and_request_fields(self):
        openapi = self.app.openapi()

        freight = openapi["paths"]["/api/v1/frete/calcular"]["post"]
        freight_request = freight["requestBody"]["content"]["application/json"][
            "schema"
        ]["$ref"].split("/")[-1]
        self.assertIn(
            "quantidade_itens",
            openapi["components"]["schemas"][freight_request]["properties"],
        )
        self.assertIn(
            "opcoes",
            openapi["components"]["schemas"]["CalcularFreteResponse"]["properties"],
        )

        for path, response_name in (
            ("/api/v1/pagamentos/pix", "PagamentoPixResponse"),
            ("/api/v1/pagamentos/cartao", "PagamentoCartaoResponse"),
        ):
            operation = openapi["paths"][path]["post"]
            request_name = operation["requestBody"]["content"][
                "application/json"
            ]["schema"]["$ref"].split("/")[-1]
            request_fields = openapi["components"]["schemas"][request_name][
                "properties"
            ]
            for field in (
                "valor_total",
                "total",
                "amount",
                "nome",
                "subtotal",
                "valor_frete",
                "frete_opcao",
                "cep",
            ):
                self.assertIn(field, request_fields)
            response_fields = openapi["components"]["schemas"][response_name][
                "properties"
            ]
            self.assertIn("pedido_id", response_fields)
            self.assertIn("status", response_fields)
        pix_fields = openapi["components"]["schemas"]["PagamentoPixResponse"][
            "properties"
        ]
        self.assertIn("qr_code", pix_fields)
        self.assertIn("qr_code_base64", pix_fields)
        card_fields = openapi["components"]["schemas"]["PagamentoCartaoResponse"][
            "properties"
        ]
        self.assertIn("mensagem", card_fields)

    def test_get_route_strips_cep_and_free_shipping_threshold(self):
        with patch.dict(os.environ, {"FRETE_GRATIS_MINIMO": "100"}):
            response = self.client.get(
                "/api/v1/frete/?cep=01001-000&subtotal=100"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual([opcao["valor"] for opcao in response.json()], [0, 0])

    def test_invalid_cep_returns_friendly_422(self):
        response = self.client.post(
            "/api/v1/frete/calcular",
            json={"cep": "12A45-000"},
        )

        self.assertEqual(response.status_code, 422)
        self.assertIn("CEP válido", response.json()["detail"][0]["msg"])

