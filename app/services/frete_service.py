import os
from typing import List

from app.schemas.frete import OpcaoFrete, normalizar_cep


class FreteConfigurationError(Exception):
    pass


def calcular_opcoes_frete(cep: str, subtotal: float = 0) -> List[OpcaoFrete]:
    cep_normalizado = normalizar_cep(cep)
    faixa = int(cep_normalizado[:2])
    subtotal = round(subtotal, 2)

    if faixa <= 19:
        pac_valor, pac_prazo, sedex_valor, sedex_prazo = 18.90, 7, 29.90, 2
    elif faixa <= 39:
        pac_valor, pac_prazo, sedex_valor, sedex_prazo = 25.90, 7, 42.90, 4
    elif faixa <= 69:
        pac_valor, pac_prazo, sedex_valor, sedex_prazo = 34.90, 10, 59.90, 6
    elif faixa <= 79:
        pac_valor, pac_prazo, sedex_valor, sedex_prazo = 36.90, 9, 62.90, 5
    else:
        pac_valor, pac_prazo, sedex_valor, sedex_prazo = 28.90, 7, 49.90, 4

    minimo_frete_gratis = os.getenv("FRETE_GRATIS_MINIMO")
    if minimo_frete_gratis:
        try:
            limite = float(minimo_frete_gratis)
        except ValueError as error:
            raise FreteConfigurationError(
                "FRETE_GRATIS_MINIMO deve ser um valor numérico."
            ) from error
        if limite < 0:
            raise FreteConfigurationError(
                "FRETE_GRATIS_MINIMO não pode ser negativo."
            )
        if subtotal >= round(limite, 2):
            pac_valor = 0
            sedex_valor = 0

    return [
        OpcaoFrete(
            id="pac",
            nome="Econômico (PAC)",
            prazo_dias=pac_prazo,
            valor=round(pac_valor, 2),
        ),
        OpcaoFrete(
            id="sedex",
            nome="Expresso (SEDEX)",
            prazo_dias=sedex_prazo,
            valor=round(sedex_valor, 2),
        ),
    ]
