# Liga o Separador de instrumentos. Na primeira vez em uma pasta nova, instala o que falta.
# O Windows limita caminhos a 260 letras, entao o programa roda por uma letra de unidade temporaria.
param([switch]$SemNavegador)
$pasta = $PSScriptRoot
# Se a janela foi fechada no X da ultima vez, a letra antiga ainda existe: reaproveita.
$letra = $null
foreach ($linha in (subst)) {
    $partes = $linha -split ' => ', 2
    if ($partes.Count -eq 2 -and $partes[1] -eq $pasta) { $letra = $partes[0].Substring(0, 1) }
}
if (-not $letra) {
    $usadas = (Get-PSDrive -PSProvider FileSystem).Name
    $letra = 'S','T','U','V','W','X','Y' | Where-Object { $_ -notin $usadas } | Select-Object -First 1
    if (-not $letra) { Write-Host 'Nenhuma letra de unidade livre.'; exit 1 }
    subst "${letra}:" "$pasta"
}
try {
    $py = "${letra}:\.venv\Scripts\python.exe"
    & $py -c "import torch, demucs, bs_roformer, onnxruntime, fastapi, soundfile, imageio_ffmpeg" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Instalando (cerca de 3 GB, so na primeira vez)...'
        if (-not (Get-Command python -ErrorAction SilentlyContinue)) { Write-Host 'Instale o Python 3.12 (python.org) e abra de novo.'; exit 1 }
        python -m venv --clear --without-pip "${letra}:\.venv"
        & $py -m ensurepip --upgrade --default-pip
        & $py -m pip install -r "${letra}:\requirements.txt"
        if ($LASTEXITCODE -ne 0) { Write-Host 'A instalacao falhou.'; exit 1 }
    }
    & $py "${letra}:\baixar_modelos.py"
    if ($LASTEXITCODE -ne 0) { exit 1 }
    if (-not $env:PORT) { $env:PORT = '8765' }
    if (-not $SemNavegador) {
        $espera = "for (`$i=0; `$i -lt 60; `$i++) { try { Invoke-WebRequest http://localhost:$env:PORT -UseBasicParsing | Out-Null; Start-Process http://localhost:$env:PORT; break } catch { Start-Sleep 1 } }"
        Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile', '-Command', $espera
    }
    & $py "${letra}:\app.py"
} finally {
    subst "${letra}:" /d
}
