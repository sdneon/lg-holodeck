# Third-party software and models

Nothing below is included in this repository. `setup.bat` downloads it from the official sources into
`runtime\` and `models\`; each keeps its own licence.

| Component | Used for | Licence | Source |
|---|---|---|---|
| Python 3.10.11 (embeddable) | runs the app | PSF License | python.org |
| pip | installs the packages | MIT | pypi.org |
| PyTorch (CPU build) | runs the depth model | BSD-3-Clause | download.pytorch.org |
| Transformers | loads the depth model | Apache-2.0 | pypi.org (Hugging Face) |
| OpenVINO | Intel GPU acceleration | Apache-2.0 | pypi.org (Intel) |
| Pillow | image files | MIT-CMU (HPND) | pypi.org |
| NumPy | image maths | BSD-3-Clause | pypi.org |
| other packages pulled in by the above (see `src\constraints.txt`) | | their own (mostly MIT / BSD / Apache-2.0) | pypi.org |
| **Depth Anything V2 Small** (default model) | depth estimation | **Apache-2.0** | huggingface.co/depth-anything/Depth-Anything-V2-Small-hf |
| Depth Anything V2 Base / Large (optional) | depth estimation | **CC-BY-NC-4.0 (non-commercial only)** | huggingface.co/depth-anything |
| Apple Depth Pro (optional, `--download depth-pro`) | depth estimation | Apple's licence for the model (see its model card) | huggingface.co/apple/DepthPro-hf |
| ONNX Runtime with DirectML (optional, `tools\gpu-setup.bat`) | depth on any DirectX 12 graphics card | MIT | pypi.org (Microsoft) |
| ONNX (optional, same) | prepares the model for it | Apache-2.0 | pypi.org |
| FFmpeg (optional, you place `ffmpeg.exe` yourself) | Portrait videos | LGPL / GPL depending on the build | ffmpeg.org |

Depth Anything V2: Yang et al., "Depth Anything V2", 2024, https://github.com/DepthAnything/Depth-Anything-V2.

Looking Glass, Looking Glass Go and Looking Glass Portrait are trademarks of Looking Glass Factory, Inc.
This project is not affiliated with Looking Glass Factory.
