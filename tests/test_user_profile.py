import os
import tempfile
import unittest
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock, Mock, patch

import httpx
from PIL import Image
from pillow_heif import from_pillow
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.admin import router as admin_router
from app.api.v1.auth import router as auth_router
from app.api.v1.pedidos import router as pedidos_router
from app.api.v1.usuarios import router as usuarios_router
from app.core.security import (
    get_current_user,
    hash_password,
    require_admin,
    verify_password,
)
from app.db.database import Base, get_db
from app.db.models import ItemPedido, Pedido, Produto, TamanhoEnum, Usuario, VariacaoProduto


def _image_bytes(image_format: str, size: tuple[int, int] = (32, 24)) -> bytes:
    image = Image.new("RGB", size, color=(30, 160, 90))
    output = BytesIO()
    if image_format == "HEIC":
        from_pillow(image).save(output)
    else:
        image.save(output, format=image_format)
    return output.getvalue()


class UserProfileTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        self.Session = sessionmaker(bind=self.engine, autoflush=False)
        Base.metadata.create_all(self.engine)
        self.session = self.Session()
        self.customer = Usuario(
            nome="Ana Silva",
            email="ana@example.com",
            hashed_password=hash_password("senha-antiga"),
            role="cliente",
        )
        self.admin = Usuario(
            nome="Lojista",
            email="lojista@example.com",
            hashed_password=hash_password("senha-admin"),
            role="admin",
        )
        self.product = Produto(
            time_id=1,
            nome="Camisa de teste",
            preco=100,
            imagem_capa="capa.jpg",
            imagem_url="https://cdn.example.com/camisa.webp",
            ativo=True,
        )
        self.session.add_all([self.customer, self.admin, self.product])
        self.session.flush()
        self.variation = VariacaoProduto(
            produto_id=self.product.id,
            tamanho=TamanhoEnum.M,
            estoque=10,
        )
        self.session.add(self.variation)
        self.session.commit()
        self.customer_id = self.customer.id
        self.admin_id = self.admin.id

        self.app = FastAPI()
        for router in (admin_router, auth_router, pedidos_router, usuarios_router):
            self.app.include_router(router, prefix="/api/v1")

        def override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        def override_current_user(db: Session = Depends(get_db)):
            return db.get(Usuario, self.customer_id)

        self.app.dependency_overrides[get_db] = override_get_db
        self.app.dependency_overrides[get_current_user] = override_current_user
        self.app.dependency_overrides[require_admin] = lambda: self.admin
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.session.close()
        self.engine.dispose()

    def criar_pedido(
        self,
        status_pagamento: str,
        status_entrega: str = "aguardando_envio",
        *,
        usuario_id: int | None = None,
    ) -> Pedido:
        pago = status_pagamento == "approved"
        pedido = Pedido(
            usuario_id=usuario_id or self.customer_id,
            total=120,
            valor_frete=20,
            metodo_pagamento="pix",
            status_pagamento=status_pagamento,
            status_entrega=status_entrega,
            data_pagamento=datetime.now(timezone.utc) if pago else None,
            endereco_entrega="Rua das Flores, 123",
            itens=[
                ItemPedido(
                    variacao_id=self.variation.id,
                    produto_id=self.product.id,
                    produto_nome=self.product.nome,
                    tamanho="M",
                    quantidade=1,
                    preco_unitario=100,
                )
            ],
        )
        self.session.add(pedido)
        self.session.commit()
        self.session.refresh(pedido)
        return pedido

    def test_profile_read_login_and_name_update_include_avatar(self):
        self.customer.avatar_url = "/uploads/avatars/ana.webp"
        self.session.commit()

        login = self.client.post(
            "/api/v1/auth/login",
            json={"email": "ana@example.com", "senha": "senha-antiga"},
        )
        self.assertEqual(login.status_code, 200)
        login_user = login.json()["user"]
        self.assertEqual(login_user["id"], self.customer_id)
        self.assertEqual(login_user["nome"], "Ana Silva")
        self.assertEqual(login_user["email"], "ana@example.com")
        self.assertEqual(login_user["role"], "cliente")
        self.assertEqual(login_user["avatar_url"], "/uploads/avatars/ana.webp")

        current = self.client.get("/api/v1/usuarios/me")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["perfil"], "cliente")
        self.assertEqual(current.json()["avatar_url"], "/uploads/avatars/ana.webp")

        updated = self.client.patch(
            "/api/v1/usuarios/me",
            json={"nome": "  Beatriz Rocha  "},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["nome"], "Beatriz Rocha")
        self.assertEqual(updated.json()["avatar_url"], "/uploads/avatars/ana.webp")

        empty_name = self.client.patch(
            "/api/v1/usuarios/me",
            json={"nome": "   "},
        )
        self.assertEqual(empty_name.status_code, 422)

    def test_registration_and_login_support_passwords_longer_than_72_characters(self):
        password = "senha-longa-" * 10
        cadastro = self.client.post(
            "/api/v1/auth/register",
            json={
                "nome": "Cliente Teste",
                "email": "cliente-longo@example.com",
                "senha": password,
            },
        )
        self.assertEqual(cadastro.status_code, 201)

        login = self.client.post(
            "/api/v1/auth/login",
            json={
                "email": "cliente-longo@example.com",
                "senha": password,
            },
        )
        self.assertEqual(login.status_code, 200)

        usuario = (
            self.session.query(Usuario)
            .filter_by(email="cliente-longo@example.com")
            .one()
        )
        self.assertTrue(verify_password(password, usuario.hashed_password))
        self.assertTrue(
            verify_password(password.encode("utf-8")[:72].decode(), usuario.hashed_password)
        )
        self.assertFalse(verify_password(password, "malformado"))
        self.assertFalse(verify_password(password, ""))

    def test_avatar_upload_saves_file_and_updates_profile(self):
        image_content = _image_bytes("WEBP")
        with tempfile.TemporaryDirectory() as pasta:
            with patch(
                "app.api.v1.usuarios.AVATAR_UPLOAD_DIR",
                Path(pasta),
            ):
                with patch.dict(
                    os.environ,
                    {
                        "SUPABASE_URL": "",
                        "SUPABASE_SERVICE_ROLE_KEY": "",
                        "PUBLIC_BASE_URL": "",
                        "FRONTEND_URL": "",
                    },
                ):
                    response = self.client.post(
                        "/api/v1/usuarios/me/avatar",
                        files={
                            "file": (
                                "avatar.webp",
                                image_content,
                                "image/webp",
                            )
                        },
                    )

            self.assertEqual(response.status_code, 200)
            avatar_url = response.json()["avatar_url"]
            self.assertRegex(
                avatar_url,
                rf"^/uploads/avatars/{self.customer_id}_[0-9a-f]{{32}}\.webp$",
            )
            arquivo = Path(pasta) / Path(avatar_url).name
            with Image.open(arquivo) as image:
                self.assertEqual(image.format, "WEBP")
                self.assertLessEqual(max(image.size), 512)
            self.session.expire_all()
            self.assertEqual(
                self.session.get(Usuario, self.customer_id).avatar_url,
                avatar_url,
            )
            login = self.client.post(
                "/api/v1/auth/login",
                json={"email": "ana@example.com", "senha": "senha-antiga"},
            )
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.json()["user"]["avatar_url"], avatar_url)

    def test_avatar_upload_accepts_mobile_jpg_and_octet_stream_heic(self):
        mobile_photos = (
            ("camera.jpg", "image/jpg", _image_bytes("JPEG")),
            (
                "iphone.heic",
                "application/octet-stream",
                _image_bytes("HEIC"),
            ),
        )
        with tempfile.TemporaryDirectory() as pasta:
            with patch(
                "app.api.v1.usuarios.AVATAR_UPLOAD_DIR",
                Path(pasta),
            ), patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "",
                    "SUPABASE_SERVICE_ROLE_KEY": "",
                    "PUBLIC_BASE_URL": "",
                    "FRONTEND_URL": "",
                },
            ):
                for filename, content_type, content in mobile_photos:
                    with self.subTest(filename=filename):
                        response = self.client.post(
                            "/api/v1/usuarios/me/avatar",
                            files={
                                "file": (filename, content, content_type),
                            },
                        )

                        self.assertEqual(response.status_code, 200, response.text)
                        avatar_url = response.json()["avatar_url"]
                        self.assertTrue(avatar_url.endswith(".webp"))
                        with Image.open(Path(pasta) / Path(avatar_url).name) as image:
                            self.assertEqual(image.format, "WEBP")

    def test_avatar_upload_accepts_raw_file_larger_than_five_mb(self):
        processed_image = _image_bytes("WEBP")
        raw_image = b"x" * (6 * 1024 * 1024)
        with tempfile.TemporaryDirectory() as pasta:
            with patch(
                "app.api.v1.usuarios.AVATAR_UPLOAD_DIR",
                Path(pasta),
            ), patch(
                "app.api.v1.usuarios.process_image",
                return_value=processed_image,
            ) as process_image, patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "",
                    "SUPABASE_SERVICE_ROLE_KEY": "",
                    "PUBLIC_BASE_URL": "",
                    "FRONTEND_URL": "",
                },
            ):
                response = self.client.post(
                    "/api/v1/usuarios/me/avatar",
                    files={"file": ("large.jpg", raw_image, "image/jpeg")},
                )

        self.assertEqual(response.status_code, 200, response.text)
        process_image.assert_called_once_with(raw_image, (512, 512))

    def test_avatar_upload_uses_configured_supabase_storage(self):
        image_content = _image_bytes("PNG")
        response_mock = Mock()
        response_mock.raise_for_status = Mock()
        client_mock = AsyncMock()
        client_mock.__aenter__.return_value = client_mock
        client_mock.post = AsyncMock(return_value=response_mock)

        with patch.dict(
            os.environ,
            {
                "SUPABASE_URL": "https://storage.example.com/",
                "SUPABASE_SERVICE_ROLE_KEY": "test-service-key",
                "SUPABASE_STORAGE_BUCKET": "",
            },
        ):
            with patch(
                "app.api.v1.usuarios.httpx.AsyncClient",
                return_value=client_mock,
            ):
                response = self.client.post(
                    "/api/v1/usuarios/me/avatar",
                    files={"file": ("avatar.png", image_content, "image/png")},
                )

        self.assertEqual(response.status_code, 200)
        avatar_url = response.json()["avatar_url"]
        self.assertRegex(
            avatar_url,
            r"^https://storage\.example\.com/storage/v1/object/public/"
            rf"uploads/avatars/{self.customer_id}_[0-9a-f]{{32}}\.webp$",
        )
        client_mock.post.assert_awaited_once()
        self.assertEqual(
            client_mock.post.call_args.args[0],
            avatar_url.replace("/public/", "/"),
        )
        self.assertEqual(
            client_mock.post.call_args.kwargs["headers"]["x-upsert"],
            "true",
        )
        self.assertEqual(
            client_mock.post.call_args.kwargs["headers"]["Content-Type"],
            "image/webp",
        )
        uploaded_content = client_mock.post.call_args.kwargs["content"]
        with Image.open(BytesIO(uploaded_content)) as image:
            self.assertEqual(image.format, "WEBP")
        self.session.expire_all()
        self.assertEqual(
            self.session.get(Usuario, self.customer_id).avatar_url,
            avatar_url,
        )

    def test_avatar_upload_reports_supabase_http_failure(self):
        image_content = _image_bytes("PNG")
        response_mock = Mock(text="storage denied")
        response_mock.raise_for_status.side_effect = httpx.HTTPStatusError(
            "request failed",
            request=httpx.Request("POST", "https://storage.example.com/upload"),
            response=httpx.Response(
                500,
                request=httpx.Request(
                    "POST",
                    "https://storage.example.com/upload",
                ),
                text="storage denied",
            ),
        )
        client_mock = AsyncMock()
        client_mock.__aenter__.return_value = client_mock
        client_mock.post = AsyncMock(return_value=response_mock)

        with patch.dict(
            os.environ,
            {
                "SUPABASE_URL": "https://storage.example.com",
                "SUPABASE_SERVICE_ROLE_KEY": "test-service-key",
                "SUPABASE_STORAGE_BUCKET": "avatars",
            },
        ):
            with patch(
                "app.api.v1.usuarios.httpx.AsyncClient",
                return_value=client_mock,
            ):
                response = self.client.post(
                    "/api/v1/usuarios/me/avatar",
                    files={"file": ("avatar.png", image_content, "image/png")},
                )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.json()["detail"],
            "Falha ao salvar imagem no storage.",
        )
    def test_password_change_checks_current_password_and_updates_hash(self):
        incorreta = self.client.post(
            "/api/v1/usuarios/me/alterar-senha",
            json={"senha_atual": "senha-errada", "nova_senha": "nova-senha"},
        )
        self.assertEqual(incorreta.status_code, 400)

        correta = self.client.post(
            "/api/v1/usuarios/me/alterar-senha",
            json={"senha_atual": "senha-antiga", "nova_senha": "nova-senha"},
        )
        self.assertEqual(correta.status_code, 200)
        self.session.expire_all()
        usuario = self.session.get(Usuario, self.customer_id)
        self.assertTrue(verify_password("nova-senha", usuario.hashed_password))

    def test_customer_orders_and_counters_follow_merchant_delivery_updates(self):
        pendente = self.criar_pedido("pending")
        preparando = self.criar_pedido("approved", "aguardando_envio")
        a_caminho = self.criar_pedido("approved", "enviado")
        entregue = self.criar_pedido("approved", "entregue")
        cancelado = self.criar_pedido("cancelled")
        outro_usuario = Usuario(
            nome="Outra pessoa",
            email="outra@example.com",
            hashed_password=hash_password("outra-senha"),
        )
        self.session.add(outro_usuario)
        self.session.commit()
        pedido_alheio = self.criar_pedido(
            "pending",
            usuario_id=outro_usuario.id,
        )

        inicial = self.client.get("/api/v1/pedidos/meus")
        self.assertEqual(inicial.status_code, 200)
        dados_iniciais = inicial.json()
        self.assertEqual(
            dados_iniciais["contadores"],
            {
                "a_pagar": 1,
                "preparando": 1,
                "a_caminho": 1,
                "entregues": 1,
                "cancelados": 1,
            },
        )
        self.assertNotIn(
            pedido_alheio.id,
            [pedido["id"] for pedido in dados_iniciais["pedidos"]],
        )
        self.assertEqual(
            dados_iniciais["pedidos"][0]["itens"][0]["imagem_url"],
            "https://cdn.example.com/camisa.webp",
        )
        self.assertIn("created_at", dados_iniciais["pedidos"][0])

        enviado = self.client.patch(
            f"/api/v1/admin/pedidos/{preparando.id}/status-entrega",
            json={"status_entrega": "enviado"},
        )
        self.assertEqual(enviado.status_code, 200)
        self.assertIsNotNone(enviado.json()["data_envio"])

        entregue_pelo_lojista = self.client.patch(
            f"/api/v1/admin/pedidos/{preparando.id}/status-entrega",
            json={"status_entrega": "entregue"},
        )
        self.assertEqual(entregue_pelo_lojista.status_code, 200)
        self.assertIsNotNone(entregue_pelo_lojista.json()["data_entrega"])

        atualizado = self.client.get("/api/v1/pedidos/meus").json()
        self.assertEqual(
            atualizado["contadores"],
            {
                "a_pagar": 1,
                "preparando": 0,
                "a_caminho": 1,
                "entregues": 2,
                "cancelados": 1,
            },
        )
        self.assertEqual(
            set(atualizado["pedidos"][0]),
            {
                "id",
                "status",
                "status_entrega",
                "total",
                "valor_frete",
                "modalidade_frete",
                "prazo_entrega_dias",
                "endereco_entrega",
                "created_at",
                "data_pagamento",
                "data_limite_entrega",
                "data_envio",
                "data_entrega",
                "motivo_cancelamento",
                "itens",
            },
        )
        self.assertEqual(
            {pendente.id, preparando.id, a_caminho.id, entregue.id, cancelado.id},
            {pedido["id"] for pedido in atualizado["pedidos"]},
        )

    def test_password_recovery_sends_temporary_token_and_can_reset_password(self):
        with patch.dict(
            os.environ,
            {
                "RESEND_API_KEY": "test-key",
                "FRONTEND_URL": "",
                "PUBLIC_BASE_URL": "",
                "PASSWORD_RESET_SECRET": "",
            },
        ):
            with patch(
                "app.api.v1.auth.enviar_email_recuperacao_senha",
                new_callable=AsyncMock,
            ) as enviar:
                response = self.client.post(
                    "/api/v1/auth/recuperar-senha",
                    json={"email": "ana@example.com"},
                )

        self.assertEqual(response.status_code, 202)
        enviar.assert_awaited_once()
        link = enviar.await_args.args[1]
        self.assertTrue(link.startswith("http://localhost:5173/"))
        token = parse_qs(urlsplit(link).query)["token"][0]

        override_current_user = self.app.dependency_overrides.pop(
            get_current_user
        )
        try:
            acesso_com_token_reset = self.client.get(
                "/api/v1/usuarios/me",
                headers={"Authorization": f"Bearer {token}"},
            )
        finally:
            self.app.dependency_overrides[get_current_user] = override_current_user
        self.assertEqual(acesso_com_token_reset.status_code, 401)

        redefinida = self.client.post(
            "/api/v1/auth/reset-password",
            json={"token": token, "nova_senha": "senha-recuperada"},
        )
        self.assertEqual(redefinida.status_code, 200)
        self.session.expire_all()
        usuario = self.session.get(Usuario, self.customer_id)
        self.assertTrue(
            verify_password("senha-recuperada", usuario.hashed_password)
        )


if __name__ == "__main__":
    unittest.main()
