"""Worker: busca músicas na API, separa na placa de vídeo e devolve as faixas.

Só faz conexões de saída. Então pode rodar em qualquer máquina com placa de vídeo, até atrás do roteador de casa.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = os.environ.get("API", "http://127.0.0.1:8000").rstrip("/")
SENHA = os.environ.get("WORKER_SENHA", "")
TMP = Path(tempfile.mkdtemp(prefix="worker-"))
os.environ["MUSICAS"] = str(TMP)  # nunca mexe na biblioteca de quem usa o programa em casa
sys.path.insert(0, str(Path(__file__).parent.parent))


class Perdida(Exception):
    """A música foi apagada ou passou para outro worker."""


def pede(metodo, caminho, corpo=None, arquivo=None, tentativas=5):
    for n in range(tentativas):
        cab = {"Authorization": f"Bearer {SENHA}"}
        dados = None
        try:
            if arquivo:
                cab |= {"Content-Type": "application/octet-stream", "Content-Length": str(arquivo.stat().st_size)}
                dados = open(arquivo, "rb")
            elif corpo is not None:
                cab["Content-Type"] = "application/json"
                dados = json.dumps(corpo).encode()
            return urllib.request.urlopen(urllib.request.Request(API + caminho, dados, cab, method=metodo), timeout=60)
        except urllib.error.HTTPError as e:
            if e.code == 410:
                raise Perdida from None
            if e.code == 401:
                raise SystemExit("A API recusou a senha do worker.") from None
            if e.code < 500 or n == tentativas - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if n == tentativas - 1:
                raise
        finally:
            if arquivo and dados:
                dados.close()
        time.sleep(2 ** n)


def leve(app, flac):
    """Cópia menor, só para tocar no site: abre umas 3 vezes mais rápido. Quem baixa leva o FLAC."""
    ogg = TMP / f"{flac.stem}.ogg"
    subprocess.run([app.imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-nostdin", "-y", "-threads", "1", "-i", str(flac),
                    "-c:a", "libopus", "-b:a", "160k", str(ogg)], check=True)
    return ogg


def faz(app, t):
    base = f"/worker/{t['id']}/{t['vez']}"
    pasta = TMP / "musica"
    shutil.rmtree(pasta, ignore_errors=True)
    pasta.mkdir()
    job = {"id": "musica", "name": "musica", "file": t["file"], "status": "queued", "progress": 0, "created": time.time()}
    acabou, perdida = threading.Event(), threading.Event()

    def avisa():  # mantém a tela do visitante em dia e mostra que o worker está vivo
        while not acabou.wait(2):
            try:
                pede("POST", base + "/andamento", {"progress": job["progress"] * .97, "step": job.get("step", "")}, tentativas=1)
            except Perdida:
                perdida.set()
                return
            except Exception:
                pass

    fio = threading.Thread(target=avisa, daemon=True)
    fio.start()
    try:
        with pede("GET", base + "/original") as r, open(pasta / t["file"], "wb") as out:
            shutil.copyfileobj(r, out)
        app.MAX_SECONDS = t["minutos"] * 60
        app.process(job)
        faixas = [{"key": f["key"], "nome": f["nome"]} for f in app.faixas(job)]
        job["step"] = "Entregando as faixas"

        def entrega(f):
            if perdida.is_set():
                raise Perdida
            flac = app.som_da_parte("musica", f["key"])
            pede("PUT", f"{base}/{f['key']}", arquivo=flac)
            try:
                ogg = leve(app, flac)
                if ogg.stat().st_size < flac.stat().st_size:
                    pede("PUT", f"{base}/{f['key']}?leve=1", arquivo=ogg)
            except (OSError, subprocess.SubprocessError) as e:  # sem a cópia leve, o site toca o FLAC
                print("sem cópia leve:", e, flush=True)

        with ThreadPoolExecutor(3) as varios:
            list(varios.map(entrega, faixas))
        acabou.set()
        fio.join()
        pede("POST", base + "/fim", {"faixas": faixas, "duration": job["duration"], "peaks": {f["key"]: job["peaks"][f["key"]] for f in faixas}})
        print("pronta")
    except Perdida:
        print("a música saiu da fila no meio")
    except app.UserError as e:
        pede("POST", base + "/fim", {"erro": str(e)})
    except Exception:
        traceback.print_exc()
        pede("POST", base + "/fim", {"falhou": True})
    finally:
        acabou.set()
        shutil.rmtree(pasta, ignore_errors=True)


def main(ate_acabar=False):
    """Com ate_acabar, desliga quando a fila esvazia. É assim que ele roda onde a placa de vídeo é cobrada por segundo."""
    if len(SENHA) < 24:
        raise SystemExit("Defina WORKER_SENHA (a mesma da API).")
    import app
    print("Worker ligado em", API, flush=True)
    falhas = 0
    while True:
        try:
            with pede("POST", "/worker/proxima", {}) as r:
                t = json.load(r) if r.status == 200 else None
            falhas = 0
            if t:
                faz(app, t)
                continue
            if ate_acabar:
                return
        except Perdida:
            pass
        except Exception as e:
            print("sem contato com a API:", e, flush=True)
            falhas += 1
            if ate_acabar and falhas == 3:
                raise
        time.sleep(2)


if __name__ == "__main__":
    try:
        main("--ate-acabar" in sys.argv)
    except KeyboardInterrupt:
        pass
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
