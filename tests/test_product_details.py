import asyncio
import json
import unittest
from io import BytesIO
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.exc import IntegrityError
from starlette.datastructures import Headers, UploadFile as StarletteUploadFile

from app.api.v1.produtos import (
    _upload_product_images,
    atualizar_produto,
    excluir_produto,
    router as produtos_router,
)
from app.core.security import require_admin
from app.db.database import Base
from app.db.database import get_db
from app.db.models import (
    Categoria,
    ItemPedido,
    Pedido,
    Produto,
    Subcategoria,
    TamanhoEnum,
    Time,
    Usuario,
    VariacaoProduto,
)
from app.schemas.catalog import CategoriaBase, ProdutoCreate, ProdutoUpdate
from seed import CATALOGO_PADRAO


class ProductDetailsTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        self.app = FastAPI()
        self.app.include_router(produtos_router, prefix="/api/v1")
        self.admin = Usuario(
            nome="Admin",
            email="admin@example.com",
            hashed_password="not-used",
            role="admin",
        )

        def override_get_db():
            db = sessionmaker(bind=self.engine)()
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

    def test_details_include_all_registered_sizes_zero_stock_and_media_fields(self):
        produto = Produto(
            time_id=1,
            nome="Camisa",
            descricao="Camisa de jogo",
            preco=99.9,
            desconto_percentual=0,
            imagem_capa="capa.jpg",
            imagem_url="capa.jpg",
            imagens_galeria=["frente.jpg", "costas.jpg", "detalhe.jpg"],
            modelo_3d_url="https://storage.example.com/camisa.glb",
            ativo=True,
            variacoes=[
                VariacaoProduto(tamanho=TamanhoEnum.GG, estoque=0),
                VariacaoProduto(tamanho=TamanhoEnum.P, estoque=4),
                VariacaoProduto(tamanho=TamanhoEnum.G, estoque=2),
                VariacaoProduto(tamanho=TamanhoEnum.M, estoque=0),
            ],
        )
        self.session.add(produto)
        self.session.commit()

        resposta = self.client.get(
            f"/api/v1/produtos/{produto.id}"
        )
        self.assertEqual(resposta.status_code, 200)
        dados = resposta.json()

        self.assertEqual(
            [variacao["tamanho"] for variacao in dados["variacoes"]],
            ["P", "M", "G", "GG"],
        )
        self.assertEqual(
            [variacao["estoque"] for variacao in dados["variacoes"]],
            [4, 0, 2, 0],
        )
        self.assertEqual(
            dados["imagens_galeria"],
            ["capa.jpg", "frente.jpg", "costas.jpg", "detalhe.jpg"],
        )
        self.assertEqual(
            dados["modelo_3d_url"],
            "https://storage.example.com/camisa.glb",
        )

    def test_product_create_and_update_schemas_expose_gallery_and_3d_url(self):
        produto = ProdutoCreate(
            time_id=1,
            nome="Camisa",
            preco=99.9,
            imagem_url="capa.jpg",
            imagens_galeria=["frente.jpg", "costas.jpg"],
            modelo_3d_url="https://storage.example.com/camisa.gltf",
        )
        atualizacao = ProdutoUpdate(
            imagens_galeria=["novo-angulo.jpg"],
            modelo_3d_url=None,
        )
        atualizacao_com_imagens = ProdutoUpdate(imagens=["novo-angulo.jpg"])

        self.assertEqual(produto.model_dump()["imagens"], [])
        self.assertEqual(
            atualizacao_com_imagens.model_dump(exclude_unset=True),
            {"imagens": ["novo-angulo.jpg"]},
        )
        self.assertEqual(
            produto.model_dump()["imagens_galeria"],
            ["frente.jpg", "costas.jpg"],
        )
        self.assertEqual(
            produto.model_dump()["modelo_3d_url"],
            "https://storage.example.com/camisa.gltf",
        )
        self.assertEqual(
            atualizacao.model_dump(exclude_unset=True),
            {
                "imagens_galeria": ["novo-angulo.jpg"],
                "modelo_3d_url": None,
            },
        )

    def test_partial_update_preserves_gallery_unless_explicitly_cleared(self):
        admin = Usuario(
            nome="Admin",
            email="admin@example.com",
            hashed_password="not-used",
            role="admin",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa",
            preco=99.9,
            imagem_capa="capa.jpg",
            imagens_galeria=["frente.jpg", "costas.jpg"],
        )
        self.session.add_all([admin, produto])
        self.session.commit()

        atualizar_produto(
            produto.id,
            ProdutoUpdate(nome="Camisa atualizada"),
            self.session,
            admin,
        )
        self.assertEqual(
            produto.imagens_galeria,
            ["frente.jpg", "costas.jpg"],
        )

        atualizar_produto(
            produto.id,
            ProdutoUpdate(imagens_galeria=None),
            self.session,
            admin,
        )
        self.assertEqual(produto.imagens_galeria, [])

    def test_details_returns_404_for_missing_or_inactive_product(self):
        response = self.client.get("/api/v1/produtos/123")
        self.assertEqual(response.status_code, 404)

    def test_category_names_and_slugs_are_normalized_without_restrictive_enum(self):
        self.assertTrue(
            {
                "Masculino",
                "Feminino",
                "Retrô",
                "Infantil",
                "Seleções",
                "Lançamentos",
            }.issubset(CATALOGO_PADRAO)
        )
        for nome, slug in (
            ("Masculino", "masculino"),
            ("Feminino", "feminino"),
            ("Retrô", "retro"),
            ("Infantil", "infantil"),
            ("Seleções", "selecoes"),
            ("Lançamentos", "lancamentos"),
        ):
            categoria = CategoriaBase(nome=f"  {nome}  ", slug=f" {nome.upper()} ")
            self.assertEqual(categoria.nome, nome)
            self.assertEqual(categoria.slug, slug)

        categoria = Categoria(
            nome="  Campeonato   Mundial ",
            slug="campeonato-mundial",
        )
        subcategoria = Subcategoria(
            categoria=categoria,
            nome="  Divisão   Aberta ",
            slug="divisao-aberta",
        )
        self.assertEqual(categoria.nome, "Campeonato Mundial")
        self.assertEqual(subcategoria.nome, "Divisão Aberta")

    def test_public_product_listing_matches_category_and_subcategory_without_accents(self):
        categoria = Categoria(nome="Brasileirão", slug="brasileirao")
        subcategoria = Subcategoria(
            categoria=categoria,
            nome="Série A",
            slug="serie-a",
        )
        time = Time(
            subcategoria=subcategoria,
            nome="Flamengo",
            slug="flamengo",
        )
        produto = Produto(
            time=time,
            nome="Camisa",
            preco=99.9,
            imagem_capa="camisa.jpg",
        )
        self.session.add(produto)
        self.session.commit()

        response = self.client.get(
            "/api/v1/produtos/",
            params={"categoria": "BRASILEIRAO", "subcategoria": "serie a"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()], [produto.id])

    @patch("app.api.v1.produtos.upload_product_image", new_callable=AsyncMock)
    def test_create_products_with_multiple_images_in_feminino_and_retro(
        self, upload
    ):
        upload.side_effect = [
            "https://cdn.example.com/feminino-1.jpg",
            "https://cdn.example.com/feminino-2.webp",
            "https://cdn.example.com/retro-1.jpg",
            "https://cdn.example.com/retro-2.png",
        ]
        category_teams = {}
        for index, nome in enumerate(("Feminino", "Retrô")):
            category_data = CategoriaBase(nome=nome, slug=nome.upper())
            categoria = Categoria(**category_data.model_dump())
            subcategoria = Subcategoria(
                categoria=categoria,
                nome=f"Camisas {nome}",
                slug=f"camisas-{index}",
            )
            time = Time(
                subcategoria=subcategoria,
                nome=f"Produtos {nome}",
                slug=f"produtos-{index}",
            )
            self.session.add(time)
            self.session.flush()
            category_teams[nome] = time.id
        self.session.commit()

        for nome, prefix in (("Feminino", "feminino"), ("Retrô", "retro")):
            with self.subTest(categoria=nome):
                upload.reset_mock()
                upload.side_effect = [
                    f"https://cdn.example.com/{prefix}-1.jpg",
                    f"https://cdn.example.com/{prefix}-2.webp",
                ]
                response = self.client.post(
                    "/api/v1/produtos/",
                    data={
                        "dados": json.dumps(
                            {
                                "nome": f"Camisa {nome}",
                                "preco": 99.9,
                                "time_id": category_teams[nome],
                            }
                        )
                    },
                    files=[
                        ("imagens", (f"{prefix}-1.jpg", b"one", "image/jpeg")),
                        ("imagens", (f"{prefix}-2.webp", b"two", "image/webp")),
                    ],
                )
                self.assertEqual(response.status_code, 201, response.text)
                data = response.json()
                self.assertEqual(data["imagem_url"], data["imagens"][0])
                self.assertEqual(len(data["imagens"]), 2)
                self.assertEqual(data["imagens_galeria"], data["imagens"])
                stored = (
                    self.session.query(Produto)
                    .filter(Produto.id == data["id"])
                    .one()
                )
                self.assertEqual(stored.time.subcategoria.categoria.nome, nome)
                self.assertEqual(upload.await_count, 2)

    @patch("app.api.v1.produtos.upload_product_image", new_callable=AsyncMock)
    def test_create_keeps_single_uploaded_image_compatible(self, upload):
        upload.return_value = "https://cdn.example.com/one.jpg"
        categoria = Categoria(nome="Feminino", slug="feminino")
        subcategoria = Subcategoria(
            categoria=categoria,
            nome="Camisas",
            slug="feminino-camisas",
        )
        time = Time(
            subcategoria=subcategoria,
            nome="Feminino",
            slug="feminino-time",
        )
        self.session.add(time)
        self.session.commit()

        response = self.client.post(
            "/api/v1/produtos/",
            data={
                "dados": json.dumps(
                    {"nome": "Camisa", "preco": 99.9, "time_id": time.id}
                )
            },
            files={
                "imagens": ("one.jpg", b"one", "image/jpeg"),
            },
        )

        self.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        self.assertEqual(data["imagem_url"], "https://cdn.example.com/one.jpg")
        self.assertEqual(data["imagens"], ["https://cdn.example.com/one.jpg"])
        self.assertEqual(data["imagens_galeria"], data["imagens"])
        upload.assert_awaited_once()

    @patch("app.api.v1.produtos.upload_product_image", new_callable=AsyncMock)
    def test_mobile_image_mime_types_and_octet_stream_extensions_are_accepted(
        self,
        upload,
    ):
        upload.side_effect = [
            "https://cdn.example.com/photo-1.webp",
            "https://cdn.example.com/photo-2.webp",
            "https://cdn.example.com/photo-3.webp",
        ]
        files = [
            StarletteUploadFile(
                filename="camera.jpg",
                file=BytesIO(b"jpeg-content"),
                headers=Headers({"content-type": "image/jpg"}),
            ),
            StarletteUploadFile(
                filename="iphone.heic",
                file=BytesIO(b"heic-content"),
                headers=Headers({"content-type": "application/octet-stream"}),
            ),
            StarletteUploadFile(
                filename="android.avif",
                file=BytesIO(b"avif-content"),
                headers=Headers({"content-type": "application/octet-stream"}),
            ),
        ]

        urls = asyncio.run(_upload_product_images(files))

        self.assertEqual(len(urls), 3)
        self.assertEqual(upload.await_count, 3)

    @patch("app.api.v1.produtos.upload_product_image", new_callable=AsyncMock)
    def test_product_upload_accepts_raw_file_larger_than_five_mb(self, upload):
        raw_image = b"x" * (6 * 1024 * 1024)
        upload.return_value = "https://cdn.example.com/photo.webp"
        file = StarletteUploadFile(
            filename="photo.jpg",
            file=BytesIO(raw_image),
            headers=Headers({"content-type": "image/jpeg"}),
        )

        urls = asyncio.run(_upload_product_images([file]))

        self.assertEqual(urls, ["https://cdn.example.com/photo.webp"])
        upload.assert_awaited_once_with(raw_image)

    def test_create_synchronizes_frontend_gallery_alias_with_database_images(self):
        response = self.client.post(
            "/api/v1/produtos/",
            json={
                "nome": "Camisa compatível",
                "preco": 99.9,
                "time_id": 1,
                "imagem_url": "https://cdn.example.com/cover.jpg",
                "imagens_galeria": [
                    "https://cdn.example.com/cover.jpg",
                    "https://cdn.example.com/back.jpg",
                ],
            },
        )

        self.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        expected = [
            "https://cdn.example.com/cover.jpg",
            "https://cdn.example.com/back.jpg",
        ]
        self.assertEqual(data["imagens"], expected)
        self.assertEqual(data["imagens_galeria"], expected)
        product = self.session.query(Produto).filter_by(id=data["id"]).one()
        self.assertEqual(product.imagens, expected)

    def test_product_total_stock_tracks_created_and_updated_variations(self):
        created = self.client.post(
            "/api/v1/produtos/",
            json={
                "nome": "Camisa estoque total",
                "preco": 99.9,
                "time_id": 1,
                "imagem_url": "https://cdn.example.com/cover.jpg",
                "variacoes": [
                    {"tamanho": "P", "estoque": 2},
                    {"tamanho": "M", "estoque": 3},
                ],
            },
        )

        self.assertEqual(created.status_code, 201, created.text)
        product_id = created.json()["id"]
        self.assertEqual(created.json()["estoque"], 5)

        updated = self.client.patch(
            f"/api/v1/produtos/{product_id}",
            json={
                "variacoes": [
                    {"tamanho": "G", "estoque": 4},
                ],
            },
        )

        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["estoque"], 4)
        product = self.session.get(Produto, product_id)
        self.assertEqual(product.estoque, 4)

    def test_delete_product_without_order_history_hard_deletes(self):
        produto = Produto(
            time_id=1,
            nome="Camisa removível",
            preco=99.9,
            imagem_capa="cover.jpg",
            variacoes=[
                VariacaoProduto(tamanho=TamanhoEnum.M, estoque=2),
            ],
        )
        self.session.add(produto)
        self.session.commit()
        produto_id = produto.id

        response = self.client.delete(f"/api/v1/produtos/{produto_id}")

        self.assertEqual(response.status_code, 204)
        self.assertIsNone(
            self.session.query(Produto).filter(Produto.id == produto_id).first()
        )

    def test_delete_product_with_order_history_soft_deletes_and_keeps_items(self):
        usuario = Usuario(
            nome="Cliente",
            email="cliente@example.com",
            hashed_password="not-used",
        )
        produto = Produto(
            time_id=1,
            nome="Camisa vendida",
            preco=99.9,
            imagem_capa="cover.jpg",
            variacoes=[
                VariacaoProduto(tamanho=TamanhoEnum.M, estoque=0),
            ],
        )
        self.session.add_all([usuario, produto])
        self.session.commit()
        variacao = produto.variacoes[0]
        pedido = Pedido(
            usuario_id=usuario.id,
            total=99.9,
            metodo_pagamento="pix",
            status_pagamento="approved",
        )
        self.session.add(pedido)
        self.session.commit()
        item = ItemPedido(
            pedido_id=pedido.id,
            variacao_id=variacao.id,
            produto_id=produto.id,
            produto_nome=produto.nome,
            tamanho="M",
            quantidade=1,
            preco_unitario=99.9,
        )
        self.session.add(item)
        self.session.commit()
        produto_id = produto.id
        item_id = item.id

        response = self.client.delete(f"/api/v1/produtos/{produto_id}")

        self.assertEqual(response.status_code, 204)
        self.session.refresh(produto)
        self.assertFalse(produto.ativo)
        self.assertIsNotNone(
            self.session.query(ItemPedido).filter(ItemPedido.id == item_id).first()
        )
        self.assertEqual(
            self.client.get("/api/v1/produtos/").json(),
            [],
        )

    def test_delete_falls_back_to_soft_delete_on_integrity_error(self):
        produto = Produto(
            time_id=1,
            nome="Camisa com vínculo externo",
            preco=99.9,
            imagem_capa="cover.jpg",
        )
        self.session.add(produto)
        self.session.commit()
        produto_id = produto.id
        original_commit = self.session.commit
        attempts = 0

        def fail_first_commit():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise IntegrityError("DELETE produto", {}, Exception("foreign key"))
            original_commit()

        self.session.commit = fail_first_commit
        try:
            excluir_produto(produto_id, self.session, self.admin)
        finally:
            del self.session.commit

        self.session.refresh(produto)
        self.assertFalse(produto.ativo)


if __name__ == "__main__":
    unittest.main()
