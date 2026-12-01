from typing import List

from fastapi import APIRouter, HTTPException, Query, status

from app.schemas.frete import (
    CalcularFreteRequest,
    CalcularFreteResponse,
    OpcaoFrete,
    normalizar_cep,
)
from app.services.frete_service import (
    FreteConfigurationError,
    calcular_opcoes_frete,
)

router = APIRouter(prefix="/frete", tags=["Frete"])


def _calcular(cep: str, subtotal: float) -> List[OpcaoFrete]:
    try:
        return calcular_opcoes_frete(cep, subtotal)
    except FreteConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error


@router.post("/calcular", response_model=CalcularFreteResponse)
def calcular_frete(payload: CalcularFreteRequest) -> CalcularFreteResponse:
    return CalcularFreteResponse(
        cep=normalizar_cep(payload.cep),
        opcoes=_calcular(payload.cep, payload.subtotal),
    )


@router.get("/", response_model=List[OpcaoFrete])
def consultar_frete(
    cep: str = Query(...),
    subtotal: float = Query(0, ge=0),
) -> List[OpcaoFrete]:
    return _calcular(cep, subtotal)
