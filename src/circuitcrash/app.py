import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

from circuitcrash.dados.config import url_do_banco
from circuitcrash.dados.fabrica import criar_repositorio
from circuitcrash.dados.repositorio import Repositorio
from circuitcrash.domain import economia, tabuleiro
from circuitcrash.domain.economia import LIMITE_DIARIO_FAGULHAS, RECOMPENSA_COLOCACAO
from circuitcrash.domain.modelos import PRECOS, Jogador, Raridade, ResultadoPartida
from circuitcrash.domain.progresso import (
    AtualizadorDeMissoes,
)
from circuitcrash.domain.progresso import (
    ResultadoPartida as ResultadoProgresso,
)
from circuitcrash.login import google
from circuitcrash.mcps import servidor as servidor_mcp
from circuitcrash.web import visao

AQUI = Path(__file__).parent
templates = Jinja2Templates(directory=str(AQUI / "web" / "templates"))

JOGADOR_PADRAO = "veterano"

_partidas: dict[str, tabuleiro.EstadoPartida] = {}
_resultados: dict[str, ResultadoPartida] = {}


def _repo(request: Request) -> Repositorio:
    return request.app.state.repo


def _jogador(request: Request) -> Jogador:
    sessao = request.session
    apelido = sessao.get("apelido", JOGADOR_PADRAO)
    return _repo(request).jogador_por_apelido(apelido) or _repo(request).jogador_por_apelido(JOGADOR_PADRAO)


def _render(request: Request, template: str, contexto: dict[str, Any] | None = None) -> Response:
    dados = {"request": request, "jogador": _jogador(request), "aviso": request.session.pop("aviso", None)}
    if contexto:
        dados.update(contexto)
    return templates.TemplateResponse(request, template, dados)


async def inicio(request: Request) -> Response:
    repo = _repo(request)
    jogador = _jogador(request)
    ranking = repo.ranking(5)
    missoes = repo.missoes_do_dia(jogador.id)
    avatares = repo.listar_avatares()
    return _render(
        request,
        "inicio.html",
        {
            "ranking": ranking,
            "missoes": missoes,
            "avatares": avatares,
        },
    )


async def perfil(request: Request) -> Response:
    repo = _repo(request)
    jogador = _jogador(request)
    meus = repo.inventario(jogador.id)
    avatares = repo.listar_avatares()
    possuidos = [a for a in avatares if a.id in meus]
    proximo = _proximo_avatar(repo, jogador, meus)
    posicao = next((i + 1 for i, j in enumerate(repo.ranking(1000)) if j.id == jogador.id), None)
    return _render(
        request,
        "perfil.html",
        {
            "partidas": repo.partidas_recentes(jogador.id),
            "missoes": repo.missoes_do_dia(jogador.id),
            "conquistas": repo.conquistas_do_jogador(jogador.id),
            "possuidos": possuidos,
            "proximo": proximo,
            "posicao": posicao,
        },
    )


async def loja_view(request: Request) -> Response:
    repo = _repo(request)
    jogador = _jogador(request)
    avatares = repo.listar_avatares()
    meus = repo.inventario(jogador.id)
    return _render(
        request,
        "loja.html",
        {
            "avatares": avatares,
            "meus": meus,
            "precos": PRECOS,
        },
    )


async def ranking(request: Request) -> Response:
    repo = _repo(request)
    ranking = repo.ranking(50)
    return _render(request, "ranking.html", {"ranking": ranking})


async def regras(request: Request) -> Response:
    return _render(request, "regras.html")


def _aviso(request: Request, texto: str) -> None:
    request.session["aviso"] = texto


def _proximo_avatar(repo: Repositorio, jogador: Jogador, meus: set[int]) -> tuple[int, str, Raridade, int] | None:
    avatares = repo.listar_avatares()
    for a in avatares:
        if a.id not in meus:
            preco = PRECOS.get(a.raridade, 0)
            if jogador.fagulhas >= preco:
                return a.id, a.nome, a.raridade, preco
    return None


async def comprar(request: Request) -> Response:
    repo = _repo(request)
    jogador = _jogador(request)
    form = await request.form()
    try:
        avatar_id = int(form["avatar_id"])
    except (KeyError, ValueError):
        _aviso(request, "Escolha um avatar válido.")
        return RedirectResponse(url="/loja", status_code=303)
    avatares = repo.listar_avatares()
    avatar = next((a for a in avatares if a.id == avatar_id), None)
    if not avatar:
        _aviso(request, "Avatar não encontrado.")
        return RedirectResponse(url="/loja", status_code=303)
    meus = repo.inventario(jogador.id)
    if avatar_id in meus:
        _aviso(request, "Você já tem esse avatar.")
        return RedirectResponse(url="/loja", status_code=303)
    preco = PRECOS.get(avatar.raridade, 0)
    if jogador.fagulhas < preco:
        _aviso(request, "Fagulhas insuficientes.")
        return RedirectResponse(url="/loja", status_code=303)
    repo.comprar_avatar(jogador.id, avatar_id, preco)
    _aviso(request, f"Você comprou {avatar.nome}!")
    return RedirectResponse(url="/loja", status_code=303)


async def usar(request: Request) -> Response:
    repo = _repo(request)
    jogador = _jogador(request)
    form = await request.form()
    try:
        avatar_id = int(form["avatar_id"])
    except (KeyError, ValueError):
        _aviso(request, "Escolha um avatar válido.")
        return RedirectResponse(url="/perfil", status_code=303)
    meus = repo.inventario(jogador.id)
    if avatar_id not in meus:
        _aviso(request, "Você não tem esse avatar.")
        return RedirectResponse(url="/perfil", status_code=303)
    repo.usar_avatar(jogador.id, avatar_id)
    _aviso(request, "Avatar trocado!")
    return RedirectResponse(url="/perfil", status_code=303)


def _partida(request: Request) -> tabuleiro.EstadoPartida:
    chave = request.session.get("partida_id")
    if not chave or chave not in _partidas:
        chave = secrets.token_hex(8)
        request.session["partida_id"] = chave
        _partidas[chave] = tabuleiro.nova_partida()
    return _partidas[chave]


def _gravar_se_terminou(request: Request, estado: tabuleiro.EstadoPartida) -> bool:
    if not estado.terminou:
        return False
    chave = request.session.get("partida_id", "")
    if chave in _resultados:
        return False
    repo = _repo(request)
    jogador = _jogador(request)
    resultado = economia.resultado_da_demo(jogador, estado, repo.fagulhas_ganhas_hoje(jogador.id))
    repo.registrar_partida(jogador.id, resultado)

    # --- INÍCIO DA INTEGRAÇÃO DE MISSÕES E CONQUISTAS (Spec 014) ---
    missoes = repo.missoes_do_dia(jogador.id)
    conquistas = repo.conquistas_do_jogador(jogador.id)

    res_progresso = ResultadoProgresso(
        colocacao=getattr(resultado, "colocacao", 4),
        fagulhas_ganhas=getattr(resultado, "fagulhas", 10),
        vitorias=1 if getattr(resultado, "colocacao", 4) == 1 else 0,
    )

    atualizador = AtualizadorDeMissoes(missoes=missoes, conquistas=conquistas)
    atualizador.processar_partida(res_progresso)

    repo.salvar_progresso(jogador.id, missoes, conquistas)
    # --- FIM DA INTEGRAÇÃO ---

    _resultados[chave] = resultado
    return True


def _contexto_partida(request: Request, estado: tabuleiro.EstadoPartida) -> dict[str, Any]:
    jogadores = [
        {"j": j, "pontos": estado.pontos[j.indice], "energizado": tabuleiro.circuito_do_jogador(estado, j.indice)[1]}
        for j in tabuleiro.JOGADORES_DEMO
    ]
    return {
        "estado": estado,
        "casas": visao.casas(estado),
        "mao": visao.mao(estado),
        "jogadores": jogadores,
        "classificacao": tabuleiro.classificacao(estado) if estado.terminou else [],
        "recompensas": RECOMPENSA_COLOCACAO,
        "max_rodadas": tabuleiro.MAX_RODADAS,
        "objetivos": tabuleiro.OBJETIVOS,
        "resultado": _resultados.get(request.session.get("partida_id", "")),
        "limite_diario": LIMITE_DIARIO_FAGULHAS,
    }


async def partida(request: Request) -> Response:
    estado = _partida(request)
    _gravar_se_terminou(request, estado)
    return _render(request, "partida.html", _contexto_partida(request, estado))


async def jogar(request: Request) -> Response:
    estado = _partida(request)
    if estado.terminou:
        return RedirectResponse(url="/partida", status_code=303)
    form = await request.form()
    acao = form.get("acao")
    if acao == "passar":
        tabuleiro.passar_vez(estado)
    elif acao == "girar":
        try:
            indice = int(form["indice"])
            tabuleiro.girar(estado, indice)
        except (KeyError, ValueError):
            pass
    elif acao == "colocar":
        try:
            indice = int(form["indice"])
            linha = int(form["linha"])
            coluna = int(form["coluna"])
            tabuleiro.colocar_peca(estado, indice, linha, coluna)
        except (KeyError, ValueError):
            pass
    _gravar_se_terminou(request, estado)
    return RedirectResponse(url="/partida", status_code=303)


async def saude(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


async def entrar_google(request: Request) -> Response:
    config = request.app.state.google
    if not config:
        return RedirectResponse(url="/", status_code=303)
    url = google.url_de_autorizacao(config)
    return RedirectResponse(url=url, status_code=303)


async def retorno_google(request: Request) -> Response:
    config = request.app.state.google
    if not config:
        return RedirectResponse(url="/", status_code=303)
    code = request.query_params.get("code")
    if not code:
        return RedirectResponse(url="/", status_code=303)
    dados = google.trocar_code_por_token(config, code)
    repo = _repo(request)
    jogador = repo.jogador_ou_criar_google(dados["sub"], dados["name"])
    request.session["apelido"] = jogador.apelido
    return RedirectResponse(url="/perfil", status_code=303)


async def sair(request: Request) -> Response:
    request.session.clear()
    return RedirectResponse(url="/", status_code=303)


def criar_app(repo: Repositorio | None = None, google_config: google.ConfigGoogle | None = None) -> Starlette:
    dados = repo or criar_repositorio(url_do_banco())

    mcp = servidor_mcp.criar_servidor(dados, publico=True)
    mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, host="0.0.0.0")

    rotas = [
        Route("/", inicio),
        Route("/perfil", perfil),
        Route("/loja", loja_view),
        Route("/ranking", ranking),
        Route("/regras", regras),
        Route("/comprar", comprar, methods=["POST"]),
        Route("/usar", usar, methods=["POST"]),
        Route("/partida", partida),
        Route("/jogar", jogar, methods=["POST"]),
        Route("/auth/google", entrar_google),
        Route("/auth/google/retorno", retorno_google),
        Route("/sair", sair),
        Route("/health", saude),
        Mount("/static", app=StaticFiles(directory=str(AQUI / "web" / "static")), name="static"),
    ]
    rotas.extend(mcp_app.routes)

    @asynccontextmanager
    async def ciclo_de_vida(app: Starlette) -> AsyncIterator[None]:
        async with mcp.session_manager.run():
            yield

    chave = secrets.token_hex(32)
    app = Starlette(
        routes=rotas,
        middleware=[Middleware(SessionMiddleware, secret_key=chave, same_site="lax")],
        lifespan=ciclo_de_vida,
    )
    app.state.repo = dados
    app.state.google = google_config or google.ConfigGoogle.do_ambiente()
    return app


app = criar_app()
