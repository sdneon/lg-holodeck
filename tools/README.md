# Command-line tools

`depthmap.bat` and `samsung-rgbd.bat` run offline with the app's portable Python (`runtime\python`, made by `setup.bat`), and nothing else
is installed or changed. Run them from any folder; they find the app folder themselves.

| Tool | What it does | Files it uses in `src\` | Python packages | Also needs |
|---|---|---|---|---|
| `depthmap.bat` | depth maps (`<name>_depth.jpg`) and RGB-D files (`<name>_rgbd.jpg`) for photos or folders; `--download NAME` fetches a model | `runtime-dir.cmd` (finds the runtime), `depthmap.py`, `paths.py` | PyTorch, torchvision, Transformers, Pillow, NumPy; OpenVINO for an Intel GPU (optional) | a model in `models\` (`da2-small` from setup) |
| `gpu-setup.bat` | installs the optional graphics card support (DirectML: any DirectX 12 card) into `runtime\extras\directml` and prepares the depth models for it; then turn it on in Holodeck's Settings. Close Holodeck first | `runtime-dir.cmd`, `gpu_setup.py`, `gpu.py`, `depthmap.py`, `paths.py` | onnxruntime-directml and onnx (downloaded by it, ~30 MB) | a DirectX 12 graphics card |
| `samsung-rgbd.bat` | Samsung Portrait / Live Focus photos to RGB-D (or `--depth-only`), using the depth the phone stored | `runtime-dir.cmd`, `samsung_rgbd.py`, `sources.py` | Pillow only | nothing else: no model, no GPU |

All read `config.json` in the app folder, if there is one: `runtime` (where the portable Python is), and for
`depthmap.bat` also `models` and `model`. See `docs\usage.md` → *Folders and config.json*.

To copy just one tool elsewhere, take the `.bat`, the `src\` files listed for it, and a `runtime\python` (and,
for `depthmap.bat`, `models\`), keeping the same folder layout. Each tool prints its options with `--help`.
