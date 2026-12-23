"""API e worker no Modal. Os dois dormem quando ninguém usa, e dormindo não gastam crédito.

uso: modal deploy publico/modal_app.py     (o passo a passo está em MODAL.md)
"""
import modal

RAIZ = modal.is_local() and __import__("pathlib").Path(__file__).resolve().parent.parent
PLACA = "A10"

app = modal.App("separador")
segredos = modal.Secret.from_name("separador")  # WORKER_SENHA, SENHA_ENTRADA e SITE
dados = modal.Volume.from_name("separador-dados", create_if_missing=True)


def com(imagem, *arquivos):
    """Copia arquivos do projeto para dentro da imagem."""
    if RAIZ:
        for a in arquivos:
            imagem = (imagem.add_local_dir if (RAIZ / a).is_dir() else imagem.add_local_file)(str(RAIZ / a), f"/app/{a}", copy=True)
    return imagem


base = modal.Image.debian_slim(python_version="3.12")
leve = com(base.pip_install("fastapi", "uvicorn", "python-multipart"), "publico/api.py", "static").env(
    {"STATIC": "/app/static", "DADOS": "/dados", "HOSTS": "*.modal.run", "MAX_MB": "60", "POR_DIA": "30",
     "GALERIA": "https://okktsu.github.io/separador-de-instrumentos/exemplos/",
     "TESTE_DIA": "0"})  # músicas por dia para quem não tem senha nem convite; 0 deixa fechado
# Os modelos entram na imagem: assim o worker acorda sem precisar baixar 1 GB toda vez.
pesada = com(base, "requirements.txt").run_commands("pip install --no-cache-dir -r /app/requirements.txt")
pesada = com(pesada, "baixar_modelos.py").run_commands("python /app/baixar_modelos.py --sim")
pesada = com(pesada, "app.py", "separador.py", "transcrever.py", "cifra.py", "static", "publico/worker.py")


# O tempo máximo protege o crédito: uma música de 10 minutos leva uns 6.
@app.function(image=pesada, gpu=PLACA, cpu=2, memory=8192, secrets=[segredos], max_containers=1, timeout=1800, scaledown_window=5)
def separar(api):
    import os
    import sys
    os.environ["API"] = api
    sys.path.insert(0, "/app/publico")
    import worker
    worker.main(ate_acabar=True)


# Uma cópia só: a fila mora nela. O volume guarda tudo quando ela dorme.
@app.function(image=leve, cpu=0.5, memory=512, secrets=[segredos], volumes={"/dados": dados}, max_containers=1, timeout=1800, scaledown_window=60)
@modal.concurrent(max_inputs=100)
@modal.asgi_app()
def api():
    import sys
    sys.path.insert(0, "/app/publico")
    import api as servidor
    endereco = api.get_web_url()
    servidor.acordar = lambda: separar.spawn(endereco)
    return servidor.app


# Acorda a API de tempos em tempos só para ela apagar o que venceu.
@app.function(image=base, schedule=modal.Period(hours=6), timeout=300)
def faxina():
    import time
    import urllib.request
    urllib.request.urlopen(api.get_web_url() + "/api/limites", timeout=120).read()
    time.sleep(5)
