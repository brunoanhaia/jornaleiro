"""Brasil Frios - posts de ofertas da pagina publica do Facebook (fotos/album).

A rede nao publica encarte em PDF: as ofertas do dia saem como posts com foto ou
album na pagina `facebook.com/brasilfrios`. O plugin publico de pagina do
Facebook (`plugins/page.php`) entrega a timeline recente em JSON embutido
(`PagePluginV2.react` -> `timelinePosts`), sem login. A coleta pega o post de
oferta mais recente com imagem (`Ofertas validas`), ignorando videos, e baixa as
fotos na mesma execucao porque as URLs do fbcdn sao assinadas e expiram.
"""

from __future__ import annotations

import json
import re

from .. import http
from ..model import Asset, Context, MarketCfg, MarketResult, data_br

KEY = "brasilfrios"
LABEL = "Brasil Frios"

BASE_URL = "https://www.facebook.com/plugins/page.php"
CAMPOS_PLUGIN = (
    "tabs=timeline&width=500&height=1200&small_header=false"
    "&adapt_container_width=true&hide_cover=false&show_facepile=true"
)
IMAGE_HEADERS = {"Accept": "image/jpeg,image/webp,*/*", "Referer": "https://www.facebook.com/"}
_OFFER_TYPES = ("photo", "album")
_VALIDADE = re.compile(r"v[aá]lidas?[^\n]*?(\d{2}/\d{2}/\d{4})", re.IGNORECASE)


def fetch(_ctx: Context, cfg: MarketCfg) -> MarketResult:
    filtro = str(cfg.get("caption_filter", "Ofertas válidas"))
    page = str(cfg.get("page", "brasilfrios")).strip()
    url_feed = str(cfg.get("plugin_url") or f"{BASE_URL}?href={page}&{CAMPOS_PLUGIN}")
    if "{page}" in url_feed:
        url_feed = url_feed.format(page=page)
    html = http.get(url_feed, headers={"Accept-Language": "pt-BR,pt;q=0.9"}).text
    posts = timeline_posts(html)
    if not posts:
        return MarketResult(
            key=KEY, label=LABEL, status="failed", error="timeline do Facebook sem posts"
        )

    ofertas = [post for post in posts if is_offer(post, filtro)]
    if not ofertas:
        return MarketResult(
            key=KEY,
            label=LABEL,
            status="failed",
            error=f"nenhum post de oferta com imagem no Facebook ({filtro!r})",
        )

    chosen = max(ofertas, key=lambda post: int(post.get("createdTime") or 0))
    urls = image_urls(chosen)
    assets = [
        Asset(
            url=url,
            content=http.get_bytes(url, headers=IMAGE_HEADERS),
            kind="image",
            suffix=".jpg",
        )
        for url in urls
    ]
    return MarketResult(
        key=KEY,
        label=LABEL,
        status="ok",
        assets=assets,
        validity=validity_of(str(chosen.get("message") or "")),
        note=_nota(chosen, len(urls)),
    )


def timeline_posts(html: str) -> list[dict]:
    """Posts da timeline embutidos no HTML do plugin de pagina do Facebook."""
    marker = html.find('"PagePluginV2.react"')
    if marker < 0:
        raise RuntimeError("plugin do Facebook sem timeline (PagePluginV2 ausente)")
    chave = html.find('"props":', marker)
    if chave < 0:
        raise RuntimeError("plugin do Facebook sem bloco props")
    inicio = html.find("{", chave)
    if inicio < 0:
        raise RuntimeError("plugin do Facebook sem bloco props")
    dados = json.loads(_objeto_json(html, inicio))
    posts = dados.get("timelinePosts")
    if not isinstance(posts, list):
        raise RuntimeError("plugin do Facebook sem timelinePosts")
    return [post for post in posts if isinstance(post, dict)]


def _objeto_json(texto: str, inicio: int) -> str:
    """Recorta o objeto JSON balanceado a partir de `inicio` (respeita strings)."""
    profundidade = 0
    em_string = False
    escape = False
    for indice in range(inicio, len(texto)):
        caractere = texto[indice]
        if em_string:
            if escape:
                escape = False
            elif caractere == "\\":
                escape = True
            elif caractere == '"':
                em_string = False
            continue
        if caractere == '"':
            em_string = True
        elif caractere == "{":
            profundidade += 1
        elif caractere == "}":
            profundidade -= 1
            if profundidade == 0:
                return texto[inicio : indice + 1]
    raise RuntimeError("bloco props do plugin do Facebook truncado")


def is_offer(post: dict, filtro: str = "Ofertas válidas") -> bool:
    """Post de oferta com foto/album (video e ignorado: nao da para virar PDF)."""
    mensagem = str(post.get("message") or "")
    return (
        filtro.lower() in mensagem.lower()
        and str(post.get("attachmentType") or "") in _OFFER_TYPES
        and bool(image_urls(post))
    )


def image_urls(post: dict) -> list[str]:
    """Fotos do post: album completo disponivel no plugin ou a foto unica."""
    urls = post.get("albumPhotoURLs") or []
    if not urls and post.get("photoURL"):
        urls = [post["photoURL"]]
    vistas: set[str] = set()
    resultado: list[str] = []
    for url in urls:
        if not isinstance(url, str) or not url or url in vistas:
            continue
        vistas.add(url)
        resultado.append(url)
    return resultado


def validity_of(message: str) -> str | None:
    match = _VALIDADE.search(message or "")
    if match is None:
        return None
    try:
        dia = data_br(match.group(1))
    except ValueError:
        return None
    return f"válido em {dia:%d/%m/%Y}"


def _nota(post: dict, baixadas: int) -> str | None:
    total = post.get("albumPhotoCount")
    if isinstance(total, int) and total > baixadas:
        return f"{baixadas} de {total} fotos do album (previa do plugin do Facebook)"
    return None
