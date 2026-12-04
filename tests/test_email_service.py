import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app.services.email_service import (
    DadosPedidoCancelamentoEmail,
    DadosPedidoEmail,
    DadosStatusPedidoEmail,
    ItemEmail,
    assunto_cancelamento_cliente,
    assunto_cancelamento_lojista,
    enviar_notificacao_status_pedido,
    enviar_email_recuperacao_senha,
    enviar_notificacoes_cancelamento,
    enviar_notificacoes_novo_pedido,
    enviar_notificacoes_pedido,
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


class _MockSMTP:
    messages = []
    connections = []

    def __init__(self, host, port, timeout):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.connections.append(self)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def starttls(self, context):
        self.tls_context = context

    def login(self, username, password):
        self.credentials = (username, password)

    def send_message(self, message):
        self.messages.append(message)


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

    def test_brand_layout_includes_palette_and_configured_circular_logo(self):
        with patch.dict(
            "os.environ",
            {
                "STORE_LOGO_URL": "https://cdn.example.com/wm-logo.png",
                "STORE_NAME": "WM Imports Store",
            },
            clear=True,
        ):
            conteudo = self._html(None)

        self.assertIn('src="https://cdn.example.com/wm-logo.png"', conteudo)
        self.assertIn('width="72" height="72"', conteudo)
        self.assertIn("border:2px solid #10b981;border-radius:50%", conteudo)
        self.assertIn("#0b0f14", conteudo)
        self.assertIn("#141a21", conteudo)
        self.assertIn("#232d38", conteudo)
        self.assertIn("#10b981", conteudo)
        self.assertIn("WM Imports Store", conteudo)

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
            self.assertIn("#0b0f14", conteudo)
            self.assertIn("#141a21", conteudo)
            self.assertIn("#10b981", conteudo)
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

    def test_order_notifications_use_resend_for_customer_and_shop(self):
        dados = self._dados_nova_venda("https://cdn.example.com/camisa.png")
        _MockEmailClient.requests = []
        with patch.dict(
            "os.environ",
            {
                "RESEND_API_KEY": "re_test_key",
                "EMAIL_FROM": "WM Imports <test@example.com>",
                "ADMIN_EMAIL": "admin@example.com",
            },
            clear=True,
        ), patch(
            "app.services.email_service.httpx.AsyncClient",
            _MockEmailClient,
        ):
            asyncio.run(enviar_notificacoes_pedido(dados))

        self.assertEqual(len(_MockEmailClient.requests), 2)
        self.assertEqual(
            [request["json"]["to"][0] for request in _MockEmailClient.requests],
            ["ana@example.com", "admin@example.com"],
        )
        self.assertIn("text", _MockEmailClient.requests[0]["json"])
        self.assertIn("Pagamento Confirmado", _MockEmailClient.requests[0]["json"]["text"])

    def test_new_order_notifications_use_smtp_fallback_for_both_recipients(self):
        dados = self._dados_nova_venda(None)
        _MockSMTP.messages = []
        _MockSMTP.connections = []
        with patch.dict(
            "os.environ",
            {
                "SMTP_HOST": "smtp.example.com",
                "SMTP_PORT": "587",
                "SMTP_USERNAME": "mailer@example.com",
                "SMTP_PASSWORD": "smtp-secret",
                "SMTP_USE_TLS": "true",
                "LOJISTA_EMAIL": "lojista@example.com",
                "EMAIL_FROM": "WM Imports <mailer@example.com>",
            },
            clear=True,
        ), patch(
            "app.services.email_service.smtplib.SMTP",
            _MockSMTP,
        ):
            asyncio.run(enviar_notificacoes_novo_pedido(dados))

        self.assertEqual(len(_MockSMTP.messages), 2)
        self.assertEqual(
            [message["To"] for message in _MockSMTP.messages],
            ["ana@example.com", "lojista@example.com"],
        )
        self.assertIn("Pedido recebido", _MockSMTP.messages[0]["Subject"])
        self.assertIn("Novo pedido recebido", _MockSMTP.messages[1]["Subject"])
        self.assertIn(
            "PEDIDO RECEBIDO",
            _MockSMTP.messages[0].get_body(preferencelist=("plain",)).get_content(),
        )
        self.assertTrue(all(connection.tls_context for connection in _MockSMTP.connections))
        self.assertTrue(
            all(
                connection.credentials
                == ("mailer@example.com", "smtp-secret")
                for connection in _MockSMTP.connections
            )
        )

    def test_delivery_status_notifications_include_customer_and_shop(self):
        dados = DadosStatusPedidoEmail(
            pedido_id=42,
            cliente_nome="Ana Silva",
            cliente_email="ana@example.com",
            total=117.8,
            status_entrega="enviado",
        )
        _MockEmailClient.requests = []
        with patch.dict(
            "os.environ",
            {
                "RESEND_API_KEY": "re_test_key",
                "LOJISTA_EMAIL": "lojista@example.com",
            },
            clear=True,
        ), patch(
            "app.services.email_service.httpx.AsyncClient",
            _MockEmailClient,
        ):
            asyncio.run(enviar_notificacao_status_pedido(dados))

        self.assertEqual(
            [request["json"]["to"][0] for request in _MockEmailClient.requests],
            ["ana@example.com", "lojista@example.com"],
        )
        self.assertIn("está a caminho", _MockEmailClient.requests[0]["json"]["html"])

    def test_password_reset_email_has_brand_and_plain_text_payload(self):
        _MockEmailClient.requests = []
        with patch.dict(
            "os.environ",
            {
                "RESEND_API_KEY": "re_test_key",
                "STORE_LOGO_URL": "https://cdn.example.com/wm-logo.png",
                "STORE_NAME": "WM Imports Store",
            },
            clear=True,
        ), patch(
            "app.services.email_service.httpx.AsyncClient",
            _MockEmailClient,
        ):
            asyncio.run(
                enviar_email_recuperacao_senha(
                    "ana@example.com",
                    "https://store.example.com/redefinir-senha?token=abc",
                )
            )

        payload = _MockEmailClient.requests[0]["json"]
        self.assertIn("WM Imports Store", payload["html"])
        self.assertIn('src="https://cdn.example.com/wm-logo.png"', payload["html"])
        self.assertIn("#141a21", payload["html"])
        self.assertIn("#10b981", payload["html"])
        self.assertIn("Redefinir senha", payload["text"])
        self.assertIn("https://store.example.com/redefinir-senha", payload["text"])

    def test_missing_email_provider_logs_required_configuration(self):
        dados = self._dados_nova_venda(None)
        with patch.dict("os.environ", {}, clear=True):
            with self.assertLogs("uvicorn.error", level="WARNING") as logs:
                asyncio.run(enviar_notificacoes_pedido(dados))

        self.assertIn("RESEND_API_KEY", logs.output[0])
        self.assertIn("SMTP_HOST", logs.output[0])


if __name__ == "__main__":
    unittest.main()
