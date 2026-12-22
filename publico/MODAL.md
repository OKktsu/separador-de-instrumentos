# Colocar no ar com Modal e GitHub Pages

A API e o worker moram no Modal e dormem quando ninguém usa. A página pode ficar junto deles ou no GitHub Pages.
Leia antes, no [LEIA-ME](LEIA-ME.md), a parte sobre a licença dos modelos. A senha de entrada existe para o site ser só seu até isso se resolver.

## 1. Conta

Crie a conta em https://modal.com e cadastre um cartão. Sem ele o Modal não libera placa de vídeo, e a publicação para com *Please add a payment method*.

O plano grátis inclui US$ 30 por mês. Para não pagar nada, deixe o limite de uso (*usage limit*) abaixo de US$ 30 e o de gasto (*spend limit*) em US$ 0, em https://modal.com/settings/usage. O limite de uso conta antes de descontar o crédito, então tudo para antes de virar cobrança.

## 2. Programa

Na pasta do projeto:

```
python -m venv .venv-modal
.venv-modal\Scripts\pip install modal
```

## 3. Entrar e criar a senha

```
.venv-modal\Scripts\python publico/preparar_modal.py
```

Ele abre o navegador para você autorizar, pede a senha do site e guarda tudo na sua conta.

Se aparecer *TLS certificate verification failed*, o antivírus está conferindo as conexões com um certificado próprio. Exporte esse certificado do Windows em formato PEM e aponte para ele antes de rodar: `$env:MODAL_EXTRA_CA_CERT_FILE = "caminho\do\certificado.pem"`.

## 4. API e worker

```
.venv-modal\Scripts\modal deploy publico/modal_app.py
```

A primeira vez demora, porque ele monta tudo e baixa os modelos. No fim aparece o endereço da API, terminado em `.modal.run`.

Abra esse endereço: o site já funciona nele, com a senha. Em *Minhas músicas > Convites* você cria links para outras pessoas usarem.

## 5. Página no GitHub Pages (opcional)

O endereço da API tem o nome da sua conta do Modal e fica visível para todo mundo na página. Rode antes o passo 3 de novo com o endereço da página no fim, por exemplo `https://SEU-USUARIO.github.io/separador-de-instrumentos`, e repita o passo 4.

```
python publico/montar_site.py https://ENDERECO-DA-API.modal.run
```

Isso cria a pasta `docs`. Envie para o GitHub e, em *Settings > Pages*, escolha o branch `main` e a pasta `/docs`.

## Depois

- **Gasto:** acompanhe em https://modal.com/settings/usage.
- **Erros:** `modal app logs separador`
- **Desligar tudo:** `modal app stop separador`
- **Teste aberto:** `TESTE_DIA`, em `modal_app.py`, libera algumas músicas por dia para quem não tem senha nem convite.
- **Placa e limites:** ficam no começo e nas imagens de `modal_app.py`.
- **Envio lento:** o Modal corta pedidos de mais de 150 segundos. Por isso o limite aqui é de 60 MB.
