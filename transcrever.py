"""Transcrição de cada instrumento: notas, compasso, tablatura, MIDI e MusicXML (partitura)."""
import struct
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import soundfile as sf
import torch

import cifra

SR, HOP = 11025, 128
FPS = SR / HOP
GRAVE, AGUDO = 23, 67  # B0 a G4
SUST = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
BEMOL = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]


MODELO = Path(__file__).parent / "modelos" / "basic-pitch" / "nmp.onnx"  # Basic Pitch, do Spotify (Apache 2.0)
_sessao = None


def _ler(caminho: Path, fator: int = 4) -> np.ndarray:
    x, sr = sf.read(caminho, dtype="float32")
    x = x.mean(1)
    n = len(x) // 8 * 8
    X = np.fft.rfft(x[:n])  # fator 4: 44,1 kHz -> 11 kHz
    return (np.fft.irfft(X[: n // fator // 2 + 1], n // fator) / fator).astype(np.float32)


def _quadros(x, tam):
    n = len(x) // HOP
    y = torch.from_numpy(np.pad(x, (tam // 2, tam)))
    return y.unfold(0, tam, HOP)[:n]


def _periodicidade(x):
    """CMNDF do YIN: perto de 0 onde o som se repete naquele período."""
    W, L = 640, 400
    out = []
    for q in _quadros(x, W + L).split(4096):
        q = q.double()
        N = 2048
        r = torch.fft.irfft(torch.fft.rfft(q[:, :W], N).conj() * torch.fft.rfft(q, N), N)[:, :L]
        e = torch.cumsum(torch.nn.functional.pad(q ** 2, (1, 0)), 1)
        d = (e[:, W:W + 1] + e[:, W:W + L] - e[:, :L] - 2 * r).clamp_min(0)
        c = torch.cumsum(d, 1)
        k = torch.arange(L)
        m = d * k / c.clamp_min(1e-9)
        m[:, 0] = 1
        out.append(m.float())
    return torch.cat(out).numpy()


def _ataque(x, lo, hi):
    """Quanto o som cresce de um quadro para o outro, entre lo e hi Hz."""
    out = [torch.fft.rfft(q * torch.hann_window(512), 512).abs() for q in _quadros(x, 512).split(8192)]
    S = torch.cat(out)
    f = torch.fft.rfftfreq(512, 1 / SR)
    S = torch.log1p(S[:, (f >= lo) & (f < hi)] * 20)
    d = torch.zeros(len(S))
    d[2:] = (S[2:] - S[:-2]).clamp_min(0).mean(1)
    return d.numpy()


def _caminho(custo, troca):
    """Sequência mais barata: trocar de nota custa, então falhas curtas não viram nota."""
    n, k_ = custo.shape
    ac, volta, fica = custo[0].copy(), np.zeros((n, k_), np.int16), np.arange(k_)
    for t in range(1, n):
        k = int(ac.argmin())
        v = ac[k] + troca
        volta[t] = np.where(ac <= v, fica, k)
        ac = np.minimum(ac, v) + custo[t]
    p = np.empty(n, int)
    p[-1] = ac.argmin()
    for t in range(n - 1, 0, -1):
        p[t - 1] = volta[t, p[t]]
    return p


def notas(x: np.ndarray) -> list[dict]:
    rms = (_quadros(x, 512) ** 2).mean(1).sqrt().numpy()
    ref = np.percentile(rms, 95)
    if ref < 1e-4:
        return []
    c = _periodicidade(x)
    n = min(len(c), len(rms))
    c, rms = c[:n], rms[:n]
    alto = rms > ref * 10 ** (-32 / 20)
    # Afinação da gravação: desvio típico em relação ao lá 440.
    tau = c[:, 28:].argmin(1) + 28
    bom = alto & (c[np.arange(n), tau] < 0.1) & (tau < 398)
    desvio = 0.0
    if bom.sum() > 50:
        t = tau[bom]
        a, b, d = c[bom, t - 1], c[bom, t], c[bom, t + 1]
        t = t + (a - d) / (2 * (a - 2 * b + d) + 1e-9)
        m = 69 + 12 * np.log2(SR / np.clip(t, 20, 400) / 440)
        desvio = float(np.angle(np.exp(2j * np.pi * m).mean()) / (2 * np.pi))
    M = np.arange(GRAVE, AGUDO + 1)
    custo = np.empty((n, len(M) + 1), np.float32)
    for i, m in enumerate(M):
        lag = lambda k: SR / (440 * 2 ** ((k + desvio - 69) / 12))
        a, b = int(np.ceil(lag(m + 0.5))), int(np.floor(lag(m - 0.5)))
        custo[:, i] = c[:, max(1, a): min(399, max(a, b)) + 1].min(1) + 0.1 * (AGUDO - m) / 12
    custo[~alto, :-1] += 1
    custo[:, -1] = 0.62  # silêncio ou som sem altura
    p = _caminho(custo, 0.7)
    # Mesma nota tocada de novo: corta no ataque.
    at = _ataque(x, 60, 3000)[:n]
    lim = np.percentile(at[alto], 60) + 0.35 * (np.percentile(at[alto], 98) - np.percentile(at[alto], 60))
    pico = np.zeros(n, bool)
    for t in np.flatnonzero(at > lim):
        pico[t] = at[t] == at[max(0, t - 5):t + 6].max()
    lista, i = [], 0
    while i < n:
        j = i + 1
        while j < n and p[j] == p[i]:
            if pico[j] and j - i >= 7 and p[i] < len(M):
                antes, depois = rms[max(i, j - 6):j].min(), rms[j:j + 7].max()
                if depois > antes * 1.12:
                    break
            j += 1
        if p[i] < len(M) and j - i >= 5:
            lista.append(dict(ini=i / FPS, fim=j / FPS, midi=int(M[p[i]]),
                              forca=float(min(1, rms[i:j].max() / ref))))
        i = j
    return lista


def batidas(x: np.ndarray) -> np.ndarray:
    """Tempo de cada batida, seguindo pequenas mudanças de andamento."""
    def pulso(lo, hi):
        a = _ataque(x, lo, hi)
        a = np.maximum(a - np.convolve(a, np.ones(87) / 87, "same"), 0)
        a = np.convolve(a, np.hanning(7) / np.hanning(7).sum(), "same")
        return a / (a.std() + 1e-9)

    a, bumbo, caixa = pulso(30, 5000), pulso(30, 120), pulso(150, 1500)
    n = len(a)
    # Bumbo e caixa separados desempatam andamentos parecidos (como 115 e 174).
    ac = 0
    for q in (a, bumbo, caixa):
        r = np.fft.irfft(np.abs(np.fft.rfft(q - q.mean(), 2 * n)) ** 2)[: int(FPS * 8)]
        ac = ac + r / (r[0] + 1e-9)
    bpm = np.arange(60, 200, 0.25)
    lag = 60 * FPS / bpm
    val = sum(np.interp(lag * k, np.arange(len(ac)), ac) for k in (1, 2, 3, 4)) * np.exp(-0.5 * (np.log2(bpm / 120) / 1.1) ** 2)
    per = lag[int(val.argmax())]
    soma, de = a.copy(), np.full(n, -1)
    d = np.arange(int(per * 0.6), int(per * 1.6) + 1)
    pena = -1500 * np.log(d / per) ** 2
    for t in range(d[0], n):
        k = t - d
        ok = k >= 0
        v = soma[k[ok]] + pena[ok]
        b = int(v.argmax())
        if v[b] > 0:
            soma[t] += v[b]
            de[t] = k[ok][b]
    t = int(max(0, n - int(per * 1.5)) + soma[-int(per * 1.5):].argmax())
    b = []
    while t >= 0:
        b.append(t)
        t = de[t]
    b = np.array(b[::-1]) / FPS
    if len(b) < 4:
        b = np.arange(4) * per / FPS
    p = float(np.median(np.diff(b)))
    antes = b[0] - p * np.arange(int(b[0] / p) + 1, 0, -1)
    fim = n / FPS
    depois = b[-1] + p * np.arange(1, max(0, int((fim - b[-1]) / p)) + 2)
    return np.concatenate([antes, b, depois])


def _ouvir(x):
    """Basic Pitch em janelas de 2 s. Devolve notas e ataques (quadros x 88 teclas) e o tempo de cada quadro."""
    global _sessao
    if _sessao is None:
        import onnxruntime
        _sessao = onnxruntime.InferenceSession(str(MODELO), providers=["CPUExecutionProvider"])
    N, sobra = 43844, 15
    passo = N - 2 * sobra * 256
    y = np.pad(x, (sobra * 256, N))
    ini = np.arange(0, len(x), passo)
    N_, A_, T_ = [], [], []
    for k in range(0, len(ini), 8):
        w = np.stack([y[i:i + N] for i in ini[k:k + 8]])[..., None].astype(np.float32)
        nota, ataque = _sessao.run(["StatefulPartitionedCall:1", "StatefulPartitionedCall:2"], {"serving_default_input_2:0": w})
        for i, a, b in zip(ini[k:k + 8], nota, ataque):
            t = (i + (np.arange(172) - sobra) * 256) / 22050
            ok = (t >= i / 22050) & (t < (i + passo) / 22050)
            N_.append(a[ok]), A_.append(b[ok]), T_.append(t[ok])
    n, a, t = map(np.concatenate, (N_, A_, T_))
    # Trecho sem som não tem nota: evita transcrever vazamento bem baixinho.
    q = np.sqrt(np.convolve(x ** 2, np.ones(1024) / 1024, "same"))
    q = q[np.minimum((t * 22050).astype(int), len(q) - 1)]
    n = n * (q > max(1e-4, np.percentile(q, 95) * 10 ** (-32 / 20)))[:, None]
    return n, a, t


def _ataques(x):
    """Momentos em que o instrumento é tocado, pelo som (sem olhar as notas). x a 22 kHz."""
    q = torch.from_numpy(np.pad(x, (512, 1024))).unfold(0, 1024, 256)
    S = torch.log1p(torch.cat([torch.fft.rfft(k * torch.hann_window(1024)).abs() for k in q.split(8192)]) * 20).numpy()
    d = np.zeros(len(S))
    d[2:] = np.maximum(S[2:] - S[:-2], 0).mean(1)
    lim = np.convolve(d, np.ones(87) / 87, "same") + 0.6 * d.std()
    forte = S.mean(1) > np.percentile(S.mean(1), 95) * 0.3
    return np.array([i * 256 / 22050 for i in range(4, len(d) - 5) if d[i] > lim[i] and forte[min(i + 3, len(d) - 1)] and d[i] == d[i - 4:i + 5].max()])


def acordes(x, grave, agudo, lim_ataque=0.6, lim_nota=0.3, minimo=5, ouvido=None) -> list[dict]:
    """Várias notas ao mesmo tempo (guitarra e piano)."""
    N, A, T = ouvido or _ouvir(x)
    N, A = N.copy(), A.copy()
    fora = np.ones(88, bool)
    fora[grave - 21:agudo - 20] = False
    N[:, fora] = A[:, fora] = 0
    d = np.minimum(np.diff(N, axis=0, prepend=0), N - np.pad(N, ((2, 0), (0, 0)))[:-2]).clip(0)
    A = np.maximum(A, d * A.max() / (d.max() + 1e-9))
    topo = (A > np.pad(A, ((1, 0), (0, 0)))[:-1]) & (A >= np.pad(A, ((0, 1), (0, 0)))[1:])
    pico = topo & (A >= lim_ataque)

    def montar(pico):
        resto, out = N.copy(), []
        for i, f in np.argwhere(pico)[::-1]:
            abaixo = resto[i + 1:, f] < lim_nota
            j, k = i + 1, 0
            while j < len(N) and k < 11:
                k = k + 1 if abaixo[j - i - 1] else 0
                j += 1
            j -= k
            if j - i <= minimo:
                continue
            forca = float(N[i:j, f].mean())
            resto[i:j, max(0, f - 1):f + 2] = 0
            out.append(dict(ini=float(T[i]), fim=float(T[j - 1]), midi=int(f + 21), forca=forca))
        return sorted(out, key=lambda q: (q["ini"], q["midi"]))

    out = montar(pico)
    # O som mostra um ataque e nenhuma nota apareceu ali: aceita as mais prováveis, mesmo fracas.
    if x is not None and len(T):
        tem = np.array([q["ini"] for q in out] or [-9.0])
        falta = [t for t in _ataques(x) if np.abs(tem - t).min() > 0.07]
        for t in falta:
            i = int(np.searchsorted(T, t))
            a, b = max(0, i - 4), i + 5
            Z = np.where(topo[a:b], A[a:b], 0)
            if Z.size and Z.max() >= 0.3:
                pico[a:b] |= Z >= max(0.3, 0.75 * Z.max())
        if falta:
            out = montar(pico)
    # Harmônicos: uma oitava (ou mais) acima, junto e bem mais fraca, quase sempre é eco da nota grave.
    ini = np.array([q["ini"] for q in out])
    fica = []
    for q in out:
        a, b = np.searchsorted(ini, [q["ini"] - 0.05, q["ini"] + 0.05])
        if not any(q["midi"] - g["midi"] in (12, 19, 24, 28, 31) and q["forca"] < 0.62 * g["forca"] for g in out[a:b]):
            fica.append(q)
    return fica


BUMBO, CAIXA, PRATO = 36, 38, 42


def bateria(caminho: Path) -> list[dict]:
    """Bumbo, caixa e chimbal/pratos, pelo que cresce em cada faixa de frequência a cada batida."""
    x, sr = sf.read(caminho, dtype="float32")
    x = torch.from_numpy(x.mean(1))
    H = 441
    S = torch.cat([torch.fft.rfft(q * torch.hann_window(1024), 1024).abs() for q in
                   torch.nn.functional.pad(x, (512, 1024)).unfold(0, 1024, H).split(8192)])
    f = torch.fft.rfftfreq(1024, 1 / sr)

    def faixa(lo, hi):
        return (S[:, (f >= lo) & (f < hi)] ** 2).mean(1).sqrt().numpy()

    def sobe(e):
        d = e.copy()
        d[3:] = e[3:] - np.minimum(np.minimum(e[2:-1], e[1:-2]), e[:-3])
        return d.clip(0)

    est = faixa(1500, 6000)
    faixas = {BUMBO: sobe(faixa(30, 110)), CAIXA: np.sqrt(sobe(faixa(170, 420)) * sobe(est)), PRATO: sobe(faixa(7500, 16000))}
    golpes, forca = {}, {}
    for nota, d in faixas.items():
        ref = np.percentile(d[d > 0], 99.3) if (d > 0).any() else 0
        forca[nota] = d / ref if ref >= 1e-3 else d * 0
        d = forca[nota]
        golpes[nota] = [i for i in np.flatnonzero(d > {BUMBO: 0.3, CAIXA: 0.33, PRATO: 0.12}[nota]) if d[i] == d[max(0, i - 5):i + 6].max()]
    junto = lambda i, nota: any(abs(i - j) <= 4 for j in golpes[nota])
    # O clique do bumbo parece caixa no ataque, mas some logo; a esteira da caixa continua soando.
    cauda = lambda i: float(est[i + 6:i + 11].mean()) if i + 6 < len(est) else 0.0
    sozinha = [cauda(i) for i in golpes[CAIXA] if not junto(i, BUMBO)]
    if len(sozinha) >= 8:
        ref = float(np.median(sozinha))
        golpes[CAIXA] = [i for i in golpes[CAIXA] if cauda(i) > ref * (0.6 if junto(i, BUMBO) else 0.3)]
    # Prato junto do bumbo só vale quando o agudo sobe mais que o resto do clique.
    d = sobe(est)
    d = d / (np.percentile(d[d > 0], 99.3) + 1e-9) if (d > 0).any() else d
    pico = lambda e, i: e[max(0, i - 4):i + 5].max()
    golpes[PRATO] = [i for i in golpes[PRATO] if junto(i, CAIXA) or not junto(i, BUMBO) or pico(forca[PRATO], i) > pico(d, i)]
    out = [dict(ini=i * H / sr, fim=i * H / sr + 0.05, midi=nota, forca=float(min(1, forca[nota][i]))) for nota, g in golpes.items() for i in g]
    return sorted(out, key=lambda q: (q["ini"], q["midi"]))


def ritmo(pasta: Path) -> dict:
    """Batidas e primeiro tempo do compasso, iguais para todos os instrumentos da música."""
    baixo, bat = _ler(pasta / "bass.flac"), _ler(pasta / "drums.flac")
    som = bat if np.sqrt((bat ** 2).mean()) > 0.003 else baixo + _ler(pasta / "other.flac")
    ns, bt = notas(baixo), batidas(som)
    # Primeiro tempo: onde o baixo troca de nota e o bumbo bate mais.
    bumbo = _ataque(som, 30, 120)
    peso = np.zeros(4)
    for i, t in enumerate(bt):
        k = int(t * FPS)
        peso[i % 4] += bumbo[max(0, k - 3):k + 4].max(initial=0) / (bumbo.max() + 1e-9)
    ant = None
    for x in ns:
        k = int(np.abs(bt - x["ini"]).argmin())
        if x["midi"] != ant and abs(bt[k] - x["ini"]) < 0.07:
            peso[k % 4] += x["forca"] * min(1, x["fim"] - x["ini"])
        ant = x["midi"]
    return dict(batidas=[round(float(t), 4) for t in bt], inicio=int(peso.argmax()))


# cordas: afinações possíveis, da mais comum para a mais grave. pautas: (tipo, voz)
_BAT = dict(som=0, pautas=[("bat", 0)])
_BAIXO = dict(som=33, cordas=[[28, 33, 38, 43], [23, 28, 33, 38, 43]], pautas=[("fa8", 0), ("tab", 0)])
INST = {
    "drums": dict(nome="Bateria", **_BAT), "drums-1": dict(nome="Bateria da esquerda", **_BAT), "drums-2": dict(nome="Bateria da direita", **_BAT),
    "bass": dict(nome="Baixo", **_BAIXO), "bass-1": dict(nome="Baixo da esquerda", **_BAIXO), "bass-2": dict(nome="Baixo da direita", **_BAIXO),
    "guitar-1": dict(nome="Guitarra solo", som=27, cordas=[[40, 45, 50, 55, 59, 64], [35, 40, 45, 50, 55, 59, 64]], pautas=[("sol8", 0), ("tab", 0)]),
    "guitar-2": dict(nome="Guitarra base", som=25, pautas=[("ritmo", 0)]),
    "piano": dict(nome="Piano", som=0, pautas=[("sol", 0), ("fa", 1)]),
}
familia = lambda inst: inst.split("-")[0]


def transcrever(arq: Path, inst: str) -> list[dict]:
    """arq: o som só daquele instrumento (ou da parte dele)."""
    qual = familia(inst)
    if qual == "bass":
        return notas(_ler(arq))
    if qual == "drums":
        return bateria(arq)
    x = _ler(arq, 2)
    return acordes(x, 35, 88) if qual == "guitar" else acordes(x, 24, 103)


def harmonia(pasta: Path, r: dict, baixo: list[dict]) -> list[dict]:
    """Acordes da música, ouvindo guitarra, piano e o resto juntos, com o baixo dizendo a fundamental.
    Acerta também em r onde o compasso começa."""
    x = sum(_ler(pasta / f"{k}.flac", 2) for k in ("guitar", "piano", "other"))
    N, _, T = _ouvir(x)
    ac, r["inicio"] = cifra.reconhecer(N, T, baixo, np.array(r["batidas"]), r["inicio"])
    return ac


B = 24  # partes em que cada batida é dividida: dá pra escrever semicolcheia, fusa e tercina
BAR = 4 * B
# Divisões possíveis da batida e o quanto cada uma precisa se provar. A bateria é exata; os outros respiram,
# e escrever cada respiro como fusa deixaria a leitura impossível (o cursor segue o tempo real de qualquer jeito).
MODOS = {4: 0.0, 3: 3.0, 6: 6.0, 8: 6.0}
MODOS_BAT = {4: 0.0, 3: 2.0, 6: 4.5, 8: 3.0}
MODOS_CIFRA = {4: 0.0, 3: 3.0}  # na cifra o ritmo é um guia de batida, então fica no simples


def _pedacos(k, d, div):
    """Quebra uma duração em figuras que existem no papel."""
    while d:
        b, r = divmod(k, B)
        reto = lambda i: i < 4 and div[i] in (4, 8)
        if r == 0 and d >= B:
            e = next(e for e, onde in ((96, (0,)), (72, (0, 24)), (48, (0, 24, 48)), (36, (0, 24, 48)), (24, (0, 24, 48, 72))) if e <= d and k in onde and (e != 36 or d < 48 and reto(b + 1)))
        elif r == 12 and d >= 24 and reto(b) and reto(b + 1):
            e = 24
        else:
            f = min(d, B - r)
            e = next(e for e in ((18, 12, 9, 6, 3) if div[b] in (4, 8) else (16, 8, 4)) if e <= f)
        yield k, e
        k, d = k + e, d - e


def _formas(ms, cordas):
    """Jeitos de tocar as notas juntas: uma por corda, sem abrir a mão mais que 4 casas."""
    out = []

    def tentar(i, c0, forma):
        if i == len(ms):
            out.append(tuple(forma))
            return
        for c in range(c0, len(cordas)):
            f = ms[i] - cordas[c]
            if 0 <= f <= 20:
                p = [q for _, q in forma if q] + ([f] if f else [])
                if not p or max(p) - min(p) <= 4:
                    tentar(i + 1, c + 1, forma + [(c, f)])

    tentar(0, 0, [])
    peso = lambda fo: sum(0.12 * f + (1.5 if f > 12 else 0) for _, f in fo) / len(fo)
    return sorted(((peso(fo), fo) for fo in out), key=lambda q: q[0])[:14]


def _digitar(grupos, cordas):
    """Escolhe corda e casa de cada nota mexendo a mão o mínimo possível."""
    estados, cache = [], {}
    for g in grupos:
        while True:
            ms = tuple(q["m"] for q in g)
            if ms not in cache:
                cache[ms] = _formas(ms, cordas)
            if cache[ms] or len(g) == 1:
                break
            g.remove(min(g, key=lambda q: q["v"]))  # não cabe na mão: tira a mais fraca
        novo, ant = {}, estados[-1] if estados else None
        for base, fo in cache[ms]:
            preso = [f for _, f in fo if f]
            corda = sum(c for c, _ in fo) / len(fo)
            for k, (v, _) in (ant.items() if ant else [((None, 3, corda), (0, None))]):
                mao = min(preso) if preso else k[1]  # corda solta não tira a mão do lugar
                x = v + base + (max(0, abs(mao - k[1]) - 2) if ant else 0) + 0.3 * abs(corda - k[2])
                e = (fo, mao, corda)
                if e not in novo or x < novo[e][0]:
                    novo[e] = (x, k)
        estados.append(dict(sorted(novo.items(), key=lambda q: q[1][0])[:24]))
    if not estados:
        return
    k = min(estados[-1], key=lambda s: estados[-1][s][0])
    for g, e in zip(grupos[::-1], estados[::-1]):
        for q, (c, f) in zip(g, k[0]):
            q["c"], q["f"] = c, f
        k = e[k][1]


def _grade(pos, modos):
    """Escolhe, batida por batida, a divisão que melhor explica os ataques. Devolve {batida: divisão} e a posição de cada um."""
    div, casa = {}, np.zeros(len(pos), int)
    b0 = np.floor(pos + 0.06).astype(int)
    for b in np.unique(b0):
        m = np.flatnonzero(b0 == b)
        x = pos[m] - b
        dif = np.sort(x)
        juntas = int((np.diff(dif) > 0.09).sum()) + 1  # ataques realmente separados
        melhor = None
        for s, pena in modos.items():
            k = np.round(x * s)
            c = 0.5 * float((np.minimum(np.abs(x - k / s) / 0.032, 3) ** 2).sum()) / max(1, len(m) / juntas) + pena + 3.0 * max(0, juntas - len(np.unique(k)))
            if melhor is None or c < melhor[0]:
                melhor = (c, s, k)
        div[int(b)] = melhor[1]
        casa[m] = b * B + (melhor[2] * (B // melhor[1])).astype(int)
    return div, casa


def _batida(toques, total):
    """A batida da mão direita em 16 casas, com 1 onde há toque. Só sai quando se repete mesmo ao longo da música."""
    M = np.zeros((total, 16), bool)
    for a in toques:
        M[a // BAR, min(15, round(a % BAR / 6))] = True
    M = M[M.sum(1) >= 3]
    if len(M) < 4:
        return None
    f = M.mean(0)
    return (f > 0.5).astype(int).tolist() if np.maximum(f, 1 - f).mean() >= 0.8 else None


def partitura(dados: dict, inst: str, inicio: int | None = None, cordas: int | None = None) -> dict:
    """Encaixa as notas no compasso (4/4) sem perder o tempo real de cada uma."""
    info, bt = INST[inst], np.array(dados["batidas"])
    ini = dados["inicio"] if inicio is None else inicio % 4
    desl = (4 - ini) % 4  # batidas vazias antes da primeira
    ns, nb = sorted(dados["notas"], key=lambda q: q["ini"]), len(bt)
    ext = np.concatenate([bt[0] - (bt[1] - bt[0]) * np.arange(4, 0, -1), bt, bt[-1] + (bt[-1] - bt[-2]) * np.arange(1, 9)])
    hora = lambda b: float(np.interp(b, np.arange(-4, nb + 8), ext))
    emb = lambda t: np.interp(t, ext, np.arange(-4, nb + 8))
    pos = emb([x["ini"] for x in ns])
    # O instrumento pode soar um pouco depois da bateria: acha esse atraso e desconta.
    opcoes = np.arange(-0.1, 0.151, 0.0125)
    perto = [np.exp(-(((pos - o + 0.25) % 0.5 - 0.25) / 0.05) ** 2).sum() - abs(o) * 4 for o in opcoes]
    atraso = float(opcoes[int(np.argmax(perto))]) if len(ns) else 0.0
    pos = pos - atraso
    # Com swing, a segunda semicolcheia de cada par vem atrasada; no papel ela fica no lugar normal.
    par = (pos * 4) % 2
    fora = par[(par > 0.6) & (par < 1.7)]
    swing = len(fora) > 0.1 * len(ns) and float(np.median(fora)) > 1.17
    if swing:
        q = float(np.median(fora))
        par = np.where(par > 1.85, par, np.where(par < q, par / q, 1 + (par - q) / (2 - q)))
        pos = (np.floor(pos * 2) * 2 + par) / 4
    afin = info.get("cordas")
    if afin:
        baixas = sum(x["midi"] < afin[0][0] for x in ns)
        afin = next((a for a in afin if len(a) == cordas), None) or (afin[-1] if baixas > 0.03 * len(ns) else afin[0])
    div, casas = _grade(pos, {"drums": MODOS_BAT, "guitar-2": MODOS_CIFRA}.get(inst.replace("drums-1", "drums").replace("drums-2", "drums"), MODOS)) if len(ns) else ({}, [])
    fim_ = emb([x["fim"] for x in ns]) - atraso
    total = -(-(nb - 1 + desl) // 4)
    D = [div.get(b - desl, 4) for b in range(total * 4)]
    fam = familia(inst)
    grade: dict[int, dict] = {}
    for x, a, f in zip(ns, casas, fim_):
        a, m = int(a) + desl * B, x["midi"]
        if a < 0 or a >= total * BAR:
            continue
        while afin and m < afin[0]:
            m += 12
        while afin and m > afin[-1] + 20:
            m -= 12
        f = min(max(float(f) + desl, 0), total * 4 - 1e-6)
        b = int(f)
        e = b * B + round((f - b) * D[b]) * (B // D[b])
        g = grade.setdefault(a, {})
        q = dict(m=m, v=x["forca"], b=max(a + B // D[a // B], e), t=x["ini"], fim=x["fim"])
        if m not in g or q["b"] > g[m]["b"]:
            g[m] = q
    grade = {a: sorted(g.values(), key=lambda q: q["m"]) for a, g in sorted(grade.items())}
    if fam == "bass":  # uma nota por vez
        grade = {a: [max(g, key=lambda q: q["fim"] - q["t"])] for a, g in grade.items()}
    if fam == "drums":
        for g in grade.values():
            for q in g:
                q["c"] = {BUMBO: 0, CAIXA: 1, PRATO: 2}[q["m"]]
    if afin:
        _digitar(list(grade.values()), afin)
    vozes = 1 + max(v for _, v in info["pautas"])
    comp = [dict(t=[round(hora(i * 4 + k - desl + atraso), 3) for k in range(5)], div=D[i * 4:i * 4 + 4], v=[[] for _ in range(vozes)]) for i in range(total)]
    # Hora em que cada nota soa de verdade: o cursor passa por elas exatamente nesse momento.
    ant = -1.0
    for a, g in grade.items():
        i, k = divmod(a, BAR)
        t = min(q["t"] for q in g)
        if t > ant + 0.01 and comp[i]["t"][0] - 0.12 < t < comp[i]["t"][4] + 0.12:
            comp[i].setdefault("h", []).append([k, round(t, 3)])
            ant = t

    # Sustenidos ou bemóis: o tom maior que mais combina com as notas.
    todas = [q for g in grade.values() for q in g]
    h = np.zeros(12)
    for q in todas:
        h[q["m"] % 12] += q["fim"] - q["t"]
    tom = max(range(12), key=lambda k: sum(h[(k + i) % 12] for i in (0, 2, 4, 5, 7, 9, 11)) + 0.2 * h[k])
    bemol = tom in (1, 3, 5, 8, 10)
    out = dict(inst=inst, nome=info["nome"], pautas=[dict(tipo=a, voz=b) for a, b in info["pautas"]], compassos=comp, cordas=afin or [],
               opcoes=[len(a) for a in info.get("cordas", [])], bemol=bemol, inicio=ini, swing=bool(swing), bpm=round(60 / float(np.median(np.diff(bt)))))

    if info["pautas"][0][0] == "ritmo":  # cifra: o acorde e o ritmo da mão direita
        ac, usados, n = dados["acordes"], {}, 0
        lugar = [(q["b"] + desl) * B for q in ac]
        for a, q in zip(lugar, ac):
            if 0 <= a < total * BAR:
                nome = cifra.nome(q, bemol)
                comp[a // BAR].setdefault("a", []).append(dict(s=a % BAR, n=nome))
                usados.setdefault(nome, [0, list(cifra.posicao(q["r"], q["t"], q["x"]))])[0] += 1
        novo = {}
        for a, g in grade.items():
            k = int(np.searchsorted(lugar, a + B // 4, "right")) - 1
            if k >= 0:
                t, f = min(q["t"] for q in g), max(q["fim"] for q in g)
                novo[a] = [dict(m=m, v=0.7, b=max(q["b"] for q in g), t=t, fim=f) for m in cifra.sons(ac[k])]
        todas = [q for g in novo.values() for q in g]
        out["batida"] = _batida(novo, total)
        # No papel vai uma barra por batida, como numa cifra; "Ouvir" usa os toques de verdade.
        grade = {}
        for c in comp:
            c.pop("h", None)
            c["div"] = [4] * 4
        for a in sorted({a // B * B for a in novo}):
            k = int(np.searchsorted(lugar, a, "right")) - 1
            if k >= 0:
                grade[a] = [dict(m=m, b=a + B, fim=0, t=0) for m in cifra.sons(ac[k])]
        D = [4] * (total * 4)
        out["diagramas"] = [dict(n=k, f=v[1]) for k, v in sorted(usados.items(), key=lambda q: -q[1][0])]

    if fam == "piano" and dados.get("acordes"):  # os acordes em cima da pauta, como nas partituras de música popular
        for q in dados["acordes"]:
            i, s = divmod((q["b"] + desl) * B, BAR)
            if 0 <= i < total:
                comp[i].setdefault("a", []).append(dict(s=s, n=cifra.nome(q, bemol)))

    def por(voz, a, b, ns):
        primeiro = True
        while a < b:
            i, k = divmod(a, BAR)
            if i >= total:
                return
            d = min(BAR - k, b - a)
            for q, e in _pedacos(k, d, D[i * 4:i * 4 + 4]):
                p = dict(s=q, d=e)
                if ns and (primeiro or fam != "drums"):  # toque de bateria não se prolonga: o que sobra é pausa
                    p["n"] = [{k: z[k] for k in ("m", "c", "f") if k in z} for z in ns]
                    if not primeiro:
                        p["de"] = 1  # ligada à anterior
                    if fam != "drums" and a + (q - k) + e < min(b, total * BAR):
                        p["para"] = 1
                    primeiro = False
                comp[i]["v"][voz].append(p)
            a += d

    for voz in range(vozes):
        g = [(a, [q for q in g if vozes == 1 or (q["m"] < 60) == voz]) for a, g in grade.items()]
        g = [x for x in g if x[1]]
        fim = 0
        for i, (a, ns_) in enumerate(g):
            prox = g[i + 1][0] if i + 1 < len(g) else total * BAR
            b = (a // B + 1) * B if fam == "drums" else max(q["b"] for q in ns_)
            b = prox if prox - b <= B // 4 and fam != "drums" else min(b, prox)
            por(voz, fim, a, None)
            por(voz, a, b, ns_)
            fim = b
        por(voz, fim, total * BAR, None)
    return out | dict(total=len(todas), notas=[dict(t=round(q["t"], 3), f=round(q["fim"], 3), m=q["m"], v=round(q["v"], 2)) for q in todas])


def midi(p: dict) -> bytes:
    def var(n):
        b = [n & 127]
        while n := n >> 7:
            b.append(n & 127 | 128)
        return bytes(b[::-1])

    canal, ev = 9 if familia(p["inst"]) == "drums" else 0, []
    for i, c in enumerate(p["compassos"]):
        for k in range(4):
            us = min(16777215, int(max(0.1, c["t"][k + 1] - c["t"][k]) * 1e6))
            ev.append((i * 1920 + k * 480, 1, b"\xff\x51\x03" + us.to_bytes(3, "big")))
        for q in (q for v in c["v"] for q in v):
            a = i * 1920 + q["s"] * 480 // B
            for z in q.get("n", []):
                if "de" not in q:
                    ev.append((a, 2, bytes([0x90 | canal, z["m"], 96])))
                if "para" not in q:
                    ev.append((a + q["d"] * 480 // B, 0, bytes([0x80 | canal, z["m"], 0])))
    corpo, t = b"\x00\xff\x58\x04\x04\x02\x18\x08\x00" + bytes([0xC0 | canal, INST[p["inst"]]["som"]]), 0
    for a, _, m in sorted(ev, key=lambda e: e[:2]):
        corpo += var(a - t) + m
        t = a
    corpo += b"\x00\xff\x2f\x00"
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, 480) + b"MTrk" + struct.pack(">I", len(corpo)) + corpo


# figura, pontos, tercina
TIPO = {96: ("whole", 0, 0), 72: ("half", 1, 0), 48: ("half", 0, 0), 36: ("quarter", 1, 0), 24: ("quarter", 0, 0), 18: ("eighth", 1, 0), 12: ("eighth", 0, 0),
        9: ("16th", 1, 0), 6: ("16th", 0, 0), 3: ("32nd", 0, 0), 16: ("quarter", 0, 1), 8: ("eighth", 0, 1), 4: ("16th", 0, 1)}


def _harmonia_xml(nome, adiante):
    def parte(n, r):
        alt = {"#": 1, "b": -1}.get(n[1:2])
        return f"<{r}><{r}-step>{n[0]}</{r}-step>" + (f"<{r}-alter>{alt}</{r}-alter>" if alt else "") + f"</{r}>"
    a, _, baixo = nome.partition("/")
    k = 2 if a[1:2] in ("#", "b") else 1
    tipo = {"": "major", "m": "minor", "7": "dominant", "m7": "minor-seventh", "7M": "major-seventh", "4": "suspended-fourth", "9": "major", "°": "diminished", "m7(b5)": "half-diminished"}[a[k:]]
    extra = "<degree><degree-value>9</degree-value><degree-alter>0</degree-alter><degree-type>add</degree-type></degree>" if a[k:] == "9" else ""
    return "<harmony>" + parte(a, "root") + f'<kind text="{a[k:]}">{tipo}</kind>' + (parte(baixo, "bass") if baixo else "") + extra + (f"<offset>{adiante}</offset>" if adiante else "") + "</harmony>"


def musicxml(p: dict, nome: str) -> str:
    nomes, N = BEMOL if p["bemol"] else SUST, len(p["cordas"])
    pautas = p["pautas"]
    oitava = 12 if pautas[0]["tipo"].endswith("8") else 0  # baixo e guitarra são escritos uma oitava acima
    lugar = {BUMBO: ("F", 4, ""), CAIXA: ("C", 5, ""), PRATO: ("G", 5, "<notehead>x</notehead>")}

    def altura(m, s=""):
        n = nomes[m % 12]
        alt = {"#": 1, "b": -1}.get(n[1:], 0)
        return f"<{s}step>{n[0]}</{s}step>" + (f"<{s}alter>{alt}</{s}alter>" if alt else "") + f"<{s}octave>{m // 12 - 1}</{s}octave>"

    def nota(q, i, tipo_pauta):
        tipo, ponto, tres = TIPO[q["d"]]
        liga = [k for k, v in (("stop", "de"), ("start", "para")) if v in q]
        fim = f"<voice>{i * 4 + 1}</voice><type>{tipo}</type>" + "<dot/>" * ponto
        mod = "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>" * tres
        fim += mod
        if "n" not in q:
            return f"<note><rest/><duration>{q['d']}</duration>{fim}<staff>{i + 1}</staff></note>"
        s = ""
        for k, z in enumerate(q["n"][:1] if tipo_pauta == "ritmo" else q["n"]):
            s += "<note>" + "<chord/>" * (k > 0)
            cabeca = ""
            if tipo_pauta == "bat":
                a, b, cabeca = lugar[z["m"]]
                s += f"<unpitched><display-step>{a}</display-step><display-octave>{b}</display-octave></unpitched>"
            elif tipo_pauta == "ritmo":
                s += "<pitch><step>B</step><octave>4</octave></pitch>"
                cabeca = "<notehead>slash</notehead>"
            else:
                s += f"<pitch>{altura(z['m'] + oitava)}</pitch>"
            s += f"<duration>{q['d']}</duration>" + "".join(f'<tie type="{x}"/>' for x in liga) + fim + cabeca + f"<staff>{i + 1}</staff>"
            n = "".join(f'<tied type="{x}"/>' for x in liga)
            if tipo_pauta == "tab":
                n += f"<technical><string>{N - z['c']}</string><fret>{z['f']}</fret></technical>"
            s += (f"<notations>{n}</notations>" if n else "") + "</note>"
        return s

    clave = {"fa": ("F", 4), "fa8": ("F", 4), "sol": ("G", 2), "sol8": ("G", 2), "tab": ("TAB", 5), "bat": ("percussion", None), "ritmo": ("G", 2)}
    x = ['<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 3.1 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">',
         f'<score-partwise version="3.1"><work><work-title>{escape(nome)}</work-title></work><part-list><score-part id="P1"><part-name>{p["nome"]}</part-name></score-part></part-list><part id="P1">']
    for i, c in enumerate(p["compassos"]):
        x.append(f'<measure number="{i + 1}">')
        if i == 0:
            x.append(f"<attributes><divisions>24</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><staves>{len(pautas)}</staves>")
            for k, q in enumerate(pautas):
                a, b = clave[q["tipo"]]
                x.append(f'<clef number="{k + 1}"><sign>{a}</sign>' + (f"<line>{b}</line>" if b else "") + "</clef>")
            if N:
                afin = "".join(f'<staff-tuning line="{k + 1}">{altura(m, "tuning-")}</staff-tuning>' for k, m in enumerate(p["cordas"]))
                x.append(f'<staff-details number="2"><staff-lines>{N}</staff-lines>{afin}</staff-details>')
            if oitava:
                x.append("<transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose>")
            x.append(f'</attributes><direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>{p["bpm"]}</per-minute></metronome></direction-type><sound tempo="{p["bpm"]}"/></direction>')
        for k, q in enumerate(pautas):
            if k:
                x.append("<backup><duration>96</duration></backup>")
            nomes_ = {z["s"]: z["n"] for z in c.get("a", [])} if k == 0 else {}
            for z in c["v"][q["voz"]]:
                x += [_harmonia_xml(v, s_ - z["s"]) for s_, v in nomes_.items() if z["s"] <= s_ < z["s"] + z["d"]]
                x.append(nota(z, k, q["tipo"]))
        x.append("</measure>")
    return "".join(x) + "</part></score-partwise>"
