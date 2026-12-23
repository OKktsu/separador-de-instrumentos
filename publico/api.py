"""API pública: recebe a música, põe na fila e entrega as faixas. Não usa IA nem placa de vídeo.

Quem separa é o worker.py, que pode rodar em outra máquina: ele busca trabalho aqui com uma senha.
Não há contas. O endereço de cada música é um código impossível de adivinhar, guardado no navegador de quem enviou.

Quem envia: o dono, com a SENHA_ENTRADA; convidados, com um convite que vale um número de músicas; e, se TESTE_DIA for
maior que zero, qualquer pessoa, com um limite por visitante e outro somando todo mundo.
"""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from html import escape
from pathlib import Path
from urllib.parse import unquote

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

env = os.environ.get
STATIC = Path(env("STATIC", Path(__file__).parent.parent / "static"))
DADOS = Path(env("DADOS", Path(__file__).parent / "dados"))
SENHA = env("WORKER_SENHA", "")
ENTRADA = env("SENHA_ENTRADA", "")             # se definida, só quem sabe a senha envia música
SITE = env("SITE", "").rstrip("/")             # endereço da página, quando ela mora em outro lugar
GALERIA = env("GALERIA", "")                   # endereço das músicas de exemplo que aparecem para todo mundo
HORAS = float(env("HORAS", "24"))              # depois disso tudo é apagado
MAX_MB = int(env("MAX_MB", "100"))
MAX_MINUTOS = int(env("MAX_MINUTOS", "10"))    # quem confere é o worker
MAX_FILA = int(env("MAX_FILA", "30"))
MAX_DISCO_GB = float(env("MAX_DISCO_GB", "20"))
POR_VISITANTE = int(env("POR_VISITANTE", "2"))  # músicas ao mesmo tempo
POR_DIA = int(env("POR_DIA", "10"))
TESTE_DIA = int(env("TESTE_DIA", "0"))         # sem senha nem convite: músicas por dia, somando todo mundo
TESTE_CADA = int(env("TESTE_CADA", "1"))       # e por visitante
SUMIU = float(env("SUMIU", "90"))              # segundos sem notícia do worker até devolver a música pra fila
TENTATIVAS = 2

if len(SENHA) < 24:
    raise SystemExit("Defina WORKER_SENHA com pelo menos 24 caracteres (a mesma no worker).")
if ENTRADA and len(ENTRADA) < 10:
    raise SystemExit("SENHA_ENTRADA precisa ter pelo menos 10 caracteres.")
DADOS.mkdir(parents=True, exist_ok=True)
ORIGEM = "/".join(SITE.split("/")[:3])  # https://nome.github.io/projeto -> https://nome.github.io
acordar = None         # quem hospeda pode pôr aqui a função que liga um worker que dorme
CHAMADAS, ESPERA = 4, float(env("ESPERA", "180"))  # quantas vezes chama o worker, e de quanto em quanto tempo
chamada = {"vezes": 0, "quando": 0.0}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
jobs: dict[str, dict] = {}
trava = threading.RLock()
ERROS, CASTIGO = 10, 600                      # tantas senhas erradas em tantos segundos, e o visitante espera
erros: dict[str, list[float]] = {}


def guardado(nome):
    try:
        return json.loads((DADOS / nome).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def guardar(nome, dados):
    tmp = DADOS / f"{nome}.tmp"
    tmp.write_text(json.dumps(dados, ensure_ascii=False), "utf-8")
    tmp.replace(DADOS / nome)


visitas: dict[str, list[float]] = guardado("uso.json")       # quem enviou, e quando, nas últimas 24 horas
convites: dict[str, dict] = guardado("convites.json")        # a chave é o resumo do código; o código fica embaralhado
ID = re.compile(r"[A-Za-z0-9_-]{22}")
FAIXA = re.compile(r"[a-z]{1,12}(-\d)?")
FORA = ("quem", "vez", "visto", "tentativas", "file")  # o visitante não precisa ver


def salvar(job):
    tmp = DADOS / job["id"] / "info.tmp"
    tmp.write_text(json.dumps(job, ensure_ascii=False), "utf-8")
    tmp.replace(DADOS / job["id"] / "info.json")


def apagar(sid):
    with trava:
        jobs.pop(sid, None)
        if ID.fullmatch(sid):
            shutil.rmtree(DADOS / sid, ignore_errors=True)


def ler_guardadas():
    for pasta in DADOS.iterdir():
        if pasta.is_dir() and ID.fullmatch(pasta.name):
            try:
                job = json.loads((pasta / "info.json").read_text("utf-8"))
                job["visto"] = time.time()  # o worker pode ter continuado enquanto a API reiniciava
                jobs[job["id"]] = job
            except (OSError, ValueError, KeyError):
                shutil.rmtree(pasta, ignore_errors=True)  # envio que ficou pela metade


def faxina():
    """Apaga o que venceu e devolve pra fila o que um worker deixou parado."""
    agora = time.time()
    with trava:
        for sid, j in list(jobs.items()):
            if agora - j["created"] > HORAS * 3600:
                apagar(sid)
            elif j["status"] == "working" and agora - j["visto"] > SUMIU:
                soltar(j, "A separação parou no meio. Tente enviar de novo.")
        for pasta in DADOS.iterdir():  # sobra de uma exclusão que não terminou
            if ID.fullmatch(pasta.name) and pasta.name not in jobs and agora - pasta.stat().st_mtime > 3600:
                shutil.rmtree(pasta, ignore_errors=True)
        for lista in (visitas, erros):
            for quem, l in list(lista.items()):
                novos = [t for t in l if agora - t < 86400]
                if len(novos) == len(l):
                    continue
                if novos:
                    lista[quem] = novos
                else:
                    del lista[quem]
                if lista is visitas:
                    guardar("uso.json", visitas)


def chamar():
    """Liga o worker se há música esperando e ninguém trabalhando. Desiste depois de algumas vezes, pra não gastar à toa."""
    with trava:
        fila = [j for j in jobs.values() if j["status"] == "queued"]
        if not acordar or not fila or any(j["status"] == "working" for j in jobs.values()):
            return
        if time.time() - chamada["quando"] < ESPERA:
            return
        if chamada["vezes"] >= CHAMADAS:
            for j in fila:
                falhar(j, "Não consegui ligar o worker. Tente de novo mais tarde.")
            chamada.update(vezes=0, quando=0.0)
            return
        chamada.update(vezes=chamada["vezes"] + 1, quando=time.time())
    try:
        acordar()
    except Exception as e:
        print("acordar:", repr(e))


def soltar(j, erro):
    if j["tentativas"] >= TENTATIVAS:
        falhar(j, erro)
    else:
        j.update(status="queued", progress=0, vez=None)
        salvar(j)


def falhar(j, erro):
    devolver(j["quem"])
    j.update(status="error", error=erro, vez=None, quem=None)
    for f in (DADOS / j["id"]).iterdir():  # não guarda o som de quem falhou
        if f.name != "info.json":
            f.unlink(missing_ok=True)
    salvar(j)


def ronda():
    while True:
        try:
            faxina()
            chamar()
        except Exception as e:
            print("faxina:", repr(e))
        time.sleep(min(30, SUMIU / 3))


ler_guardadas()
threading.Thread(target=ronda, daemon=True).start()


# ---------- quem está enviando ----------

def limpa(codigo):
    return re.sub(r"[^a-z0-9]", "", codigo.lower())


def resumo(codigo):
    return hashlib.sha256(limpa(codigo).encode()).hexdigest()


def embaralha(cid, dados):
    """Embaralha e desembaralha o código de um convite. Quem só tem o arquivo, sem a senha do servidor, não lê."""
    chave = hmac.new(SENHA.encode(), f"convite:{cid}".encode(), "sha256").digest()
    return bytes(a ^ b for a, b in zip(dados, chave))


def codigo_de(chave, c):
    """O código de um convite, para o dono copiar o link de novo. Vazio se ainda não foi guardado ou se a senha do servidor mudou."""
    codigo = embaralha(c["id"], bytes.fromhex(c.get("cofre", ""))).decode("ascii", "ignore")
    return "-".join(codigo[i:i + 4] for i in range(0, 12, 4)) if resumo(codigo) == chave else ""


def visitante(request):
    """Um apelido para o IP: dá para contar os envios sem guardar o endereço de ninguém."""
    ip = request.client.host if request.client else ""
    try:
        n = ipaddress.ip_address(ip)
        if n.version == 6:  # uma casa só costuma ter um /64 inteiro
            ip = str(ipaddress.ip_network(f"{ip}/64", strict=False))
    except ValueError:
        pass
    return hmac.new(SENHA.encode(), ip.encode(), "sha256").hexdigest()[:20]


async def quem_e(request, dono=False):
    """Diz quem está pedindo: {"tipo", "chave"} e o convite, se houver. Recusa quem não pode."""
    eu, senha = visitante(request), unquote(request.headers.get("x-senha", "")).strip()
    if not ENTRADA and not dono:
        return {"tipo": "livre", "chave": eu}
    if senha:
        if len([t for t in erros.get(eu, []) if time.time() - t < CASTIGO]) >= ERROS:
            raise HTTPException(429, "Muitas senhas erradas. Espere 10 minutos.")
        if ENTRADA and hmac.compare_digest(senha.encode(), ENTRADA.encode()):
            return {"tipo": "dono", "chave": "dono"}
        c = convites.get(resumo(senha))
        if c and not dono:
            if not codigo_de(resumo(senha), c):  # convite antigo: aprende o código quando a pessoa usa
                with trava:
                    c["cofre"] = embaralha(c["id"], limpa(senha).encode()).hex()
                    guardar("convites.json", convites)
            return {"tipo": "convite", "chave": "convite:" + c["id"], "convite": c}
        if not c:
            erros.setdefault(eu, []).append(time.time())
        await asyncio.sleep(1)  # deixa lento tentar adivinhar
        raise HTTPException(401, "Senha ou convite errado.")
    if TESTE_DIA and not dono:
        return {"tipo": "teste", "chave": eu}
    raise HTTPException(401, "Digite a senha ou o convite.")


def hoje(chave):
    return len([t for t in visitas.get(chave, []) if time.time() - t < 86400])


def contar(p):
    if p["tipo"] == "convite":
        p["convite"]["usadas"] += 1
        guardar("convites.json", convites)
        return
    for chave in [p["chave"]] + ["teste"] * (p["tipo"] == "teste"):
        visitas.setdefault(chave, []).append(time.time())
    guardar("uso.json", visitas)


def devolver(chave):
    """A separação falhou: a pessoa ganha a vez de volta. O total de testes do dia não volta, porque a placa trabalhou."""
    if not chave:
        return
    if chave.startswith("convite:"):
        for c in convites.values():
            if "convite:" + c["id"] == chave and c["usadas"]:
                c["usadas"] -= 1
                guardar("convites.json", convites)
    elif visitas.get(chave):
        visitas[chave].pop()
        guardar("uso.json", visitas)


@app.middleware("http")
async def cuidados(request: Request, call_next):
    if request.method not in ("GET", "HEAD"):
        origem = request.headers.get("origin")
        if origem and origem != ORIGEM and origem.split("://")[-1] != request.headers.get("host"):
            return JSONResponse({"detail": "Origem não permitida."}, 403)
        if request.url.path == "/api/convites":  # só o dono, e um pedido pequeno
            try:
                await quem_e(request, dono=True)
            except HTTPException as e:
                return JSONResponse({"detail": e.detail}, e.status_code)
            tam = request.headers.get("content-length", "")
            if not tam.isdigit() or int(tam) > 1000:
                return JSONResponse({"detail": "Pedido grande demais."}, 413)
        if request.url.path == "/api/songs":  # barra antes de receber o arquivo
            try:
                request.state.quem = await quem_e(request)
                pode_enviar(request.state.quem)
            except HTTPException as e:
                return JSONResponse({"detail": e.detail}, e.status_code)
            tam = request.headers.get("content-length", "")
            if not tam.isdigit():
                return JSONResponse({"detail": "Envio sem tamanho."}, 411)
            if int(tam) > MAX_MB * 2**20 + 10_000:
                return JSONResponse({"detail": f"O arquivo passa de {MAX_MB} MB."}, 413)
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Frame-Options"] = "DENY"
    return r


app.add_middleware(TrustedHostMiddleware, allowed_hosts=env("HOSTS", "localhost,127.0.0.1").split(","))
if ORIGEM:
    app.add_middleware(CORSMiddleware, allow_origins=[ORIGEM], allow_methods=["GET", "POST", "DELETE"], allow_headers=["X-Senha", "Content-Type"], max_age=3600)
app.mount("/fontes", StaticFiles(directory=STATIC / "fontes"))


# ---------- visitante ----------

def entrada():
    if not ENTRADA:
        return ""
    return f' data-teste="{TESTE_CADA}"' if TESTE_DIA else " data-senha"


@app.get("/")
def pagina():
    if SITE:
        return RedirectResponse(SITE + "/")
    html = (STATIC / "index.html").read_text("utf-8")
    horas = f"{HORAS:g}"
    galeria = f' data-galeria="{escape(GALERIA)}"' if GALERIA else ""
    html = html.replace('<body class="idle">', f'<body class="idle" data-horas="{horas}" data-minutos="{MAX_MINUTOS}" data-mb="{MAX_MB}"{galeria}{entrada()}>')
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/{nome}.js")
def script(nome: str):
    if nome not in ("tab", "estica"):
        raise HTTPException(404, "Arquivo não encontrado.")
    return FileResponse(STATIC / f"{nome}.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


def achar(sid, pronta=False):
    j = jobs.get(sid)
    if j is None or (pronta and j["status"] != "done"):
        raise HTTPException(404, "Música não encontrada. Ela pode ter sido apagada pelo prazo.")
    return j


def pode_enviar(p):
    with trava:
        andando = [j for j in jobs.values() if j["status"] in ("queued", "working")]
        if len(andando) >= MAX_FILA:
            raise HTTPException(503, "A fila está cheia agora. Tente de novo daqui a pouco.")
        if p["tipo"] == "convite":
            c = p["convite"]
            if c not in convites.values():
                raise HTTPException(401, "Este convite não vale mais.")
            if c["usadas"] >= c["limite"]:
                raise HTTPException(429, f"Seu convite já usou as {c['limite']} músicas.")
        elif p["tipo"] == "teste":
            if hoje(p["chave"]) >= TESTE_CADA:
                raise HTTPException(429, "Você já fez seu teste de hoje. Volte amanhã.")
            if hoje("teste") >= TESTE_DIA:
                raise HTTPException(429, "Os testes de hoje acabaram. Volte amanhã.")
        elif hoje(p["chave"]) >= POR_DIA:
            raise HTTPException(429, f"O limite é de {POR_DIA} músicas por dia.")
        if sum(j["quem"] == p["chave"] for j in andando) >= POR_VISITANTE:
            raise HTTPException(429, "Espere suas músicas terminarem antes de enviar outra.")
    if sum(f.stat().st_size for f in DADOS.rglob("*") if f.is_file()) > MAX_DISCO_GB * 2**30:
        raise HTTPException(503, "O servidor está sem espaço agora. Tente mais tarde.")


@app.get("/api/limites")
def limites():
    return {"horas": HORAS, "minutos": MAX_MINUTOS, "mb": MAX_MB, "senha": bool(ENTRADA) and not TESTE_DIA, "teste": TESTE_CADA if ENTRADA and TESTE_DIA else 0}


@app.get("/api/pode")
async def pode(request: Request):
    """A página pergunta antes de subir o arquivo, pra pessoa não esperar o envio à toa."""
    pode_enviar(await quem_e(request))
    return {"ok": True}


@app.get("/api/eu")
async def eu(request: Request):
    p = await quem_e(request)
    d = {"tipo": p["tipo"]}
    if p["tipo"] == "convite":
        d["restam"] = max(0, p["convite"]["limite"] - p["convite"]["usadas"])
    return d


# ---------- convites (só o dono) ----------

LETRAS = "abcdefghjkmnpqrstuvwxyz23456789"  # sem as que se confundem


def lista_de_convites():
    itens = sorted(convites.items(), key=lambda i: -i[1]["criado"])
    return {"convites": [{**{k: c[k] for k in ("id", "nome", "limite", "usadas")}, "codigo": codigo_de(r, c)} for r, c in itens], "teste": TESTE_DIA, "hoje": hoje("teste")}


@app.get("/api/convites")
async def ver_convites(request: Request):
    await quem_e(request, dono=True)
    return lista_de_convites()


@app.post("/api/convites")
def criar_convite(d: dict):  # quem pede já foi conferido em cuidados()
    nome, limite = str(d.get("nome", "")).strip()[:40], d.get("limite")
    if not nome or type(limite) is not int or not 1 <= limite <= 100:
        raise HTTPException(400, "Dê um nome e um número de músicas de 1 a 100.")
    codigo = "-".join("".join(secrets.choice(LETRAS) for _ in range(4)) for _ in range(3))
    with trava:
        if len(convites) >= 100:
            raise HTTPException(400, "Já são 100 convites. Exclua algum antes.")
        cid = secrets.token_hex(4)
        convites[resumo(codigo)] = {"id": cid, "nome": nome, "limite": limite, "usadas": 0, "criado": time.time(),
                                    "cofre": embaralha(cid, limpa(codigo).encode()).hex()}
        guardar("convites.json", convites)
        return {"codigo": codigo, **lista_de_convites()}


@app.delete("/api/convites/{cid}")
async def excluir_convite(cid: str, request: Request):
    await quem_e(request, dono=True)
    with trava:
        for k, c in list(convites.items()):
            if c["id"] == cid:
                del convites[k]
        guardar("convites.json", convites)
        return lista_de_convites()


@app.post("/api/songs")
def enviar(request: Request, file: UploadFile = File(...)):
    p = request.state.quem
    nome = Path((file.filename or "musica").replace("\\", "/")).name
    ext = Path(nome).suffix.lower()
    ext = ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext) else ".bin"
    sid = secrets.token_urlsafe(16)
    job = {"id": sid, "name": Path(nome).stem[:120] or "musica", "file": f"original{ext}", "status": "queued", "progress": 0,
           "created": time.time(), "quem": p["chave"], "vez": None, "visto": 0, "tentativas": 0}
    pasta = DADOS / sid
    pasta.mkdir()
    try:
        with open(pasta / job["file"], "wb") as out:
            shutil.copyfileobj(file.file, out, 2**20)
        with trava:  # confere de novo: outro envio pode ter entrado enquanto este subia
            pode_enviar(p)
            jobs[sid] = job
            salvar(job)
            contar(p)
    except BaseException:
        jobs.pop(sid, None)
        shutil.rmtree(pasta, ignore_errors=True)
        raise
    chamar()
    return publico(job)


def publico(j):
    d = {k: v for k, v in j.items() if k not in FORA}
    if j["status"] == "queued":
        d["frente"] = sum(o["status"] in ("queued", "working") and o["created"] < j["created"] for o in list(jobs.values()))
    d["apaga"] = j["created"] + HORAS * 3600
    return d


@app.get("/api/songs/{sid}")
def ver(sid: str):
    return publico(achar(sid))


@app.delete("/api/songs/{sid}")
def excluir(sid: str):
    achar(sid)
    apagar(sid)
    return {"ok": True}


def limpo(nome):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome).strip(" .") or "musica"


@app.get("/api/songs/{sid}/stems/{faixa}")
def faixa(sid: str, faixa: str, download: bool = False, leve: bool = False):
    j = achar(sid, True)
    nome = next((f["nome"] for f in j["faixas"] if f["key"] == faixa), None)
    if not nome:
        raise HTTPException(404, "Faixa não encontrada.")
    # A faixa nunca muda, então o navegador pode guardar e abrir na hora da próxima vez.
    guarda = {"Cache-Control": f"private, max-age={int(HORAS * 3600)}, immutable"}
    ogg = DADOS / sid / f"{faixa}.ogg"
    if leve and not download and ogg.exists():
        return FileResponse(ogg, media_type="audio/ogg", headers=guarda)
    return FileResponse(DADOS / sid / f"{faixa}.flac", media_type="audio/flac", headers=guarda,
                        filename=f"{limpo(j['name'])} - {nome.lower()}.flac" if download else None)


@app.get("/api/songs/{sid}/zip")
def tudo(sid: str):
    j = achar(sid, True)
    pasta = DADOS / sid
    with trava:
        if not (pasta / "faixas.zip").exists():
            with zipfile.ZipFile(pasta / "zip.tmp", "w", zipfile.ZIP_STORED) as z:
                for f in j["faixas"]:
                    z.write(pasta / f"{f['key']}.flac", f"{limpo(j['name'])} - {f['nome'].lower()}.flac")
            (pasta / "zip.tmp").replace(pasta / "faixas.zip")
    return FileResponse(pasta / "faixas.zip", media_type="application/zip", filename=f"{limpo(j['name'])} - faixas.zip")


# ---------- worker ----------

def do_worker(request: Request):
    if not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {SENHA}".encode()):
        raise HTTPException(401, "Senha do worker errada.")


def na_mao(sid, vez):
    """A música que este worker está fazendo. Se ela foi apagada ou passou pra outro, ele fica sabendo aqui."""
    j = jobs.get(sid)
    if j is None or j["status"] != "working" or j["vez"] != vez:
        raise HTTPException(410, "Esta música não é mais sua.")
    j["visto"] = time.time()
    return j


@app.post("/worker/proxima", dependencies=[Depends(do_worker)])
def proxima():
    with trava:
        fila = sorted((j for j in jobs.values() if j["status"] == "queued"), key=lambda j: j["created"])
        if not fila:
            return Response(status_code=204)
        j = fila[0]
        chamada.update(vezes=0, quando=0.0)  # o worker está de pé
        j.update(status="working", step="Começando", progress=0, vez=secrets.token_hex(8), visto=time.time(), tentativas=j["tentativas"] + 1)
        salvar(j)
        return {"id": j["id"], "vez": j["vez"], "file": j["file"], "minutos": MAX_MINUTOS}


@app.get("/worker/{sid}/{vez}/original", dependencies=[Depends(do_worker)])
def original(sid: str, vez: str):
    return FileResponse(DADOS / sid / na_mao(sid, vez)["file"])


@app.post("/worker/{sid}/{vez}/andamento", dependencies=[Depends(do_worker)])
def andamento(sid: str, vez: str, d: dict):
    with trava:
        na_mao(sid, vez).update(progress=min(1.0, max(0.0, float(d.get("progress", 0)))), step=str(d.get("step", ""))[:60])
    return {"ok": True}


@app.put("/worker/{sid}/{vez}/{faixa}", dependencies=[Depends(do_worker)])
async def receber(sid: str, vez: str, faixa: str, request: Request, leve: bool = False):
    na_mao(sid, vez)
    if not FAIXA.fullmatch(faixa):
        raise HTTPException(400, "Nome de faixa inválido.")
    nome = f"{faixa}.ogg" if leve else f"{faixa}.flac"
    tmp = DADOS / sid / f"{nome}.tmp"
    with open(tmp, "wb") as out:
        async for parte in request.stream():
            out.write(parte)
    na_mao(sid, vez)
    tmp.replace(DADOS / sid / nome)
    return {"ok": True}


@app.post("/worker/{sid}/{vez}/fim", dependencies=[Depends(do_worker)])
def fim(sid: str, vez: str, d: dict):
    with trava:
        j = na_mao(sid, vez)
        if d.get("erro"):
            falhar(j, str(d["erro"])[:200])
        elif d.get("falhou"):
            soltar(j, "A separação falhou. Tente enviar de novo ou use outro arquivo.")
        else:
            faixas = [{"key": f["key"], "nome": str(f["nome"])[:40]} for f in d["faixas"]]
            if not faixas or not all(FAIXA.fullmatch(f["key"]) and (DADOS / sid / f"{f['key']}.flac").exists() for f in faixas):
                raise HTTPException(400, "Faltam faixas.")
            j.update(status="done", progress=1, faixas=faixas, peaks=d["peaks"], duration=float(d["duration"]), vez=None, quem=None)
            (DADOS / sid / j["file"]).unlink(missing_ok=True)  # o arquivo enviado não serve mais pra nada
            salvar(j)
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=env("HOST", "127.0.0.1"), port=int(env("PORT", "8000")), log_level="warning",
                forwarded_allow_ips=env("PROXY", "127.0.0.1"))
