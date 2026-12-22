"""Baixa os modelos de IA para a pasta modelos/ e confere cada arquivo.

Os modelos não fazem parte deste projeto: cada um tem autor e licença próprios.
uso: python baixar_modelos.py          mostra a lista e pergunta antes de baixar
     python baixar_modelos.py --sim    baixa sem perguntar (servidores)
"""
import hashlib
import http.client
import sys
import time
import urllib.request
from pathlib import Path

PASTA = Path(__file__).resolve().parent / "modelos"
HF = "https://huggingface.co"
GUITARRAS = f"{HF}/listra92/MyModels/resolve/aae55d81e0bce315bcb17bcf46c40f23cce41f5b/misc"
# (o que é, licença, [(arquivo, endereço, bytes, sha256)])
MODELOS = [
    ("BS-RoFormer SW: separa os instrumentos", "desconhecida, o autor não declarou", [
        ("bs-roformer-sw/BS-Rofo-SW-Fixed.ckpt",
         f"{HF}/enerjazzer/BS-ROFO-SW-Fixed/resolve/a443a2985534b3bc815ef54a5d446c6a0390f974/BS-Rofo-SW-Fixed.ckpt",
         699412152, "24e7d35ee9c64415673d3fd33e06a67cac2c103c5df6267ba1576459c775916e")]),
    ("Demucs 6s: reforça o baixo", "em dúvida, o autor já falou em uso para pesquisa", [
        ("hub/checkpoints/5c90dfd2-34c22ccb.th",
         "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/5c90dfd2-34c22ccb.th",
         54996327, "34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd")]),
    ("Mel-Band RoFormer: divide guitarra solo e base", "OpenRAIL++, com restrições de uso", [
        ("guitarras/config.yaml", f"{GUITARRAS}/config_mel_band_roformer_Lead_Rhythm_Guitar.yaml",
         2673, "fc47975bba58b7b4c6de363bfe158943092c77bfb0b9a41c0c741eafba330359"),
        ("guitarras/modelo.ckpt", f"{GUITARRAS}/model_mel_band_roformer_ep_72_sdr_3.2232.ckpt",
         337073664, "b3c47bca33609ca1ba0bb2d2076410bfd1eb941b051b72afc1f3e24d12b17eef")]),
    ("Basic Pitch: ouve as notas da tablatura", "Apache 2.0", [
        ("basic-pitch/nmp.onnx",
         "https://raw.githubusercontent.com/spotify/basic-pitch/dfb20ef559dff1792e11e022f3f0c7008c1dee6d"
         "/basic_pitch/saved_models/icassp_2022/nmp.onnx",
         230444, "2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec")]),
]


def falta(arquivo, tamanho):
    p = PASTA / arquivo
    return not p.is_file() or p.stat().st_size != tamanho


def baixar(arquivo, url, tamanho, sha):
    destino = PASTA / arquivo
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".tmp")
    soma, feito, marca = hashlib.sha256(), 0, -1
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as out:
            while parte := r.read(2**20):
                out.write(parte)
                soma.update(parte)
                feito += len(parte)
                if feito > tamanho:
                    break
                if (pc := feito * 100 // tamanho) != marca:
                    marca = pc
                    print(f"\r  {arquivo}: {pc}%", end="", flush=True)
        print()
        if feito != tamanho or soma.hexdigest() != sha:
            raise ValueError("o arquivo veio diferente do esperado e foi descartado")
        tmp.replace(destino)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    sys.stdout.reconfigure(errors="replace")
    faltam = [(n, l, [a for a in arqs if falta(a[0], a[2])]) for n, l, arqs in MODELOS]
    faltam = [m for m in faltam if m[2]]
    if not faltam:
        return 0
    print("\nFaltam estes modelos de IA. Cada um tem a licença do próprio autor:\n")
    for nome, licenca, arqs in faltam:
        print(f"- {nome} ({max(1, round(sum(a[2] for a in arqs) / 1e6))} MB)\n  licença: {licenca}")
    if "--sim" not in sys.argv:
        try:
            if input("\nBaixar agora? (s/n) ").strip().lower() not in ("s", "sim"):
                print("Nada foi baixado. O programa precisa dos modelos para funcionar.")
                return 1
        except EOFError:
            print("\nRode com --sim para baixar sem perguntar.")
            return 1
    for _, _, arqs in faltam:
        for a in arqs:
            for vez in range(3):  # conexão que cai no meio é comum em arquivo grande
                try:
                    baixar(*a)
                    break
                except (OSError, ValueError, http.client.HTTPException) as e:
                    erro = e
                    time.sleep(2 * vez)
            else:
                print(f"\nNão consegui baixar {a[0]}: {erro}\nTente de novo. Os arquivos que já vieram não se perdem.")
                return 1
    print("Modelos prontos.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
