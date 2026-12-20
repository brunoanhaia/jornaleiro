"""Oba Hortifruti - tabloide digital por campanha e regiao (paginas em JPEG).

O site `ofertas.obahortifruti.com.br` publica os tabloides em campanhas
(`/preco-verde/`, `/minha-hora-oba/`). Cada campanha tem uma pagina inicial com a
vigencia ("Ofertas validas de 18 a 24 de dezembro de 2026...") e um
`tabloide.php?regiao=sp` com as paginas do encarte. Entram as campanhas vigentes
hoje; se nenhuma estiver vigente, vale a ultima a vencer. Campanhas futuras
nao entram na selecao.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin

from .. import http
from ..model import Asset, Context, MarketCfg, MarketResult, describe_error

KEY = "oba"
LABEL = "Oba Hortifruti"

BASE_URL = "https://ofertas.obahortifruti.com.br"
CAMPANHAS = {"preco-verde": "Preço Verde", "minha-hora-oba": "Minha Hora Oba"}

_MESES = {
    "janeiro": 1,
    "fevereiro": 2,
    "marco": 3,
    "abril": 4,
    "maio": 5,
    "junho": 6,
    "julho": 7,
    "agosto": 8,
    "setembro": 9,
    "outubro": 10,
    "novembro": 11,
    "dezembro": 12,
}
_VIGENCIA = re.compile(
    r"Ofertas\s+v[aá]lidas\s+de\s+(\d{1,2})\s+a\s+(\d{1,2})\s+de\s+([a-zç]+)\s+de\s+(\d{4})",
    re.IGNORECASE,
)


class _TabloideParser(HTMLParser):
    """Extrai as imagens `tabloide-page` do HTML do tabloide."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.encontradas: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "img":
            return
        dados = {nome.lower(): valor for nome, valor in attrs if valor is not None}
        classes = dados.get("class", "").split()
        src = dados.get("src", "").strip()
        if "tabloide-page" not in classes or not src:
            return
        ordem = len(self.encontradas) + 1
        try:
            pagina = int(dados.get("data-pagina", ordem))
        except ValueError:
            pagina = ordem
        self.encontradas.append((pagina, src))


@dataclass
class Campanha:
    """Uma campanha do site do Oba com sua vigencia e paginas do tabloide."""

    slug: str
    rotulo: str
    inicio: date | None
    fim: date | None
    urls: list[str]


def fetch(ctx: Context, cfg: MarketCfg) -> MarketResult:
    disponiveis: list[Campanha] = []
    erros: list[str] = []
    for slug in _slugs(cfg):
        rotulo = _rotulos(cfg).get(slug, slug.replace("-", " ").title())
        try:
            campanha = _campanha(cfg, slug, rotulo)
        except Exception as exc:  # noqa: BLE001 - uma campanha ruim nao derruba a outra
            erros.append(f"{rotulo}: {describe_error(exc)}")
            continue
        disponiveis.append(campanha)

    if not disponiveis:
        detalhe = f" ({'; '.join(erros)})" if erros else ""
        return MarketResult(
            key=KEY,
            label=LABEL,
            status="failed",
            error=f"nenhuma campanha do Oba disponivel{detalhe}",
        )

    escolhidas = _escolher(disponiveis, ctx.today_sp)
    if not escolhidas:
        return MarketResult(
            key=KEY,
            label=LABEL,
            status="failed",
            error="as campanhas disponiveis do Oba ainda nao comecaram",
        )
    assets, falhas = _baixar(escolhidas)
    if not assets:
        detalhe = f" ({'; '.join(falhas)})" if falhas else ""
        return MarketResult(
            key=KEY,
            label=LABEL,
            status="failed",
            error=f"nenhuma pagina do tabloide baixou{detalhe}",
        )

    return MarketResult(
        key=KEY,
        label=LABEL,
        status="ok",
        assets=assets,
        validity=_validade_escolhidas(escolhidas, ctx.today_sp),
        note=_nota(escolhidas, falhas),
    )


def _slugs(cfg: MarketCfg) -> list[str]:
    valor = cfg.get("campanhas", list(CAMPANHAS))
    if isinstance(valor, str):
        return [parte.strip() for parte in valor.split(",") if parte.strip()]
    return [str(parte).strip() for parte in valor if str(parte).strip()]


def _rotulos(cfg: MarketCfg) -> dict[str, str]:
    rotulos = dict(CAMPANHAS)
    extras = cfg.get("rotulos") or {}
    if isinstance(extras, dict):
        rotulos.update({str(chave): str(valor) for chave, valor in extras.items()})
    return rotulos


def _campanha(cfg: MarketCfg, slug: str, rotulo: str) -> Campanha:
    base = str(cfg.get("site_url", BASE_URL)).rstrip("/")
    regiao = str(cfg.get("regiao", "sp"))
    campanha_url = f"{base}/{slug}/"
    index = http.get(campanha_url).text
    tabloide = http.get(f"{campanha_url}tabloide.php?regiao={quote(regiao)}").text
    urls = paginas(tabloide, campanha_url)
    if not urls:
        raise RuntimeError("tabloide sem paginas")
    inicio, fim = vigencia(index)
    return Campanha(slug=slug, rotulo=rotulo, inicio=inicio, fim=fim, urls=urls)


def vigencia(texto: str) -> tuple[date | None, date | None]:
    """Inicio e fim da vigencia da campanha impressos na pagina inicial."""
    match = _VIGENCIA.search(texto)
    if match is None:
        return None, None
    mes = _sem_acento(match.group(3))
    numero_mes = _MESES.get(mes)
    if numero_mes is None:
        return None, None
    try:
        inicio = date(int(match.group(4)), numero_mes, int(match.group(1)))
        fim = date(int(match.group(4)), numero_mes, int(match.group(2)))
    except ValueError:
        return None, None
    return inicio, fim


def paginas(texto: str, base: str) -> list[str]:
    """URLs absolutas das paginas do tabloide, na ordem de `data-pagina`."""
    parser = _TabloideParser()
    parser.feed(texto)
    parser.close()
    encontradas = sorted(parser.encontradas, key=lambda item: item[0])
    return list(dict.fromkeys(urljoin(base, src) for _, src in encontradas))


def _vigente(campanha: Campanha, hoje: date) -> bool:
    if campanha.inicio is None or campanha.fim is None:
        return False
    return campanha.inicio <= hoje <= campanha.fim


def _vencida(campanha: Campanha, hoje: date) -> bool:
    return campanha.fim is not None and campanha.fim < hoje


def _ultima_por_fim(campanhas: list[Campanha]) -> list[Campanha]:
    fins = [campanha.fim for campanha in campanhas if campanha.fim is not None]
    if not fins:
        return campanhas
    ultima = max(fins)
    return [campanha for campanha in campanhas if campanha.fim == ultima]


def _escolher(campanhas: list[Campanha], hoje: date) -> list[Campanha]:
    vigentes = [campanha for campanha in campanhas if _vigente(campanha, hoje)]
    if vigentes:
        return vigentes
    vencidas = [campanha for campanha in campanhas if _vencida(campanha, hoje)]
    if vencidas:
        return _ultima_por_fim(vencidas)
    return [campanha for campanha in campanhas if campanha.fim is None]


def _baixar(campanhas: list[Campanha]) -> tuple[list[Asset], list[str]]:
    assets: list[Asset] = []
    falhas: list[str] = []
    for campanha in campanhas:
        for url in campanha.urls:
            try:
                conteudo = http.get_bytes(url)
            except Exception as exc:  # noqa: BLE001 - uma pagina ruim nao derruba o tabloide
                falhas.append(f"{campanha.rotulo}: {describe_error(exc)}")
                continue
            assets.append(
                Asset(
                    url=url,
                    content=conteudo,
                    kind="image",
                    suffix=Path(url).suffix or ".jpeg",
                )
            )
    return assets, falhas


def _validade_escolhidas(campanhas: list[Campanha], hoje: date) -> str | None:
    datas = [
        (campanha.inicio, campanha.fim)
        for campanha in campanhas
        if campanha.inicio is not None and campanha.fim is not None
    ]
    if not datas:
        return None
    inicio = min(inicio for inicio, _ in datas)
    fim = max(fim for _, fim in datas)
    aviso = " (vencido)" if fim < hoje else ""
    return f"{inicio:%d/%m} a {fim:%d/%m/%Y}{aviso}"


def _nota(campanhas: list[Campanha], falhas: list[str]) -> str:
    nomes = ", ".join(campanha.rotulo for campanha in campanhas)
    note = f"tabloide Oba: {nomes}"
    if falhas:
        note += f" - {len(falhas)} pagina(s) sem download: {'; '.join(falhas)}"
    return note


def _sem_acento(texto: str) -> str:
    normalizado = unicodedata.normalize("NFKD", texto)
    return "".join(letra for letra in normalizado if not unicodedata.combining(letra)).lower()
