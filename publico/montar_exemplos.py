"""Monta a demonstração: a mesa com músicas já separadas, sem senha e sem servidor. Serve para GitHub Pages.

As músicas ficam descritas em exemplos.json. Os arquivos delas ficam na pasta publico/originais, que não vai para o GitHub.
uso: python publico/montar_exemplos.py [pasta, padrão docs]
"""
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from multiprocessing import get_context
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parent
SITE = "https://okktsu.github.io/separador-de-instrumentos/"
CHAMADA = "Mesa de som no navegador: a IA separa a música em voz, bateria, baixo, guitarras, piano e resto. Abra e mexa."


def separa(musica, pasta):
    """Separa uma música e guarda cada faixa em MP3, que toca em qualquer navegador."""
    import app
    job = {"id": pasta.name, "name": musica["name"], "file": "original" + Path(musica["arquivo"]).suffix, "status": "queued", "progress": 0, "created": time.time()}
    origem = app.LIB / job["id"]
    origem.mkdir(parents=True)
    (origem / job["file"]).write_bytes((AQUI / "originais" / musica["arquivo"]).read_bytes())
    app.process(job)
    pasta.mkdir(parents=True, exist_ok=True)
    faixas = [{"key": f["key"], "nome": f["nome"]} for f in app.faixas(job)]
    for f in faixas:
        subprocess.run([app.imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-nostdin", "-y", "-i", str(app.som_da_parte(job["id"], f["key"])),
                        "-map_metadata", "-1", "-c:a", "libmp3lame", "-q:a", "2", str(pasta / f"{f['key']}.mp3")], check=True)
    return {"duration": job["duration"], "faixas": faixas, "peaks": {f["key"]: job["peaks"][f["key"]] for f in faixas}}


def main():
    destino = Path(sys.argv[1]) if len(sys.argv) > 1 else RAIZ / "docs"
    lista = destino / "exemplos" / "lista.json"
    prontas = {m["id"]: m for m in json.loads(lista.read_text("utf-8"))} if lista.exists() else {}
    saida = []
    with tempfile.TemporaryDirectory(prefix="exemplos-", ignore_cleanup_errors=True) as tmp:
        os.environ["MUSICAS"] = tmp  # nunca mexe na biblioteca de quem usa o programa em casa
        sys.path.insert(0, str(RAIZ))
        for m in json.loads((AQUI / "exemplos.json").read_text("utf-8")):
            feita = prontas.get(m["id"])
            if not feita:  # cada música num processo novo, pra começar com a memória da placa de vídeo limpa
                with get_context("spawn").Pool(1) as novo:
                    feita = novo.apply(separa, (m, lista.parent / m["id"]))
            dados = {k: v for k, v in m.items() if k != "arquivo"}
            saida.append({**dados, "status": "done", **{k: feita[k] for k in ("duration", "faixas", "peaks")}})
            # guarda a cada música: se uma falhar, é só rodar de novo que as prontas ficam
            lista.write_text(json.dumps(saida, ensure_ascii=False), "utf-8", newline="\n")
            print(m["name"], "pronta", flush=True)

    from montar_site import monta
    meta = {"og:title": "Separador de instrumentos", "og:description": CHAMADA, "og:type": "website", "og:url": SITE, "og:image": SITE + "tela.jpg"}
    cabeca = f'<meta name="description" content="{html.escape(CHAMADA)}">\n' + "".join(f'<meta property="{k}" content="{html.escape(v)}">\n' for k, v in meta.items())
    monta('<body class="idle" data-exemplos>', destino, cabeca)
    shutil.copy(RAIZ / "tela.jpg", destino / "tela.jpg")  # a imagem que aparece quando alguém compartilha o link
    print("Demonstração pronta em", destino)


if __name__ == "__main__":
    main()
