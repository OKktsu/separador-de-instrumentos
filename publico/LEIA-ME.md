# Versão pública

A pessoa joga uma música, o worker separa, ela escuta e baixa as faixas. Sem conta: o dono tem uma senha, os convidados têm convites. Tudo é apagado depois de 24 horas.

- `api.py`: site, fila e entrega dos arquivos. Leve, roda em qualquer servidor.
- `worker.py`: faz a separação. Precisa de placa de vídeo NVIDIA. Ele é que procura a API, então não precisa abrir porta.

## Antes de publicar: licença dos modelos

O código deste projeto não inclui os modelos de IA, e a licença deles **não está resolvida** para um site aberto:

| Modelo | Situação em 22/12/2026 |
|---|---|
| Demucs (`htdemucs_6s`) | Código MIT. O autor já escreveu que os pesos são "para pesquisa"; a página atual diz MIT e a [pergunta sobre isso](https://huggingface.co/adefossez/HTDemucs/discussions/1) segue sem resposta. |
| BS-RoFormer SW | Licença marcada como desconhecida. |
| Guitarra solo/base | [OpenRAIL++](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/blob/main/LICENSE.md): permite oferecer como serviço, desde que as restrições de uso dela sejam repassadas a quem usa o site. |

## Hospedar de graça

O [passo a passo com Modal e GitHub Pages](MODAL.md) usa o crédito mensal grátis do Modal.

## Rodar em servidor próprio

Baixe os modelos com `python baixar_modelos.py`, na pasta principal.

Crie uma senha longa e use a mesma nos dois lados (`WORKER_SENHA`, 24 caracteres ou mais).

```
docker build -f publico/Dockerfile.api -t separador-api .
docker run -p 8000:8000 -v dados:/dados -e WORKER_SENHA=... -e HOSTS=seusite.com separador-api

docker build -f publico/Dockerfile.worker -t separador-worker .
docker run --gpus all -v ./modelos:/app/modelos -e WORKER_SENHA=... -e API=https://seusite.com separador-worker
```

Os arquivos do Docker ainda não foram testados. Sem Docker, que foi o jeito testado: `python publico/api.py` e `python publico/worker.py`, com as mesmas variáveis.

Ponha a API atrás de um proxy com HTTPS e informe o endereço dele em `PROXY`, para o limite por visitante enxergar o IP certo.

## Ajustes da API

| Variável | Padrão | O que faz |
|---|---|---|
| `HORAS` | 24 | prazo até apagar tudo |
| `MAX_MB` / `MAX_MINUTOS` | 100 / 10 | tamanho e duração da música |
| `POR_VISITANTE` / `POR_DIA` | 2 / 10 | músicas ao mesmo tempo e por dia |
| `MAX_FILA` / `MAX_DISCO_GB` | 30 / 20 | tamanho da fila e espaço em disco |
| `SENHA_ENTRADA` | vazio | senha do dono, com 10 caracteres ou mais; sem ela, qualquer um envia |
| `TESTE_DIA` / `TESTE_CADA` | 0 / 1 | com senha definida, músicas por dia para quem não tem senha nem convite: no total e por visitante. 0 deixa fechado |
| `SITE` | vazio | endereço da página, se ela mora em outro lugar ([montar_site.py](montar_site.py)) |
| `GALERIA` | vazio | endereço da pasta com as músicas de exemplo ([montar_exemplos.py](montar_exemplos.py)), que aparecem para todo mundo sem gastar envios |
| `HOSTS` | localhost | endereços aceitos, separados por vírgula |

## Convites

Quem entra com a senha do dono vê o botão **Convites** em *Músicas*. Cada convite é um link que vale um número de músicas e pode ser excluído quando quiser. O botão **Copiar link** mostra o link de novo quando alguém perde. O servidor guarda o código embaralhado com a `WORKER_SENHA`: se ela mudar, os links antigos continuam valendo, mas só voltam a poder ser copiados depois que a pessoa usar.

Nenhuma senha fica no código nem no Git: elas são variáveis do servidor.

Rode só uma cópia da API. Workers podem ser vários.
