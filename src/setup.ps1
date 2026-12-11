# Holodeck for Looking Glass - first-time setup (run setup.bat). Portable: everything goes into this
# folder (runtime\, models\); nothing is installed system-wide, no admin rights, no registry.
# Re-runnable: finished steps are skipped. Every direct download is checked against a pinned SHA-256.
param([switch]$Yes, [string]$Root = '')
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'          # Invoke-WebRequest is very slow with the progress bar
if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
$Root = (Resolve-Path $Root).Path
$Src = Join-Path $Root 'src'
$Rt = Join-Path $Root 'runtime'
$Py = Join-Path $Rt 'python\python.exe'
$Dl = Join-Path $Rt 'downloads'

$PY_URL = 'https://www.python.org/ftp/python/3.10.11/python-3.10.11-embed-amd64.zip'
$PY_SHA = '608619F8619075629C9C69F361352A0DA6ED7E62F83A0E19C63E0EA32EB7629D'
$PIP_URL = 'https://files.pythonhosted.org/packages/f3/6e/1736e5b4ae2b778ef2f81c47d797de9f891d4d8acb047a24ca37a60294dd/pip-26.2.1-py3-none-any.whl'
$PIP_SHA = '71138ADF1F4CA900CDB7D289C21B7494329F2332B6D85F0E1C42108C0384ED3E'
$MODEL = 'da2-small'
$MODEL_SHA = '3152477CE0D8D6978D76B995120DE97CB5B928701FD0F817769F59E249A16B70'   # model.safetensors

function Say($t, $c = 'Gray') { Write-Host $t -ForegroundColor $c }
function Get-Checked($url, $out, $sha) {
    if (-not (Test-Path $out)) {
        Say "  downloading $(Split-Path -Leaf $out) ..."
        Invoke-WebRequest $url -OutFile "$out.part" -UseBasicParsing
        Move-Item "$out.part" $out -Force
    }
    $h = (Get-FileHash $out -Algorithm SHA256).Hash
    if ($h -ne $sha) { Remove-Item $out -Force; throw "checksum mismatch for $(Split-Path -Leaf $out) (got $h): download removed, run setup again" }
}

Say ''
Say 'Holodeck for Looking Glass - setup' 'Cyan'
Say "Folder: $Root"
$needPy = -not (Test-Path $Py)
$needModel = -not (Test-Path (Join-Path $Root "models\$MODEL\model.safetensors"))
if (-not $needPy -and -not $needModel) { Say 'Everything is already set up. Start the app with start.bat.' 'Green'; exit 0 }
Say 'This downloads (once, then the app works offline):'
if ($needPy) { Say '  - Python 3.10 (portable, ~10 MB) and its packages: PyTorch CPU, Transformers, OpenVINO (~1 GB on disk)' }
if ($needModel) { Say '  - the depth model Depth Anything V2 Small (~100 MB, Apache-2.0)' }
Say 'Into this folder only. Offline PC? Copy runtime\ and models\ from a set-up copy instead.'
if (-not $Yes) {
    $a = Read-Host 'Continue? [Y/n]'
    if ($a -and $a -notmatch '^[Yy]') { Say 'Nothing done.'; exit 1 }
}
New-Item -ItemType Directory -Force $Dl | Out-Null

if ($needPy) {
    Say '1/3 Python' 'Cyan'
    $zip = Join-Path $Dl 'python-3.10.11-embed-amd64.zip'
    Get-Checked $PY_URL $zip $PY_SHA
    $pyDir = Join-Path $Rt 'python'
    if (Test-Path $pyDir) { Remove-Item -Recurse -Force $pyDir }
    Expand-Archive $zip $pyDir
    # embeddable Python: let it see Lib\site-packages and run site (so pip-installed packages load)
    [IO.File]::WriteAllText((Join-Path $pyDir 'python310._pth'), "python310.zip`r`n.`r`nLib\site-packages`r`n`r`nimport site`r`n")
    $whl = Join-Path $Dl 'pip-26.2.1-py3-none-any.whl'
    Get-Checked $PIP_URL $whl $PIP_SHA
    # a wheel is a zip and pip is pure Python: unpacking it into site-packages installs it
    $sp = Join-Path $pyDir 'Lib\site-packages'
    New-Item -ItemType Directory -Force $sp | Out-Null
    Copy-Item $whl "$whl.zip" -Force
    Expand-Archive "$whl.zip" $sp -Force
    Remove-Item "$whl.zip"
    & $Py -m pip --version
    if ($LASTEXITCODE) { throw 'pip could not be set up' }

    Say '2/3 Packages (the large step)' 'Cyan'
    & $Py -m pip install --no-warn-script-location --disable-pip-version-check --no-cache-dir `
        --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple `
        -r (Join-Path $Src 'requirements.txt') -c (Join-Path $Src 'constraints.txt')
    if ($LASTEXITCODE) { Remove-Item -Recurse -Force (Join-Path $Rt 'python'); throw 'package install failed (Python removed so setup starts clean next time)' }
} else { Say '1/3 Python: already there'; Say '2/3 Packages: already there' }

if ($needModel) {
    Say '3/3 Depth model' 'Cyan'
    $env:HF_HUB_DISABLE_TELEMETRY = '1'
    & $Py -I (Join-Path $Src 'depthmap.py') --download $MODEL
    if ($LASTEXITCODE) { throw 'model download failed' }
    $h = (Get-FileHash (Join-Path $Root "models\$MODEL\model.safetensors") -Algorithm SHA256).Hash
    if ($h -ne $MODEL_SHA) { Remove-Item -Recurse -Force (Join-Path $Root "models\$MODEL"); throw "model checksum mismatch (got $h): removed, run setup again" }
} else { Say '3/3 Depth model: already there' }

Remove-Item -Recurse -Force $Dl -ErrorAction SilentlyContinue
& $Py -I -c "import sys; sys.path.insert(0, r'$Src'); import torch, transformers, openvino, PIL, numpy, depthmap; print('check ok:', torch.__version__, transformers.__version__, openvino.__version__, '- depth on', depthmap.pick_device())"
if ($LASTEXITCODE) { throw 'the final check failed' }
Say ''
Say 'Done. Start the app with start.bat (it opens in your browser).' 'Green'
Say 'Optional: ffmpeg.exe in runtime\ffmpeg\ (only for Looking Glass Portrait videos); see README.'
