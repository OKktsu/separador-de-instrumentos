"""Monta a página para hospedar parada, como no GitHub Pages. Os limites vêm da própria API.

uso: python publico/montar_site.py https://endereco-da-api [pasta, padrão docs]
"""
import html
import json
import shutil
import sys
import urllib.request
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"


def monta(corpo, destino, cabeca=""):
    """Copia a página para uma pasta parada, com os dados dela no <body>."""
    pagina = (STATIC / "index.html").read_text("utf-8")
    # a página fica numa subpasta (nome.github.io/projeto), então os endereços não podem começar com barra
    for de, para in [('<body class="idle">', corpo), ("url(/fontes/", "url(fontes/"), ('src="/tab.js"', 'src="tab.js"'),
                     ('src="/estica.js"', 'src="estica.js"'), ("'/estica.js'", "'estica.js'"), ("</title>\n", "</title>\n" + cabeca)]:
        if de not in pagina:
            raise SystemExit(f"A página mudou e não achei: {de}")
        pagina = pagina.replace(de, para)
    destino.mkdir(parents=True, exist_ok=True)
    (destino / "index.html").write_text(pagina, "utf-8", newline="\n")
    (destino / ".nojekyll").touch()
    for nome in ("tab.js", "estica.js"):
        shutil.copy(STATIC / nome, destino / nome)
    shutil.copytree(STATIC / "fontes", destino / "fontes", dirs_exist_ok=True)


def main():
    if len(sys.argv) < 2 or not sys.argv[1].startswith(("https://", "http://127.0.0.1", "http://localhost")):
        raise SystemExit(__doc__)
    api, destino = sys.argv[1].rstrip("/"), Path(sys.argv[2] if len(sys.argv) > 2 else STATIC.parent / "docs")
    with urllib.request.urlopen(api + "/api/limites", timeout=120) as r:  # se ela dormia, demora um pouco
        lim = json.load(r)
    corpo = (f'<body class="idle" data-api="{html.escape(api)}" data-horas="{lim["horas"]:g}" '
             f'data-minutos="{lim["minutos"]}" data-mb="{lim["mb"]}"{" data-senha" if lim["senha"] else ""}'
             + (f' data-teste="{lim["teste"]}"' if lim.get("teste") else "") + ">")
    monta(corpo, destino)
    print("Página pronta em", destino)


if __name__ == "__main__":
    main()
