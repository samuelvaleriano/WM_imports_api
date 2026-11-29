import unittest
from unittest.mock import patch

from app.services.email_service import (
    DadosPedidoEmail,
    ItemEmail,
    gerar_email_confirmacao_cliente,
)


class EmailServiceTemplateTests(unittest.TestCase):
    def _html(self, imagem_url):
        dados = DadosPedidoEmail(
            pedido_id=42,
            cliente_nome="Ana <Silva>",
            cliente_email="ana@example.com",
            data_hora_compra="28/11/2026 às 23:00",
            metodo_pagamento="Cartão de Crédito",
            itens=(
                ItemEmail(
                    nome="Camisa <edição>",
                    tamanho="M",
                    quantidade=2,
                    preco_unitario=49.9,
                    subtotal=99.8,
                    imagem_url=imagem_url,
                ),
            ),
            endereco_entrega="Rua <A>, 123",
            total=99.8,
            mp_transaction_id="PAY123",
        )
        return gerar_email_confirmacao_cliente(dados)

    def test_customer_email_renders_public_image_and_purchase_details(self):
        with patch.dict("os.environ", {}, clear=True):
            conteudo = self._html("https://cdn.example.com/camisa.png")

        self.assertIn(
            '<img src="https://cdn.example.com/camisa.png"',
            conteudo,
        )
        self.assertIn("Camisa &lt;edição&gt;", conteudo)
        self.assertIn("Tamanho: M", conteudo)
        self.assertIn("Quantidade: 2", conteudo)
        self.assertIn("Unitário: R$ 49,90", conteudo)
        self.assertIn("Subtotal: R$ 99,80", conteudo)
        self.assertIn("Cartão de Crédito", conteudo)
        self.assertIn("28/11/2026 às 23:00", conteudo)
        self.assertIn("Rua &lt;A&gt;, 123", conteudo)
        self.assertNotIn("<script>", conteudo)

    def test_customer_email_shows_monogram_for_missing_or_local_images(self):
        for imagem_url in (
            None,
            "/uploads/camisa.png",
            "http://localhost:8000/static/camisa.png",
            "http://127.0.0.1:8000/uploads/camisa.png",
        ):
            with self.subTest(imagem_url=imagem_url):
                with patch.dict("os.environ", {}, clear=True):
                    conteudo = self._html(imagem_url)

                self.assertNotIn("<img ", conteudo)
                self.assertIn('font-size:15px;font-weight:700;">WM</td>', conteudo)

    def test_customer_email_resolves_relative_image_with_public_base_url(self):
        with patch.dict(
            "os.environ",
            {"PUBLIC_BASE_URL": "https://cdn.example.com"},
            clear=True,
        ):
            conteudo = self._html("/uploads/camisa.png")

        self.assertIn(
            '<img src="https://cdn.example.com/uploads/camisa.png"',
            conteudo,
        )


if __name__ == "__main__":
    unittest.main()
