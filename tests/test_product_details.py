import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.produtos import atualizar_produto, router as produtos_router
from app.db.database import Base
from app.db.database import get_db
from app.db.models import (
    Produto,
    TamanhoEnum,
    Usuario,
    VariacaoProduto,
)
from app.schemas.catalog import ProdutoCreate, ProdutoUpdate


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

        def override_get_db():
            db = sessionmaker(bind=self.engine)()
            try:
                yield db
            finally:
                db.close()

        self.app.dependency_overrides[get_db] = override_get_db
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
            ["frente.jpg", "costas.jpg", "detalhe.jpg"],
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


if __name__ == "__main__":
    unittest.main()
