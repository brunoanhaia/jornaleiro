"""Paulistao Atacadista - jornal semanal em PDF publicado pela propria rede.

O PDF de Rio Claro fica em `imagens.savegnagoonline.com.br/paulistao-atacadista/`
e traz a vigencia impressa na primeira pagina ("Ofertas validas de 18 a
20/12/2026..."). A pagina `/jornal-de-ofertas/rio-claro` tambem referencia uma
revista quinzenal de backup sem validade legivel; o jornal semanal e a fonte.
"""

from __future__ import annotations

import re
from datetime import date
from io import BytesIO

from pypdf import PdfReader

from .. import http
from ..model import Asset, Context, MarketCfg, MarketResult, data_br

KEY = "paulistao"
LABEL = "Paulistão Atacadista"

_VALIDADE = re.compile(r"v[aá]lidas?[^\n]*", re.IGNORECASE)
_DATA = re.compile(r"\d{2}/\d{2}/\d{4}")


def fetch(ctx: Context, cfg: MarketCfg) -> MarketResult:
    response = http.get(cfg.pdf_url, expect="application/pdf")
    content = response.content
    asset = Asset(url=cfg.pdf_url, content=content, kind="pdf", suffix=".pdf")
    return MarketResult(
        key=KEY,
        label=LABEL,
        status="ok",
        assets=[asset],
        validity=validade(content, ctx.today_sp),
    )


def validade(pdf: bytes, hoje: date) -> str | None:
    """Maior validade impressa em qualquer pagina do PDF."""
    paginas = PdfReader(BytesIO(pdf)).pages
    return validade_texto("\n".join(pagina.extract_text() or "" for pagina in paginas), hoje)


def validade_texto(texto: str, hoje: date) -> str | None:
    datas: list[date] = []
    for linha in _VALIDADE.findall(texto):
        for achada in _DATA.findall(linha):
            try:
                datas.append(data_br(achada))
            except ValueError:
                continue
    if not datas:
        return None
    fim = max(datas)
    aviso = " (vencido)" if fim < hoje else ""
    return f"válido até {fim:%d/%m/%Y}{aviso}"
