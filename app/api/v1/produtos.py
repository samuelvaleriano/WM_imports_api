import json
import unicodedata
from typing import List, Optional, Type, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import or_
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.db.database import get_db
from app.db.models import (
    Categoria,
    ItemPedido,
    Produto,
    Subcategoria,
    Time,
    TamanhoEnum,
    Usuario,
    VariacaoProduto,
)
from app.schemas.catalog import ProdutoResponse, ProdutoCreate, ProdutoUpdate
from app.core.security import require_admin
from app.services.image_processing import get_image_extension
from app.services.product_media import upload_product_image
from app.services.inventory_service import sincronizar_estoque_produto

router = APIRouter(
    prefix="/produtos",
    tags=["Produtos"]
)

MAX_PRODUCT_IMAGES = 8
MAX_IMAGE_SIZE = 15 * 1024 * 1024
ProductSchema = TypeVar("ProductSchema", bound=BaseModel)


def _normalize_catalog_value(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.strip())
    without_accents = "".join(
        character
        for character in decomposed
        if not unicodedata.combining(character)
    )
    return " ".join(without_accents.casefold().split())


def _matching_catalog_ids(
    db: Session,
    model: Type[Categoria] | Type[Subcategoria],
    value: str,
) -> List[int]:
    normalized_value = _normalize_catalog_value(value)
    return [
        item.id
        for item in db.query(model).all()
        if normalized_value
        in {
            _normalize_catalog_value(item.nome),
            _normalize_catalog_value(item.slug),
        }
    ]


def _validate_payload(schema: Type[ProductSchema], payload: object) -> ProductSchema:
    try:
        return schema.model_validate(payload)
    except ValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=error.errors(include_url=False),
        ) from error


async def _parse_product_request(
    request: Request,
    schema: Type[ProductSchema],
) -> tuple[ProductSchema, List[StarletteUploadFile]]:
    content_type = request.headers.get("content-type", "").lower()
    if not content_type.startswith("multipart/form-data"):
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="O corpo da requisição deve conter um JSON válido.",
            ) from error
        return _validate_payload(schema, payload), []

    form = await request.form()
    payload_field = next(
        (
            form.get(field)
            for field in ("dados", "produto_data", "produto")
            if isinstance(form.get(field), str)
        ),
        None,
    )
    if payload_field is not None:
        try:
            payload = json.loads(payload_field)
        except json.JSONDecodeError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="O campo dados deve conter um JSON válido.",
            ) from error
    else:
        payload = {}
        for field, value in form.multi_items():
            if not isinstance(value, StarletteUploadFile) and field in schema.model_fields:
                payload[field] = value
        variations = payload.get("variacoes")
        if isinstance(variations, str):
            try:
                payload["variacoes"] = json.loads(variations)
            except json.JSONDecodeError as error:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="O campo variacoes deve conter um JSON válido.",
                ) from error

    images = [
        file
        for field in ("imagens", "imagens[]", "images", "arquivo", "imagem")
        for file in form.getlist(field)
        if isinstance(file, StarletteUploadFile)
    ]
    return _validate_payload(schema, payload), images


async def _upload_product_images(
    files: List[StarletteUploadFile],
) -> List[str]:
    if len(files) > MAX_PRODUCT_IMAGES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Envie no máximo {MAX_PRODUCT_IMAGES} imagens por requisição.",
        )

    urls = []
    for file in files:
        content_type = (file.content_type or "").lower()
        extension = get_image_extension(content_type, file.filename)
        if extension is None:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=(
                    "Formato inválido. Use JPEG, PNG, WEBP, HEIC, HEIF ou AVIF."
                ),
            )
        content = await file.read(MAX_IMAGE_SIZE + 1)
        if len(content) > MAX_IMAGE_SIZE:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Cada imagem pode ter no máximo 15 MB.",
            )
        if not content:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Não é possível enviar uma imagem vazia.",
            )
        urls.append(await upload_product_image(content))
    return urls


def _current_product_images(product: Produto) -> List[str]:
    if product.imagens:
        return list(product.imagens)
    cover = product.imagem_url or product.imagem_capa
    return ([cover] if cover else []) + list(product.imagens_galeria or [])


def _set_product_images(product: Produto, images: List[str]) -> None:
    product.imagens = list(images)
    product.imagem_url = images[0] if images else ""
    product.imagem_capa = images[0] if images else ""
    product.imagens_galeria = images[1:] if images else []


@router.get("/", response_model=List[ProdutoResponse])
def listar_produtos(
    categoria: Optional[str] = Query(None, description="Slug ou nome da categoria"),
    subcategoria: Optional[str] = Query(None, description="Slug ou nome da subcategoria"),
    time: Optional[str] = Query(None, description="Slug ou nome do time"),
    busca: Optional[str] = Query(None, description="Termo digitado na barra de pesquisa"),
    db: Session = Depends(get_db)
):
    query = db.query(Produto).filter(Produto.ativo == True)

    if any(valor and valor.strip() for valor in (categoria, subcategoria, time)):
        query = query.join(Produto.time).join(Time.subcategoria).join(Subcategoria.categoria)

    if categoria and categoria.strip():
        query = query.filter(
            Categoria.id.in_(_matching_catalog_ids(db, Categoria, categoria))
        )

    if subcategoria and subcategoria.strip():
        query = query.filter(
            Subcategoria.id.in_(
                _matching_catalog_ids(db, Subcategoria, subcategoria)
            )
        )

    if time and time.strip():
        valor_time = time.strip()
        query = query.filter(
            or_(
                Time.slug == valor_time,
                Time.nome.ilike(valor_time)
            )
        )

    if busca:
        termo = f"%{busca.strip()}%"
        query = query.filter(
            or_(
                Produto.nome.ilike(termo),
                Produto.descricao.ilike(termo)
            )
        )

    return query.all()


@router.get("/{produto_id}", response_model=ProdutoResponse)
def obter_produto(
    produto_id: int,
    db: Session = Depends(get_db),
) -> Produto:
    produto = (
        db.query(Produto)
        .options(selectinload(Produto.variacoes))
        .filter(Produto.id == produto_id, Produto.ativo.is_(True))
        .first()
    )
    if produto is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Produto não encontrado.",
        )

    ordem_tamanhos = {
        tamanho: indice for indice, tamanho in enumerate(TamanhoEnum)
    }
    produto.variacoes.sort(
        key=lambda variacao: ordem_tamanhos.get(variacao.tamanho, len(ordem_tamanhos))
    )
    return produto


def criar_produto(
    produto_data: ProdutoCreate,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_admin),
    uploaded_images: Optional[List[str]] = None,
):
    dados_produto = produto_data.model_dump()
    if "imagens" in produto_data.model_fields_set:
        images = list(produto_data.imagens)
    else:
        cover = produto_data.imagem_url or produto_data.imagem_capa
        gallery = list(produto_data.imagens_galeria)
        images = (
            gallery
            if cover and gallery and gallery[0] == cover
            else ([cover] if cover else []) + gallery
        )
    images = list(uploaded_images or []) + images
    if not images:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Envie ao menos uma imagem para cadastrar o produto.",
        )
    dados_produto.pop("imagens", None)
    dados_produto["imagem_url"] = images[0]
    dados_produto["imagem_capa"] = images[0]
    dados_produto["imagens"] = images
    dados_produto["imagens_galeria"] = images[1:]
    variacoes = dados_produto.pop("variacoes", [])

    novo_produto = Produto(**dados_produto)
    novo_produto.variacoes = [
        VariacaoProduto(**variacao) for variacao in variacoes
    ]
    db.add(novo_produto)
    db.flush()
    sincronizar_estoque_produto(db, novo_produto.id)
    db.commit()
    db.refresh(novo_produto)
    return novo_produto


@router.post("/", response_model=ProdutoResponse, status_code=status.HTTP_201_CREATED)
async def criar_produto_endpoint(
    request: Request,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_admin),
):
    produto_data, files = await _parse_product_request(request, ProdutoCreate)
    uploaded_images = await _upload_product_images(files)
    return criar_produto(produto_data, db, current_user, uploaded_images)


@router.patch("/{produto_id}", response_model=ProdutoResponse)
def atualizar_produto(
    produto_id: int,
    produto_data: ProdutoUpdate,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_admin),
):
    produto = db.query(Produto).filter(Produto.id == produto_id).first()
    if produto is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Produto não encontrado.",
        )

    dados = produto_data.model_dump(exclude_unset=True)
    variacoes = dados.pop("variacoes", None)

    images_to_save = None
    current_images = _current_product_images(produto)
    if "imagens" in dados:
        images_to_save = list(dados.pop("imagens") or [])
    elif "imagens_galeria" in dados:
        gallery = list(dados.pop("imagens_galeria") or [])
        cover = dados.get("imagem_url") or dados.get("imagem_capa")
        if cover is None:
            cover = current_images[0] if current_images else ""
        images_to_save = (
            gallery
            if cover and gallery and gallery[0] == cover
            else ([cover] if cover else []) + gallery
        )
    elif "imagem_url" in dados or "imagem_capa" in dados:
        cover = dados.get("imagem_url") or dados.get("imagem_capa") or ""
        images_to_save = ([cover] if cover else []) + [
            image for image in current_images if image != cover
        ]
    for field in ("imagem_url", "imagem_capa"):
        dados.pop(field, None)

    for campo, valor in dados.items():
        setattr(produto, campo, valor)
    if "ativo" in dados:
        produto.inativo_por_estoque = False

    if images_to_save is not None:
        _set_product_images(produto, images_to_save)

    if variacoes is not None:
        produto.variacoes.clear()
        produto.variacoes.extend(
            VariacaoProduto(**variacao) for variacao in variacoes
        )
    if variacoes is not None or "ativo" in dados:
        db.flush()
        sincronizar_estoque_produto(db, produto.id)

    db.commit()
    db.refresh(produto)
    return produto


@router.delete("/{produto_id}", status_code=status.HTTP_204_NO_CONTENT)
def excluir_produto(
    produto_id: int,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_admin),
):
    produto = db.query(Produto).filter(Produto.id == produto_id).first()
    if produto is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Produto não encontrado.",
        )

    pedido_vinculado = (
        db.query(ItemPedido.id)
        .filter(ItemPedido.produto_id == produto_id)
        .first()
    )
    if pedido_vinculado:
        produto.ativo = False
        produto.inativo_por_estoque = False
        db.commit()
        return

    db.delete(produto)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        produto = db.query(Produto).filter(Produto.id == produto_id).first()
        if produto is None:
            return
        produto.ativo = False
        produto.inativo_por_estoque = False
        db.commit()