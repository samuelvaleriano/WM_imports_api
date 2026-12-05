import enum
from sqlalchemy import (
    JSON,
    Column,
    Integer,
    String,
    Float,
    Boolean,
    ForeignKey,
    Text,
    Enum,
    DateTime,
)
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship, validates
from app.db.database import Base

class TamanhoEnum(str, enum.Enum):
    P = "P"
    M = "M"
    G = "G"
    GG = "GG"

class Usuario(Base):
    __tablename__ = "usuarios"

    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String(100), nullable=True)
    email = Column(String(150), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False, default="cliente", server_default="cliente")
    avatar_url = Column(Text, nullable=True)
    ativo = Column(Boolean, default=True)
    criado_em = Column(DateTime(timezone=True), server_default=func.now())

    @property
    def perfil(self):
        return "lojista" if self.role == "admin" else "cliente"

class HeroBanner(Base):
    __tablename__ = "hero_banners"

    id = Column(Integer, primary_key=True)
    imagem_url = Column(String(500), nullable=False)
    frase_promocional = Column(String(200), nullable=False)
    badge = Column(String(100), nullable=True)
    titulo = Column(String(200), nullable=True)
    subtitulo = Column(String(500), nullable=True)
    link = Column(String(500), nullable=True)
    texto_botao = Column(String(100), nullable=True)
    atualizado_em = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

class Categoria(Base):
    __tablename__ = "categorias"

    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String(100), nullable=False)
    slug = Column(String(100), unique=True, nullable=False)

    subcategorias = relationship("Subcategoria", back_populates="categoria", cascade="all, delete-orphan")

    @validates("nome")
    def normalizar_nome(self, _key: str, valor: str) -> str:
        return " ".join(valor.strip().split())

class Subcategoria(Base):
    __tablename__ = "subcategorias"

    id = Column(Integer, primary_key=True, index=True)
    categoria_id = Column(Integer, ForeignKey("categorias.id"), nullable=False)
    nome = Column(String(100), nullable=False)
    slug = Column(String(100), unique=True, nullable=False)

    categoria = relationship("Categoria", back_populates="subcategorias")
    times = relationship("Time", back_populates="subcategoria", cascade="all, delete-orphan")

    @validates("nome")
    def normalizar_nome(self, _key: str, valor: str) -> str:
        return " ".join(valor.strip().split())

class Time(Base):
    __tablename__ = "times"

    id = Column(Integer, primary_key=True, index=True)
    subcategoria_id = Column(Integer, ForeignKey("subcategorias.id"), nullable=False)
    nome = Column(String(100), nullable=False)
    slug = Column(String(100), unique=True, nullable=False)
    escudo_url = Column(String(255), nullable=True)

    subcategoria = relationship("Subcategoria", back_populates="times")
    produtos = relationship("Produto", back_populates="time", cascade="all, delete-orphan")

class Produto(Base):
    __tablename__ = "produtos"

    id = Column(Integer, primary_key=True, index=True)
    time_id = Column(Integer, ForeignKey("times.id"), nullable=False)
    nome = Column(String(150), nullable=False)
    descricao = Column(Text, nullable=True)
    preco = Column(Float, nullable=False)
    desconto_percentual = Column(Float, nullable=False, default=0, server_default="0")
    imagem_capa = Column(String(255), nullable=False)
    imagem_url = Column(String(500), nullable=True)
    imagens = Column(JSON, nullable=False, default=list, server_default="[]")
    imagens_galeria = Column(JSON, nullable=False, default=list, server_default="[]")
    modelo_3d_url = Column(String(1000), nullable=True)
    estoque = Column(Integer, nullable=False, default=0, server_default="0")
    ativo = Column(Boolean, default=True)
    inativo_por_estoque = Column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    time = relationship("Time", back_populates="produtos")
    variacoes = relationship("VariacaoProduto", back_populates="produto", cascade="all, delete-orphan")

class VariacaoProduto(Base):
    __tablename__ = "variacoes_produto"

    id = Column(Integer, primary_key=True, index=True)
    produto_id = Column(Integer, ForeignKey("produtos.id"), nullable=False)
    tamanho = Column(Enum(TamanhoEnum), nullable=False)
    estoque = Column(Integer, default=0)

    produto = relationship("Produto", back_populates="variacoes")


class Pedido(Base):
    __tablename__ = "pedidos"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False, index=True)
    total = Column(Float, nullable=False)
    valor_frete = Column(Float, nullable=False, default=0, server_default="0")
    status_entrega = Column(
        String(30),
        nullable=False,
        default="aguardando_envio",
        server_default="aguardando_envio",
    )
    modalidade_frete = Column(String(100), nullable=True)
    prazo_entrega_dias = Column(Integer, nullable=True)
    data_pagamento = Column(DateTime(timezone=True), nullable=True)
    data_limite_entrega = Column(DateTime(timezone=True), nullable=True)
    data_envio = Column(DateTime(timezone=True), nullable=True)
    data_entrega = Column(DateTime(timezone=True), nullable=True)
    motivo_cancelamento = Column(Text, nullable=True)
    data_cancelamento = Column(DateTime(timezone=True), nullable=True)
    email_cancelamento_enviado = Column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    metodo_pagamento = Column(String(20), nullable=False)
    status_pagamento = Column(String(30), nullable=False, default="pending")
    mp_payment_id = Column(String(100), unique=True, nullable=True, index=True)
    mp_transaction_id = Column(String(100), unique=True, nullable=True, index=True)
    pix_qr_code = Column(Text, nullable=True)
    pix_qr_code_base64 = Column(Text, nullable=True)
    pix_ticket_url = Column(Text, nullable=True)
    endereco_entrega = Column(Text, nullable=True)
    estoque_baixado = Column(Boolean, nullable=False, default=False)
    notificacao_pagamento_enfileirada = Column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    criado_em = Column(DateTime(timezone=True), server_default=func.now())

    itens = relationship("ItemPedido", back_populates="pedido", cascade="all, delete-orphan")


class ItemPedido(Base):
    __tablename__ = "itens_pedido"

    id = Column(Integer, primary_key=True)
    pedido_id = Column(Integer, ForeignKey("pedidos.id"), nullable=False, index=True)
    variacao_id = Column(Integer, ForeignKey("variacoes_produto.id"), nullable=False)
    produto_id = Column(Integer, ForeignKey("produtos.id"), nullable=False)
    produto_nome = Column(String(150), nullable=False)
    tamanho = Column(String(10), nullable=False)
    quantidade = Column(Integer, nullable=False)
    preco_unitario = Column(Float, nullable=False)

    pedido = relationship("Pedido", back_populates="itens")