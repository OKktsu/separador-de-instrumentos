"""Separação de instrumentos: BS-RoFormer SW, com o Demucs de reserva para o baixo."""
import os
import threading
from pathlib import Path

ROOT = Path(__file__).parent
os.environ.setdefault("TORCH_HOME", str(ROOT / "modelos"))
os.environ["HF_HUB_OFFLINE"] = "1"

import numpy as np
import torch
import yaml

RATE = 44100
PESOS = ROOT / "modelos" / "bs-roformer-sw" / "BS-Rofo-SW-Fixed.ckpt"
PADRAO = "combinado" if PESOS.exists() else "demucs"
_modelos: dict[str, torch.nn.Module] = {}
_placa = threading.Lock()  # um trabalho por vez na placa de vídeo


def _roformer():
    if "roformer" not in _modelos:
        import bs_roformer
        from bs_roformer.inference import SafeLoaderWithTuple
        from bs_roformer.utils import get_model_from_config
        from ml_collections import ConfigDict
        texto = (Path(bs_roformer.__file__).parent / "configs" / "BS-Rofo-SW-Fixed.yaml").read_text("utf-8")
        cfg = ConfigDict(yaml.load(texto, Loader=SafeLoaderWithTuple))
        net = get_model_from_config("bs_roformer", cfg)
        # weights_only: o arquivo só pode trazer números, nunca código.
        net.load_state_dict(torch.load(PESOS, map_location="cpu", weights_only=True))
        net.nomes, net.trecho = list(cfg.training.instruments), int(cfg.inference.chunk_size)
        _modelos["roformer"] = net.eval()
    return _modelos["roformer"]


def _rodar_roformer(audio, progresso, aparelho, sobreposicao=2, net=None):
    net = (net or _roformer()).to(aparelho)
    C, passo = net.trecho, net.trecho // sobreposicao
    borda = C - passo
    n = audio.shape[1]
    # As pontas são espelhadas para que todo trecho tenha contexto dos dois lados.
    x = np.pad(audio, ((0, 0), (borda, borda)), mode="reflect" if n > borda else "constant")
    total = x.shape[1]
    inicios = list(range(0, max(1, total - borda), passo))
    janela = torch.hann_window(C + 2, periodic=False)[1:-1]
    soma = torch.zeros(len(net.nomes), 2, total)
    peso = torch.zeros(total)
    with torch.inference_mode(), torch.autocast(aparelho, dtype=torch.float16, enabled=aparelho == "cuda"):
        for k, i in enumerate(inicios):
            parte = torch.from_numpy(x[:, i:i + C].astype(np.float32))
            m = parte.shape[1]
            parte = torch.nn.functional.pad(parte, (0, C - m)).to(aparelho)
            saida = net(parte[None])[0].float().cpu()
            saida = saida if saida.ndim == 3 else saida[None]
            soma[..., i:i + m] += saida[..., :m] * janela[:m]
            peso[i:i + m] += janela[:m]
            progresso(min(0.99, (k + 1) / len(inicios)))
    saida = (soma / peso.clamp_min(1e-8))[..., borda:borda + n].numpy()
    if not np.isfinite(saida).all():
        raise RuntimeError("O modelo devolveu valores inválidos.")
    return dict(zip(net.nomes, saida))


def _rodar_demucs(audio, progresso, aparelho, nome="htdemucs_6s", passadas=1):
    from demucs.apply import apply_model
    from demucs.pretrained import get_model
    if nome not in _modelos:
        _modelos[nome] = get_model(nome).eval()
    net = _modelos[nome]
    mix = torch.from_numpy(audio)
    ref = mix.mean(0)
    media, desvio = ref.mean(), ref.std() + 1e-8

    def aviso(info):
        feito = info.get("shift_idx", 0) + info["segment_offset"] / audio.shape[1]
        progresso(min(0.99, feito / passadas))

    with torch.no_grad():
        out = apply_model(net, ((mix - media) / desvio)[None], device=aparelho, shifts=passadas,
                          split=True, overlap=0.25, callback=aviso)[0].cpu()
    # Sem devolver a média: ela viraria ruído constante em cada faixa.
    return dict(zip(net.sources, (out * desvio).numpy()))


def _energia(x, janela=RATE // 2):
    """Energia média em volta de cada amostra (meio segundo)."""
    p = np.cumsum(np.pad((x.astype(np.float64) ** 2).mean(0), (janela // 2 + 1, janela // 2)))
    return np.maximum(p[janela:] - p[:-janela], 0)[:x.shape[1]] / janela


def resgatar_baixo(novas, baixo_reserva, limite_db=10, tempero=0.3):
    """Onde o baixo some no modelo novo mas o Demucs o encontra, usa o do Demucs.

    No resto, 30% do Demucs: a mistura teve nota melhor que cada modelo sozinho
    (nota_modelos.py). O que entra no baixo sai de "other", para as faixas continuarem somando a música.
    """
    a, b = _energia(novas["bass"]), _energia(baixo_reserva)
    falta = 10 * np.log10((b + 1e-9) / (a + 1e-9)) - limite_db
    mistura = (np.clip(falta / 6, 0, 1) * (b > 1e-5)).astype(np.float32)
    extra = (baixo_reserva - novas["bass"]) * (mistura + tempero * (1 - mistura))
    return {**novas, "bass": novas["bass"] + extra, "other": novas["other"] - extra}


def _rodar_combinado(audio, progresso, aparelho):
    # O Demucs muda de uma rodada para outra (notas chegam a sumir); a média de 4 deixa o baixo estável.
    reserva = _rodar_demucs(audio, lambda p: progresso(p * 0.35), aparelho, passadas=4)["bass"]
    _modelos["htdemucs_6s"].to("cpu")
    novas = _rodar_roformer(audio, lambda p: progresso(0.35 + p * 0.64), aparelho)
    return resgatar_baixo(novas, reserva)


def _bandas_mel(n_bandas, n_fft=2048, sr=RATE):
    """Quais frequências entram em cada banda mel (escala do Slaney, a mesma do librosa)."""
    f_sp, corte = 200 / 3, 1000.0
    passo = np.log(6.4) / 27
    mel = lambda f: np.where(f < corte, f / f_sp, corte / f_sp + np.log(np.maximum(f, 1e-9) / corte) / passo)
    hz = lambda m: np.where(m < corte / f_sp, m * f_sp, corte * np.exp(passo * (m - corte / f_sp)))
    p = hz(np.linspace(0, float(mel(np.array(sr / 2.0))), n_bandas + 2))
    f = np.linspace(0, sr / 2, n_fft // 2 + 1)
    d = np.diff(p)
    rampa = p[:, None] - f[None]
    w = np.maximum(0, np.minimum(-rampa[:-2] / d[:-1, None], rampa[2:] / d[1:, None]))
    w[0, 0] = w[-1, -1] = 1
    return w > 0


class _MelRoformer(torch.nn.Module):
    """Mel-Band RoFormer com as peças do pacote bs_roformer, no formato do modelo de guitarras."""

    def __init__(self, m):
        super().__init__()
        from bs_roformer.bs_roformer import BandSplit, MaskEstimator, RotaryEmbedding, Transformer
        self.hop, self.fft = m["stft_hop_length"], m["stft_n_fft"]
        b = torch.from_numpy(_bandas_mel(m["num_bands"], self.fft, m["sample_rate"]))
        idx = torch.cat([torch.nonzero(q)[:, 0] for q in b])
        self.register_buffer("idx", (idx[:, None] * 2 + torch.arange(2)).reshape(-1), persistent=False)
        self.register_buffer("vezes", b.sum(0).repeat_interleave(2).float()[:, None, None], persistent=False)
        dims = tuple(4 * int(q.sum()) for q in b)
        rt, rf = RotaryEmbedding(dim=m["dim_head"]), RotaryEmbedding(dim=m["dim_head"])
        t = dict(dim=m["dim"], heads=m["heads"], dim_head=m["dim_head"], flash_attn=True, norm_output=True, add_value_residual=False)
        self.layers = torch.nn.ModuleList(torch.nn.ModuleList([
            Transformer(depth=m["time_transformer_depth"], rotary_embed=rt, **t),
            Transformer(depth=m["freq_transformer_depth"], rotary_embed=rf, **t)]) for _ in range(m["depth"]))
        self.band_split = BandSplit(dim=m["dim"], dim_inputs=dims)
        self.mask_estimators = torch.nn.ModuleList([MaskEstimator(dim=m["dim"], dim_inputs=dims, depth=m["mask_estimator_depth"] + 1, mlp_expansion_factor=m["mlp_expansion_factor"])])

    def forward(self, x):
        B, _, n = x.shape
        jan = torch.hann_window(self.fft, device=x.device)
        S = torch.stft(x.reshape(-1, n), self.fft, self.hop, window=jan, return_complex=True)
        F, Q = S.shape[1:]
        S = S.reshape(B, 2, F, Q).transpose(1, 2).reshape(B, F * 2, Q)  # frequência e lado intercalados
        h = torch.view_as_real(S[:, self.idx]).permute(0, 2, 1, 3).reshape(B, Q, -1)
        h = self.band_split(h)
        for tempo, freq in self.layers:
            K = h.shape[2]
            h = tempo(h.transpose(1, 2).reshape(B * K, Q, -1))[0].reshape(B, K, Q, -1).transpose(1, 2)
            h = freq(h.reshape(B * Q, K, -1))[0].reshape(B, Q, K, -1)
        m = self.mask_estimators[0](h).float().reshape(B, Q, -1, 2).permute(0, 2, 1, 3).contiguous()
        soma = torch.zeros(B, F * 2, Q, 2, device=x.device).index_add_(1, self.idx, m) / self.vezes.clamp_min(1)
        S = (S * torch.view_as_complex(soma)).reshape(B, F, 2, Q).transpose(1, 2).reshape(B * 2, F, Q)
        return torch.istft(S, self.fft, self.hop, window=jan, length=n).reshape(B, 2, n)


def _modelo_guitarras():
    if "guitarras" not in _modelos:
        from bs_roformer.inference import SafeLoaderWithTuple
        pasta = ROOT / "modelos" / "guitarras"
        cfg = yaml.load((pasta / "config.yaml").read_text("utf-8"), Loader=SafeLoaderWithTuple)
        net = _MelRoformer(cfg["model"])
        net.load_state_dict(torch.load(pasta / "modelo.ckpt", map_location="cpu", weights_only=True))
        net.nomes, net.trecho = ["solo"], int(cfg["audio"]["chunk_size"])
        _modelos["guitarras"] = net.eval()
    return _modelos["guitarras"]


SOBRA = 0.08  # quanto da outra guitarra fica em cada uma


def separar_guitarras(audio, progresso=lambda p: None):
    """Divide a faixa de guitarra em (solo, base). As duas somadas dão a faixa original.

    Uma passada só deixa o som picotado. A média de três (normal, invertida e com os lados trocados) e um
    pouco da outra guitarra bem baixinho (-22 dB) tapam os buracos: nos testes com guitarras conhecidas a nota
    subiu cerca de 1 dB e o timbre do solo ficou bem mais perto do verdadeiro.
    """
    def rodar(ap):
        voltas = [(1, 1), (-1, 1), (1, -1)]
        soma = 0
        for k, (sinal, lado) in enumerate(voltas):
            y = _rodar_roformer(np.ascontiguousarray(audio[::lado] * sinal), lambda p: progresso((k + p) / 3), ap, 2, net)["solo"]
            soma = soma + y[::lado] * sinal
        return soma / 3

    with _placa:
        net = _modelo_guitarras()
        try:
            try:
                a = rodar("cuda" if torch.cuda.is_available() else "cpu")
            except torch.cuda.OutOfMemoryError:
                torch.cuda.empty_cache()
                a = rodar("cpu")
        finally:
            net.to("cpu")
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
    solo = (a * (1 - 2 * SOBRA) + audio * SOBRA).astype(np.float32)
    return solo, audio - solo


def sem_sobra(parte, outra):
    """Tira de uma guitarra o pouquinho da outra. Pro ouvido ele ajuda; na hora de escrever as notas, atrapalha."""
    return ((1 - SOBRA) * parte - SOBRA * outra) / (1 - 2 * SOBRA)


def separar_lados(audio):
    """Dois instrumentos iguais, um puxado para cada lado do som. Devolve (esquerda, direita) ou None se for um só."""
    F, H = 4096, 1024
    jan = torch.hann_window(F)
    S = torch.stft(torch.from_numpy(np.ascontiguousarray(audio)), F, H, window=jan, return_complex=True)
    e = S.abs() ** 2
    soma = e.sum(0) + 1e-12
    pan = (e[1] - e[0]) / soma  # -1: só na esquerda, 1: só na direita
    h = torch.histogram(pan.flatten(), torch.linspace(-1, 1, 41), weight=soma.flatten()).hist.numpy()
    h = np.convolve(h / h.sum(), np.ones(3) / 3, "same")
    esq, dir_ = int(h[:20].argmax()), 20 + int(h[20:].argmax())
    vale = h[esq:dir_ + 1].min()
    # Precisa haver dois montes de energia separados, com um vale fundo entre eles.
    if dir_ - esq < 8 or vale > 0.35 * min(h[esq], h[dir_]) or min(h[:20].sum(), h[20:].sum()) < 0.12:
        return None
    corte = (esq + int(h[esq:dir_ + 1].argmin())) / 20 - 0.975
    m = torch.sigmoid((pan - corte) * 12)
    d = torch.istft(S * m, F, H, window=jan, length=audio.shape[1]).numpy()
    return audio - d, d


def separar(audio: np.ndarray, progresso=lambda p: None, modelo: str = PADRAO, **opcoes) -> dict[str, np.ndarray]:
    """audio: (2, amostras) float32 a 44,1 kHz. Devolve {instrumento: (2, amostras)}."""
    rodar = {"combinado": _rodar_combinado, "roformer": _rodar_roformer, "demucs": _rodar_demucs}[modelo]
    _placa.acquire()
    try:
        if torch.cuda.is_available():
            try:
                return rodar(audio, progresso, "cuda", **opcoes)
            except torch.cuda.OutOfMemoryError:
                print("Memória da placa de vídeo insuficiente; usando o processador (demora bem mais).")
                torch.cuda.empty_cache()
        return rodar(audio, progresso, "cpu", **opcoes)
    finally:
        # Devolve a memória da placa para os outros programas.
        for net in _modelos.values():
            net.to("cpu")
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        _placa.release()
