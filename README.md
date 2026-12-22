# Separador de instrumentos

Jogue uma música e receba cada instrumento em um canal: voz, bateria, baixo, guitarra solo, guitarra base, piano e o resto.

**[Abra a mesa com três músicas prontas](https://okktsu.github.io/separador-de-instrumentos/)**, sem instalar nada.

![A mesa de som com uma música separada](tela.jpg)

- **Mesa:** volume, mudo e solo de cada instrumento.
- **Ajustes:** graves, médios, agudos, lado e limites de volume.
- **Tablatura:** partitura, tablatura ou cifra de cada instrumento, com PDF.
- **Estudo:** repete um trecho e toca até na metade da velocidade, sem mudar o tom.
- **Baixar:** cada faixa em FLAC, todas juntas ou o seu mix.

Tudo roda no seu computador. A música não sai dele.

## Usar no Windows

Você precisa do [Python 3.12](https://www.python.org/downloads/) e de uns 12 GB livres. Uma placa de vídeo NVIDIA deixa tudo muito mais rápido.

1. Baixe esta pasta.
2. Abra o `Iniciar.bat`.

Na primeira vez ele instala o que falta (cerca de 3 GB) e pergunta antes de baixar os modelos de IA (1,1 GB).

## Usar no Linux

Ainda não testado.

```
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python baixar_modelos.py
.venv/bin/python app.py
```

Depois abra http://localhost:8765.

## Colocar em um servidor

A pasta [publico](publico/LEIA-ME.md) tem uma versão sem contas, com uma API simples e um worker separado. Leia antes a parte sobre a licença dos modelos.

## Licenças

O código é [MIT](LICENSE). Os modelos de IA não estão aqui e **não** são cobertos por essa licença:

| Modelo | Para quê | Licença |
|---|---|---|
| [BS-RoFormer SW](https://huggingface.co/enerjazzer/BS-ROFO-SW-Fixed) | separar os instrumentos | não declarada |
| [Demucs](https://github.com/adefossez/demucs) | reforçar o baixo | código MIT, modelo treinado em dúvida |
| [Mel-Band RoFormer de listra92](https://huggingface.co/listra92/MyModels) | dividir guitarra solo e base | OpenRAIL++ |
| [Basic Pitch](https://github.com/spotify/basic-pitch) | ouvir as notas | Apache 2.0 |

As músicas de exemplo em `docs/exemplos` são "Say You Will", "Sailor Vee" e "La", de Shane Ivers ([silvermansound.com](https://www.silvermansound.com)), sob [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.pt-br). Foram modificadas: cada instrumento virou um arquivo.

As fontes Barlow Condensed (OFL) e Permanent Marker (Apache 2.0) estão em `static/fontes`, com suas licenças.

Use só músicas que você tem direito de usar.
