import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app.services.email_service import (
    DadosPedidoCancelamentoEmail,
    DadosPedidoEmail,
    ItemEmail,
    assunto_cancelamento_cliente,
    assunto_cancelamento_lojista,
    enviar_notificacoes_cancelamento,
    gerar_email_confirmacao_cliente,
    gerar_email_alerta_lojista,
    gerar_email_cancelamento_cliente,
    gerar_email_cancelamento_lojista,
)


class _EmailResponse:
    status_code = 200
    text = ""


class _MockEmailClient:
    requests = []

    def __init__(self, timeout):
        self.timeout = timeout

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False

    async def post(self, url, headers, json):
        self.requests.append({"url": url, "headers": headers, "json": json})
        return _EmailResponse()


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

    def test_customer_email_uses_frontend_url_as_image_base_fallback(self):
        with patch.dict(
            "os.environ",
            {"FRONTEND_URL": "https://store.example.com/"},
            clear=True,
        ):
            conteudo = self._html("/uploads/camisa.png")

        self.assertIn(
            '<img src="https://store.example.com/uploads/camisa.png"',
            conteudo,
        )

    def _dados_nova_venda(self, imagem_url):
        return DadosPedidoEmail(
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
            total=117.8,
            mp_transaction_id="PAY123",
            modalidade_frete="SEDEX <expresso>",
            prazo_entrega_dias=2,
            valor_frete=18.0,
            data_pagamento="28/11/2026 às 23:05",
            data_limite_entrega="30/11/2026",
        )

    def test_seller_sale_email_renders_logistics_and_item_thumbnail(self):
        with patch.dict("os.environ", {}, clear=True):
            conteudo = gerar_email_alerta_lojista(
                self._dados_nova_venda("https://cdn.example.com/camisa.png")
            )

        self.assertIn("NOVA VENDA • AGUARDANDO ENVIO", conteudo)
        self.assertIn("Pedido #42", conteudo)
        self.assertIn("28/11/2026 às 23:00", conteudo)
        self.assertIn("Ana &lt;Silva&gt;", conteudo)
        self.assertIn("ana@example.com", conteudo)
        self.assertIn("Rua &lt;A&gt;, 123", conteudo)
        self.assertIn("SEDEX &lt;expresso&gt;", conteudo)
        self.assertIn("30/11/2026", conteudo)
        self.assertIn("Cartão de Crédito", conteudo)
        self.assertIn("PAY123", conteudo)
        self.assertIn("R$ 18,00", conteudo)
        self.assertIn("R$ 117,80", conteudo)
        self.assertIn(
            '<img src="https://cdn.example.com/camisa.png"',
            conteudo,
        )
        self.assertIn("Camisa &lt;edição&gt;", conteudo)
        self.assertNotIn("<div", conteudo)
        self.assertNotIn("<style", conteudo)

    def test_seller_sale_email_uses_wm_monogram_for_local_image(self):
        with patch.dict("os.environ", {}, clear=True):
            conteudo = gerar_email_alerta_lojista(
                self._dados_nova_venda("/uploads/camisa.png")
            )

        self.assertNotIn("<img ", conteudo)
        self.assertIn('font-size:15px;font-weight:700;">WM</td>', conteudo)

    def _dados_cancelamento(self, imagem_url=None):
        return DadosPedidoCancelamentoEmail(
            pedido_id=42,
            cliente_nome="Ana <Silva>",
            cliente_email="ana@example.com",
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
            total=99.8,
            motivo_cancelamento="Solicitação do cliente",
            data_cancelamento="02/12/2026 às 12:00 UTC",
            pagamento_realizado=True,
            estoque_devolvido=True,
        )

    def test_cancellation_emails_include_reason_thumbnail_and_notices(self):
        dados = self._dados_cancelamento("https://cdn.example.com/camisa.png")
        html_cliente = gerar_email_cancelamento_cliente(dados)
        html_lojista = gerar_email_cancelamento_lojista(dados)

        self.assertEqual(
            assunto_cancelamento_cliente(dados),
            "Pedido #42 Cancelado - WM Imports",
        )
        self.assertEqual(
            assunto_cancelamento_lojista(dados),
            "Venda Cancelada - Pedido #42 - WM Imports",
        )
        for conteudo in (html_cliente, html_lojista):
            self.assertIn("#0B0F17", conteudo)
            self.assertIn("#111827", conteudo)
            self.assertIn(
                '<img src="https://cdn.example.com/camisa.png"',
                conteudo,
            )
            self.assertIn("Camisa &lt;edição&gt;", conteudo)
            self.assertIn("Solicitação do cliente", conteudo)
            self.assertIn("R$ 99,80", conteudo)
        self.assertIn("estorno do valor", html_cliente)
        self.assertIn("devolvidas ao estoque", html_lojista)

    def test_cancellation_email_uses_wm_monogram_when_thumbnail_is_missing(self):
        dados = self._dados_cancelamento()
        for gerar_html in (
            gerar_email_cancelamento_cliente,
            gerar_email_cancelamento_lojista,
        ):
            with self.subTest(template=gerar_html.__name__):
                conteudo = gerar_html(dados)
                self.assertNotIn("<img ", conteudo)
                self.assertIn('font-size:15px;font-weight:700;">WM</td>', conteudo)

    def test_cancellation_notifications_send_customer_then_shop_with_delay(self):
        dados = self._dados_cancelamento()
        _MockEmailClient.requests = []
        with patch.dict(
            "os.environ",
            {
                "RESEND_API_KEY": "re_test_key",
                "EMAIL_FROM": "WM Imports <test@example.com>",
                "LOJISTA_EMAIL": "lojista@example.com",
            },
        ), patch(
            "app.services.email_service.httpx.AsyncClient",
            _MockEmailClient,
        ), patch(
            "app.services.email_service.asyncio.sleep",
            new_callable=AsyncMock,
        ) as sleep:
            asyncio.run(enviar_notificacoes_cancelamento(dados))

        self.assertEqual(len(_MockEmailClient.requests), 2)
        self.assertEqual(
            _MockEmailClient.requests[0]["json"]["to"],
            ["ana@example.com"],
        )
        self.assertEqual(
            _MockEmailClient.requests[0]["json"]["subject"],
            "Pedido #42 Cancelado - WM Imports",
        )
        self.assertEqual(
            _MockEmailClient.requests[1]["json"]["to"],
            ["lojista@example.com"],
        )
        self.assertEqual(
            _MockEmailClient.requests[1]["json"]["subject"],
            "Venda Cancelada - Pedido #42 - WM Imports",
        )
        sleep.assert_awaited_once_with(0.6)


if __name__ == "__main__":
    unittest.main()
