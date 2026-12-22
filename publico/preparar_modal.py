"""Liga este computador à sua conta do Modal e guarda lá as senhas do site.

Rode com o Python onde o programa do Modal foi instalado. As senhas vão direto para a sua conta e não ficam no computador.
uso: python publico/preparar_modal.py [endereço da página, se ela morar fora do Modal]
"""
import getpass
import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path


def modal(*args):
    return subprocess.run([sys.executable, "-m", "modal", *args]).returncode == 0


def main():
    if not (Path.home() / ".modal.toml").exists():
        print("\nVou abrir o Modal no navegador. Confira o nome da sua conta e autorize.\n")
        if not modal("setup"):
            return "Não consegui entrar na conta. Tente de novo."
    print("\nAgora invente a senha do site, com 10 caracteres ou mais. Ela não aparece enquanto você digita.")
    while True:
        senha = getpass.getpass("Senha: ")
        if len(senha) < 10:
            print("Muito curta.")
        elif senha != getpass.getpass("De novo: "):
            print("Ficaram diferentes.")
        else:
            break
    segredo = {"SENHA_ENTRADA": senha, "WORKER_SENHA": secrets.token_urlsafe(32)}
    if len(sys.argv) > 1:
        segredo["SITE"] = sys.argv[1]
    fd, nome = tempfile.mkstemp(suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(segredo, f)
        if not modal("secret", "create", "separador", "--from-json", nome, "--force"):
            return "O Modal não aceitou as senhas. Tente de novo."
    finally:
        os.unlink(nome)
    print("\nPronto. Conta ligada e senhas guardadas.")


if __name__ == "__main__":
    sys.exit(main())
