"""Separador de instrumentos: servidor local (FastAPI + Demucs)."""
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from pathlib import Path
from urllib.parse import quote, urlencode

ROOT = Path(__file__).parent
LIB = Path(os.environ.get("MUSICAS", ROOT / "musicas"))
LIB.mkdir(exist_ok=True)

import imageio_ffmpeg
import numpy as np
import soundfile as sf
import torch
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

import transcrever
import separador
from separador import separar

PORT = int(os.environ.get("PORT", "8765"))
RATE = 44100
MAX_SECONDS = 15 * 60
MAX_BYTES = 500 * 1024 * 1024
STEMS = {"vocals": "Voz", "drums": "Bateria", "bass": "Baixo", "guitar": "Guitarra", "piano": "Piano", "other": "Resto"}
DUPLAS = ("guitar", "bass", "drums")  # faixas que podem ter dois do mesmo instrumento
DIVISAO = 2  # aumente quando a divisão das guitarras melhorar, para refazer a das músicas guardadas

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
jobs: dict[str, dict] = {}
todo: queue.Queue[str] = queue.Queue()
lock = threading.Lock()
tab_lock = threading.Lock()
TAB_VERSAO = 3  # aumente quando a transcrição mudar, para refazer as guardadas


class UserError(Exception):
    """Erro com mensagem pronta para mostrar na tela."""


def save(job):
    with lock:
        folder = LIB / job["id"]
        if folder.exists():
            tmp = folder / "info.tmp"
            tmp.write_text(json.dumps(job, ensure_ascii=False), "utf-8")
            tmp.replace(folder / "info.json")


def decode(path: Path) -> np.ndarray:
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-nostdin", "-i", str(path),
           "-map", "0:a:0", "-t", str(MAX_SECONDS + 1), "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"]
    run = subprocess.run(cmd, capture_output=True)
    audio = np.frombuffer(run.stdout, dtype=np.float32).reshape(-1, 2).T.copy()
    if run.returncode or audio.shape[1] < RATE // 2:
        print(run.stderr.decode(errors="replace"))
        raise UserError("Não consegui ler esse arquivo como áudio. Tente um MP3 ou WAV.")
    if audio.shape[1] > MAX_SECONDS * RATE:
        raise UserError(f"A música passa de {MAX_SECONDS // 60} minutos. Corte um trecho e tente de novo.")
    return audio


def process(job):
    folder = LIB / job["id"]
    job.update(status="working", step="Lendo o arquivo", progress=0)
    audio = decode(folder / job["file"])
    job["step"] = "Separando os instrumentos"
    stems = separar(audio, lambda p: job.update(progress=p * 0.8))
    job.update(step="Salvando as faixas", progress=0.8)
    # O mesmo ajuste em todas as faixas evita distorção sem mudar o equilíbrio entre elas.
    scale = 1 / max(1.0, max(float(np.abs(s).max()) for s in stems.values()))
    peaks = {}
    for name, data in stems.items():
        data = data * scale
        sf.write(folder / f"{name}.flac", data.T, RATE, subtype="PCM_16")
        blocks = np.array_split(np.abs(data).max(0), min(1600, data.shape[1]))
        peaks[name] = [float(b.max()) for b in blocks]
    top = max(max(p) for p in peaks.values()) or 1
    job["peaks"] = {k: [round(x / top, 3) for x in p] for k, p in peaks.items()}
    job["duration"] = audio.shape[1] / RATE
    del stems
    job["step"] = "Separando as guitarras"
    dividir(job)
    job.update(status="done", progress=1)
    save(job)


def dividir(job):
    """Procura dois do mesmo instrumento em cada faixa. Se uma falhar, ela continua inteira."""
    for i, fam in enumerate(DUPLAS):
        try:
            with tab_lock:
                achar_partes(job, fam)
        except Exception:
            traceback.print_exc()
        if job["status"] != "done":
            job["progress"] = 0.8 + 0.19 * (i + 1) / len(DUPLAS)
    job["divisao"] = DIVISAO
    save(job)


def worker():
    while True:
        job = jobs.get(todo.get())
        if job is None:
            continue
        if job["status"] == "done":  # separada antes de o programa saber dividir instrumentos iguais
            dividir(job)
            continue
        try:
            process(job)
        except Exception as e:
            traceback.print_exc()
            job.update(status="error", error=str(e) if isinstance(e, UserError)
                       else "A separação falhou. O detalhe do erro está na janela do programa.")
            save(job)


def limpar_divisao(job):
    """Tira a divisão antiga das guitarras (e das vozes, que não se dividem mais) antes de refazer."""
    refazer = [k for f in ("guitar", "vocals") for k in job.get("partes", {}).get(f, [])]
    if not refazer:
        return
    job["partes"] = {f: p for f, p in job["partes"].items() if f in ("bass", "drums")}
    job["peaks"] = {k: p for k, p in job["peaks"].items() if k in STEMS or k not in refazer}
    save(job)
    d = guardadas(job["id"])
    d["inst"] = {k: n for k, n in d["inst"].items() if k not in refazer}
    guardar(job["id"], d)
    for k in refazer:
        (LIB / job["id"] / f"parte-{k}.flac").unlink(missing_ok=True)


def startup():
    for folder in LIB.iterdir():
        try:
            job = json.loads((folder / "info.json").read_text("utf-8"))
        except (OSError, ValueError):
            continue
        jobs[job["id"]] = job
        if job["status"] not in ("done", "error"):  # o programa foi fechado no meio
            job["status"] = "queued"
            todo.put(job["id"])
        elif job["status"] == "done" and job.get("divisao") != DIVISAO:
            limpar_divisao(job)
            todo.put(job["id"])
    threading.Thread(target=worker, daemon=True).start()


def find(sid: str, done=False) -> dict:
    job = jobs.get(sid)
    if job is None or (done and job["status"] != "done"):
        raise HTTPException(404, "Música não encontrada.")
    return job


@app.middleware("http")
async def same_origin(request: Request, call_next):
    # Impede que outros sites abertos no navegador mexam na biblioteca.
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and origin != f"http://{request.headers.get('host')}":
        return JSONResponse({"detail": "Origem não permitida."}, 403)
    return await call_next(request)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


app.mount("/fontes", StaticFiles(directory=ROOT / "static" / "fontes"))


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/songs")
def songs():
    ordered = sorted(jobs.values(), key=lambda j: j["created"], reverse=True)
    return [{k: j[k] for k in ("id", "name", "status")} for j in ordered]


@app.get("/api/songs/{sid}")
def song(sid: str):
    job = find(sid)
    return job | {"faixas": faixas(job)}


@app.post("/api/songs")
def add(file: UploadFile = File(...)):
    original = Path(file.filename or "musica")
    ext = original.suffix.lower() if re.fullmatch(r"\.[A-Za-z0-9]{1,5}", original.suffix) else ".bin"
    if file.size and file.size > MAX_BYTES:
        raise HTTPException(413, "O arquivo passa de 500 MB.")
    sid = uuid.uuid4().hex[:12]
    folder = LIB / sid
    folder.mkdir()
    with open(folder / f"original{ext}", "wb") as out:
        shutil.copyfileobj(file.file, out)
    job = {"id": sid, "name": original.stem[:120] or "musica", "file": f"original{ext}",
           "status": "queued", "progress": 0, "created": time.time()}
    jobs[sid] = job
    save(job)
    todo.put(sid)
    return job


@app.delete("/api/songs/{sid}")
def delete(sid: str):
    job = find(sid)
    if job["status"] not in ("done", "error"):
        raise HTTPException(409, "Espere a separação terminar para excluir.")
    with lock:
        jobs.pop(sid)
        shutil.rmtree(LIB / sid, ignore_errors=True)
    return {"ok": True}


def safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "musica"


@app.get("/api/songs/{sid}/stems/{stem}")
def stem_file(sid: str, stem: str, download: bool = False):
    job = find(sid, done=True)
    nome = next((f["nome"] for f in faixas(job) if f["key"] == stem), None)
    if not nome:
        raise HTTPException(404, "Faixa não encontrada.")
    return FileResponse(som_da_parte(sid, stem), media_type="audio/flac", filename=f"{safe(job['name'])} - {nome.lower()}.flac" if download else None)


@app.get("/api/songs/{sid}/zip")
def zip_all(sid: str):
    job = find(sid, done=True)
    path = LIB / sid / "faixas.zip"
    with lock:
        if not path.exists():
            tmp = path.with_suffix(".tmp")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
                for f in faixas(job):
                    z.write(som_da_parte(sid, f["key"]), f"{safe(job['name'])} - {f['nome'].lower()}.flac")
            tmp.replace(path)
    return FileResponse(path, media_type="application/zip", filename=f"{safe(job['name'])} - faixas.zip")


def guardadas(sid: str) -> dict:
    """O que já foi transcrito desta música: ritmo, acordes e notas de cada parte."""
    try:
        d = json.loads((LIB / sid / "transcricao.json").read_text("utf-8"))
    except (OSError, ValueError):
        d = {}
    if d.get("versao") == TAB_VERSAO:
        return d
    novo = {"versao": TAB_VERSAO, "ritmo": None, "inst": {}}
    if d.get("versao") in (1, 2):  # dos formatos antigos aproveita o ritmo e o baixo, que não mudaram
        novo["ritmo"] = d.get("ritmo") or {"batidas": d["batidas"], "inicio": d["inicio"]}
        baixo = d["notas"] if d["versao"] == 1 else d["inst"].get("bass")
        if baixo:
            novo["inst"]["bass"] = baixo
    return novo


def guardar(sid: str, d: dict):
    pasta = LIB / sid
    if pasta.exists():
        tmp = pasta / "transcricao.tmp"
        tmp.write_text(json.dumps(d), "utf-8")
        tmp.replace(pasta / "transcricao.json")


FAMILIAS = {"drums": "Bateria", "bass": "Baixo", "guitar": "Guitarra", "piano": "Piano"}


def som_da_parte(sid: str, inst: str) -> Path:
    fam = transcrever.familia(inst)
    return LIB / sid / (f"{inst}.flac" if inst == fam else f"parte-{inst}.flac")


def escrever(sid: str, inst: str, partes: list[str]) -> list[dict]:
    """As notas de um instrumento. Quando há duas guitarras, cada uma é lida sem a sobra da outra."""
    arq = som_da_parte(sid, inst)
    if len(partes) < 2 or transcrever.familia(inst) != "guitar":
        return transcrever.transcrever(arq, inst)
    outra = som_da_parte(sid, next(k for k in partes if k != inst))
    a, b = (sf.read(p, dtype="float32")[0] for p in (arq, outra))
    with tempfile.TemporaryDirectory() as tmp:
        limpa = Path(tmp) / "limpa.flac"
        sf.write(limpa, np.clip(separador.sem_sobra(a, b), -1, 1), RATE)
        return transcrever.transcrever(limpa, inst)


def faixas(job) -> list[dict]:
    """Os canais da mesa: cada instrumento, ou cada parte dele quando há dois iguais."""
    out = []
    for k, nome in STEMS.items():
        p = job.get("partes", {}).get(k, [])
        out += nomes(p) if len(p) > 1 else [{"key": k, "nome": nome}]
    return out


def achar_partes(job: dict, fam: str) -> list[str]:
    """Descobre se há dois do mesmo instrumento e guarda o som de cada um. Use com tab_lock."""
    feitas = job.get("partes", {})
    if fam not in DUPLAS:
        return [fam]
    if fam in feitas:
        return feitas[fam]
    pasta, partes = LIB / job["id"], [fam]
    audio = sf.read(pasta / f"{fam}.flac", dtype="float32", always_2d=True)[0].T
    dupla = separador.separar_guitarras(audio) if fam == "guitar" else separador.separar_lados(audio)
    picos = dict(job["peaks"])
    if dupla:
        n = RATE // 2
        volume = lambda x: np.array([np.sqrt((x[:, i:i + n] ** 2).mean()) for i in range(0, x.shape[1], n)])
        forte = np.percentile(volume(audio), 95)
        # Só conta como outro instrumento se tocar de verdade: ao menos 6 segundos num volume que se ouve.
        toca = [(volume(x) > max(1e-3, forte * 10 ** (-16 / 20))).sum() * 0.5 >= 6 for x in dupla]
        if all(toca):
            partes = [f"{fam}-1", f"{fam}-2"]
            escala = max(picos[fam]) / (float(np.abs(audio).max()) or 1)
            for k, x in zip(partes, dupla):
                sf.write(pasta / f"parte-{k}.flac", np.clip(x, -1, 1).T, RATE, subtype="PCM_16")
                picos[k] = [round(float(b.max()) * escala, 3) for b in np.array_split(np.abs(x).max(0), min(1600, x.shape[1]))]
        elif fam == "guitar":
            partes = ["guitar-1" if toca[0] else "guitar-2"]
            shutil.copyfile(pasta / "guitar.flac", pasta / f"parte-{partes[0]}.flac")
    job.update(peaks=picos, partes=feitas | {fam: partes})
    save(job)
    with lock:
        (pasta / "faixas.zip").unlink(missing_ok=True)  # o zip é refeito com as faixas novas
    return partes


def tablatura(sid: str, inst: str, inicio: int | None, cordas: int | None) -> dict:
    job = find(sid, done=True)
    d = guardadas(sid)
    if inst not in d["inst"]:
        raise HTTPException(404, "Essa tablatura ainda não foi gerada.")
    dados = d["ritmo"] | {"notas": d["inst"][inst], "acordes": d.get("acordes")}
    return transcrever.partitura(dados, inst, inicio, cordas) | {"musica": job["name"]}


def nomes(partes):
    return [{"key": k, "inst": k, "nome": transcrever.INST[k]["nome"]} for k in partes]


@app.get("/api/songs/{sid}/tablaturas")
def tablaturas(sid: str):
    job = find(sid, done=True)
    d = guardadas(sid)
    # Canal quase todo mudo não tem o que transcrever.
    vazio = lambda k: sum(v > 0.06 for v in job["peaks"][k]) < 0.02 * len(job["peaks"][k])
    feita = lambda f: all(k in d["inst"] for k in job.get("partes", {}).get(f, [f]))
    return {"prontas": nomes(k for k in transcrever.INST if k in d["inst"]),
            "gerar": [{"inst": f, "nome": n, "vazio": vazio(f)} for f, n in FAMILIAS.items() if not feita(f)]}


@app.post("/api/songs/{sid}/tablaturas/{fam}")
def gerar_tablaturas(sid: str, fam: str):
    job = find(sid, done=True)
    if fam not in FAMILIAS:
        raise HTTPException(404, "Esse instrumento não tem tablatura.")
    with tab_lock:  # uma de cada vez
        d, pasta = guardadas(sid), LIB / sid
        partes = achar_partes(job, fam)
        d["ritmo"] = d["ritmo"] or transcrever.ritmo(pasta)
        if not d.get("acordes"):  # os acordes também dizem onde o compasso começa, então valem para todos
            baixo = d["inst"].get("bass") or transcrever.transcrever(pasta / "bass.flac", "bass")
            d["acordes"] = transcrever.harmonia(pasta, d["ritmo"], baixo)
        for k in partes:
            if k not in d["inst"]:
                d["inst"][k] = escrever(sid, k, partes)
        guardar(sid, d)
    return nomes(partes)


@app.get("/api/songs/{sid}/tablatura/{inst}")
def ver_tablatura(sid: str, inst: str, inicio: int | None = None, cordas: int | None = None):
    return tablatura(sid, inst, inicio, cordas)


def pdf(sid: str, inst: str, inicio: int | None, cordas: int | None) -> bytes:
    """Imprime a janela da tablatura em PDF com o Edge, que já vem no Windows."""
    achar = [Path(os.environ.get(v, "")) / r"Microsoft\Edge\Application\msedge.exe" for v in ("ProgramFiles(x86)", "ProgramFiles")]
    edge = next((e for e in achar if e.is_file()), None)
    if not edge:
        raise HTTPException(501, "Pra gerar o PDF é preciso ter o Microsoft Edge. Abra em outra janela e use Ctrl+P.")
    q = {"musica": sid, "inst": inst, "pdf": 1} | {k: v for k, v in (("inicio", inicio), ("cordas", cordas)) if v is not None}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        out = Path(tmp) / "t.pdf"
        try:
            subprocess.run([str(edge), "--headless=new", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer", "--window-size=1100,1400",
                            f"--user-data-dir={tmp}\\perfil", "--virtual-time-budget=15000", f"--print-to-pdf={out}",
                            f"http://localhost:{PORT}/tablatura?{urlencode(q)}"], capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            pass
        if not out.exists():
            raise HTTPException(500, "O PDF não saiu. Abra em outra janela e use Ctrl+P.")
        return out.read_bytes()


@app.get("/api/songs/{sid}/tablatura/{inst}/{tipo}")
def baixar_tablatura(sid: str, inst: str, tipo: str, inicio: int | None = None, cordas: int | None = None):
    if tipo not in ("pdf", "mid", "musicxml"):
        raise HTTPException(404, "Formato não encontrado.")
    p = tablatura(sid, inst, inicio, cordas)
    corpo, mime = {
        "pdf": lambda: (pdf(sid, inst, inicio, cordas), "application/pdf"),
        "mid": lambda: (transcrever.midi(p), "audio/midi"),
        "musicxml": lambda: (transcrever.musicxml(p, p["musica"]), "application/vnd.recordare.musicxml+xml"),
    }[tipo]()
    arquivo = quote(f"{safe(p['musica'])} - {p['nome'].lower()}.{tipo}")
    return Response(corpo, media_type=mime, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{arquivo}"})


@app.get("/tablatura")
def janela_tablatura():
    return FileResponse(ROOT / "static" / "tablatura.html", headers={"Cache-Control": "no-cache"})


@app.get("/{nome}.js")
def script(nome: str):
    if nome not in ("tab", "estica"):
        raise HTTPException(404, "Arquivo não encontrado.")
    return FileResponse(ROOT / "static" / f"{nome}.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn
    startup()
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "processador (mais lento)"
    print(f"\n  Separador de instrumentos: http://localhost:{PORT}\n  Usando: {gpu}\n  Feche esta janela para desligar.\n")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
