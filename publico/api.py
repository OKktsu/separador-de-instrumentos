"""API pública: recebe a música, põe na fila e entrega as faixas. Não usa IA nem placa de vídeo.

Quem separa é o worker.py, que pode rodar em outra máquina: ele busca trabalho aqui com uma senha.
Não há contas. O endereço de cada música é um código impossível de adivinhar, guardado no navegador de quem enviou.
"""
import hmac
import json
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

env = os.environ.get
STATIC = Path(env("STATIC", Path(__file__).parent.parent / "static"))
DADOS = Path(env("DADOS", Path(__file__).parent / "dados"))
SENHA = env("WORKER_SENHA", "")
HORAS = float(env("HORAS", "24"))              # depois disso tudo é apagado
MAX_MB = int(env("MAX_MB", "100"))
MAX_MINUTOS = int(env("MAX_MINUTOS", "10"))    # quem confere é o worker
MAX_FILA = int(env("MAX_FILA", "30"))
MAX_DISCO_GB = float(env("MAX_DISCO_GB", "20"))
POR_VISITANTE = int(env("POR_VISITANTE", "2"))  # músicas ao mesmo tempo
POR_DIA = int(env("POR_DIA", "10"))
SUMIU = float(env("SUMIU", "90"))              # segundos sem notícia do worker até devolver a música pra fila
TENTATIVAS = 2

if len(SENHA) < 24:
    raise SystemExit("Defina WORKER_SENHA com pelo menos 24 caracteres (a mesma no worker).")
DADOS.mkdir(parents=True, exist_ok=True)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
jobs: dict[str, dict] = {}
visitas: dict[str, list[float]] = {}  # só na memória: some quando o programa reinicia
trava = threading.RLock()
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
        for ip, l in list(visitas.items()):
            visitas[ip] = [t for t in l if agora - t < 86400]
            if not visitas[ip]:
                del visitas[ip]


def soltar(j, erro):
    if j["tentativas"] >= TENTATIVAS:
        falhar(j, erro)
    else:
        j.update(status="queued", progress=0, vez=None)
        salvar(j)


def falhar(j, erro):
    j.update(status="error", error=erro, vez=None, quem=None)
    for f in (DADOS / j["id"]).iterdir():  # não guarda o som de quem falhou
        if f.name != "info.json":
            f.unlink(missing_ok=True)
    salvar(j)


def ronda():
    while True:
        try:
            faxina()
        except Exception as e:
            print("faxina:", repr(e))
        time.sleep(min(30, SUMIU / 3))


ler_guardadas()
threading.Thread(target=ronda, daemon=True).start()


@app.middleware("http")
async def cuidados(request: Request, call_next):
    if request.method not in ("GET", "HEAD"):
        origem = request.headers.get("origin")
        if origem and origem.split("://")[-1] != request.headers.get("host"):
            return JSONResponse({"detail": "Origem não permitida."}, 403)
        if request.url.path == "/api/songs":  # barra antes de receber o arquivo
            tam = request.headers.get("content-length", "")
            if not tam.isdigit():
                return JSONResponse({"detail": "Envio sem tamanho."}, 411)
            if int(tam) > MAX_MB * 2**20 + 10_000:
                return JSONResponse({"detail": f"O arquivo passa de {MAX_MB} MB."}, 413)
            try:
                pode_enviar(request.client.host)
            except HTTPException as e:
                return JSONResponse({"detail": e.detail}, e.status_code)
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Frame-Options"] = "DENY"
    return r


app.add_middleware(TrustedHostMiddleware, allowed_hosts=env("HOSTS", "localhost,127.0.0.1").split(","))
app.mount("/fontes", StaticFiles(directory=STATIC / "fontes"))


# ---------- visitante ----------

@app.get("/")
def pagina():
    html = (STATIC / "index.html").read_text("utf-8")
    horas = f"{HORAS:g}"
    html = html.replace('<body class="idle">', f'<body class="idle" data-horas="{horas}" data-minutos="{MAX_MINUTOS}" data-mb="{MAX_MB}">')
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


def pode_enviar(ip):
    with trava:
        andando = [j for j in jobs.values() if j["status"] in ("queued", "working")]
        if len(andando) >= MAX_FILA:
            raise HTTPException(503, "A fila está cheia agora. Tente de novo daqui a pouco.")
        if sum(j["quem"] == ip for j in andando) >= POR_VISITANTE:
            raise HTTPException(429, "Espere suas músicas terminarem antes de enviar outra.")
        if len([t for t in visitas.get(ip, []) if time.time() - t < 86400]) >= POR_DIA:
            raise HTTPException(429, f"O limite é de {POR_DIA} músicas por dia.")
    if sum(f.stat().st_size for f in DADOS.rglob("*") if f.is_file()) > MAX_DISCO_GB * 2**30:
        raise HTTPException(503, "O servidor está sem espaço agora. Tente mais tarde.")


@app.get("/api/pode")
def pode(request: Request):
    """A página pergunta antes de subir o arquivo, pra pessoa não esperar o envio à toa."""
    pode_enviar(request.client.host)
    return {"ok": True}


@app.post("/api/songs")
def enviar(request: Request, file: UploadFile = File(...)):
    ip = request.client.host
    nome = Path((file.filename or "musica").replace("\\", "/")).name
    ext = Path(nome).suffix.lower()
    ext = ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext) else ".bin"
    sid = secrets.token_urlsafe(16)
    job = {"id": sid, "name": Path(nome).stem[:120] or "musica", "file": f"original{ext}", "status": "queued", "progress": 0,
           "created": time.time(), "quem": ip, "vez": None, "visto": 0, "tentativas": 0}
    pasta = DADOS / sid
    pasta.mkdir()
    try:
        with open(pasta / job["file"], "wb") as out:
            shutil.copyfileobj(file.file, out, 2**20)
        with trava:  # confere de novo: outro envio pode ter entrado enquanto este subia
            pode_enviar(ip)
            visitas.setdefault(ip, []).append(time.time())
            jobs[sid] = job
            salvar(job)
    except BaseException:
        jobs.pop(sid, None)
        shutil.rmtree(pasta, ignore_errors=True)
        raise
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
def faixa(sid: str, faixa: str, download: bool = False):
    j = achar(sid, True)
    nome = next((f["nome"] for f in j["faixas"] if f["key"] == faixa), None)
    if not nome:
        raise HTTPException(404, "Faixa não encontrada.")
    return FileResponse(DADOS / sid / f"{faixa}.flac", media_type="audio/flac",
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
async def receber(sid: str, vez: str, faixa: str, request: Request):
    na_mao(sid, vez)
    if not FAIXA.fullmatch(faixa):
        raise HTTPException(400, "Nome de faixa inválido.")
    tmp = DADOS / sid / f"{faixa}.tmp"
    with open(tmp, "wb") as out:
        async for parte in request.stream():
            out.write(parte)
    na_mao(sid, vez)
    tmp.replace(DADOS / sid / f"{faixa}.flac")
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
