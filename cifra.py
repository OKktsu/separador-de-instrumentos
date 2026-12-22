"""Acordes de uma música (cifra), com a posição de cada um no violão ou na guitarra."""
from functools import lru_cache
from itertools import product

import numpy as np

SUST = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
BEMOL = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
CORDAS = (40, 45, 50, 55, 59, 64)
# tipo: (notas a partir da fundamental, quanto custa preferir um acorde menos comum)
TIPOS = {"": ((0, 4, 7), 0), "m": ((0, 3, 7), 0), "7": ((0, 4, 7, 10), 0.045), "m7": ((0, 3, 7, 10), 0.03),
         "7M": ((0, 4, 7, 11), 0.035), "4": ((0, 5, 7), 0.05), "9": ((0, 2, 4, 7), 0.05), "°": ((0, 3, 6), 0.05), "m7(b5)": ((0, 3, 6, 10), 0.05)}
LISTA = [(r, t) for t in TIPOS for r in range(12)]
_M = np.zeros((len(LISTA), 12))
for _i, (_r, _t) in enumerate(LISTA):
    for _n in TIPOS[_t][0]:
        _M[_i, (_r + _n) % 12] = 1
_M /= np.linalg.norm(_M, axis=1, keepdims=True)


def reconhecer(N, T, baixo, batidas, inicio) -> tuple[list[dict], int]:
    """N: notas x tempo (88 teclas) da harmonia. baixo: notas do baixo. Devolve {b: batida, r, t, x: nota do baixo}
    e a batida em que o compasso começa: acorde quase sempre troca no 1, então as trocas dizem onde ele está."""
    nb = len(batidas)
    P, B = np.zeros((nb, 12)), np.zeros((nb, 12))
    k = np.searchsorted(batidas, T, "right") - 1
    pc = (np.arange(88) + 21) % 12
    # O extremo agudo é quase só harmônico.
    peso = np.interp(np.arange(88) + 21, [21, 40, 76, 96], [0.5, 1, 1, 0.2])
    X = np.stack([(np.where(N > 0.15, N, 0) * peso)[:, pc == c].sum(1) for c in range(12)], 1)
    for b in range(nb):
        m = k == b
        if m.any():
            P[b] = X[m].mean(0)
    fim = np.append(batidas[1:], batidas[-1] + 1)
    for q in baixo:
        for b in range(max(0, int(np.searchsorted(batidas, q["ini"], "right")) - 1), nb):
            d = min(q["fim"], fim[b]) - max(q["ini"], batidas[b])
            if d <= 0:
                break
            B[b, q["midi"] % 12] += d
    B /= np.maximum(B.sum(1, keepdims=True), 1e-9)
    forca = P.sum(1)
    mudo = forca < max(0.12, 0.12 * np.percentile(forca, 80))
    Q = np.sqrt(P)
    Q /= np.linalg.norm(Q, axis=1, keepdims=True) + 1e-9
    raiz = np.array([r for r, _ in LISTA])
    quinta = (raiz + 7) % 12
    terca = np.array([(r + TIPOS[t][0][1]) % 12 for r, t in LISTA])
    custo = 1 - Q @ _M.T - 0.22 * B[:, raiz] - 0.07 * B[:, terca] - 0.05 * B[:, quinta] + np.array([TIPOS[t][1] for _, t in LISTA])
    sem = np.where(mudo, 0.0, 2.0)  # último estado: sem acorde
    custo = np.concatenate([np.where(mudo[:, None], 1.0, custo), sem[:, None]], 1)
    n = custo.shape[1]
    melhor = None
    for i in range(4):
        ac, volta = custo[0].copy(), np.zeros((nb, n), np.int16)
        for b in range(1, nb):
            j = int(ac.argmin())
            v = ac[j] + {0: 0.12, 2: 0.2}.get((b - i) % 4, 0.42)
            volta[b] = np.where(ac <= v, np.arange(n), j)
            ac = np.minimum(ac, v) + custo[b]
        total = float(ac.min()) - (0.4 if i == inicio else 0)  # na dúvida, fica com o que o baixo e o bumbo disseram
        if melhor is None or total < melhor[0]:
            melhor = (total, i, ac, volta)
    _, inicio, ac, volta = melhor
    p = np.empty(nb, int)
    p[-1] = ac.argmin()
    for b in range(nb - 1, 0, -1):
        p[b - 1] = volta[b, p[b]]
    out, b = [], 0
    while b < nb:
        c = b + 1
        while c < nb and p[c] == p[b]:
            c += 1
        if p[b] < len(LISTA):
            r, t = LISTA[p[b]]
            g = B[b:c].sum(0)
            x = int(g.argmax())
            # Baixo em outra nota do acorde durante quase todo o trecho: C/E.
            x = x if x != r and g[x] > 0.7 * g.sum() > 0 and (x - r) % 12 in TIPOS[t][0] else r
            out.append(dict(b=b, r=r, t=t, x=x))
        b = c
    return out, inicio


def nome(a, bemol) -> str:
    n = BEMOL if bemol else SUST
    return n[a["r"]] + a["t"] + ("" if a["x"] == a["r"] else "/" + n[a["x"]])


# Formas que todo mundo usa: abertas, e as pestanas com desenho de E e de A.
ABERTAS = {"C": "x32010", "G": "320003", "D": "xx0232", "Dm": "xx0231", "D4": "xx0233", "D7": "xx0212", "Dm7": "xx0211", "D7M": "xx0222",
           "G7": "320001", "G7M": "320002", "C7": "x32310", "C7M": "x32000", "C9": "x32030", "F7M": "xx3210", "B7": "x21202"}
DE_E = {"": "022100", "m": "022000", "7": "020100", "m7": "020000", "7M": "021100", "4": "022200"}
DE_A = {"": "x02220", "m": "x02210", "7": "x02020", "m7": "x02010", "7M": "x02120", "4": "x02230", "°": "x0121x", "m7(b5)": "x0101x"}


@lru_cache(None)
def posicao(r: int, t: str, x: int) -> tuple:
    """Casa de cada corda, da mais grave para a mais aguda (-1: não toca)."""
    if x != r:
        f = _procurar(r, t, x)
        return f if max(f) >= 0 else posicao(r, t, r)
    if SUST[r] + t in ABERTAS:
        return tuple(-1 if c == "x" else int(c) for c in ABERTAS[SUST[r] + t])
    ops = [((r - raiz) % 12, forma[t]) for raiz, forma in ((4, DE_E), (9, DE_A), (5, {"9": "xx3213"})) if t in forma]
    sobe, forma = min(ops)
    return tuple(-1 if c == "x" else int(c) + sobe for c in forma)


def _procurar(r: int, t: str, x: int) -> tuple:
    """Casa de cada corda, da mais grave para a mais aguda (-1: não toca)."""
    notas = {(r + n) % 12 for n in TIPOS[t][0]}
    precisa = notas - ({(r + 7) % 12} if len(notas) > 3 else set())
    melhor = (1e9, (-1,) * 6)
    for base in range(0, 10):
        ops = []
        for c in CORDAS:
            casas = [f for f in {0, *range(max(1, base), base + 4)} if (c + f) % 12 in notas]
            ops.append([-1] + casas)
        for f in product(*ops):
            toca = [i for i in range(6) if f[i] >= 0]
            if len(toca) < 4 or len(toca) != toca[-1] - toca[0] + 1 or (CORDAS[toca[0]] + f[toca[0]]) % 12 != x:
                continue
            if not precisa <= {(CORDAS[i] + f[i]) % 12 for i in toca}:
                continue
            presas = [f[i] for i in toca if f[i]]
            menor = min(presas, default=0)
            pestana = sum(v == menor for v in presas) > 1 and 0 not in [f[i] for i in toca[[f[i] == menor for i in toca].index(True):]] if presas else False
            dedos = len(presas) - (sum(v == menor for v in presas) - 1 if pestana else 0)
            if dedos > 4:
                continue
            nota = 0.9 * max(presas, default=0) + 1.1 * dedos + 2.2 * pestana + 1.6 * (6 - len(toca)) + 0.8 * (max(presas, default=0) - menor)
            if nota < melhor[0]:
                melhor = (nota, f)
    return melhor[1]


def sons(a) -> list[int]:
    return [c + f for c, f in zip(CORDAS, posicao(a["r"], a["t"], a["x"])) if f >= 0]
