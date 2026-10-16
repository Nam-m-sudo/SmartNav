"""
Convert a Depth Anything V2 *metric* checkpoint (.pth) into a fast .onnx file
for the SmartNav server. Run ONCE per model, using an environment that has
PyTorch (your old yolo_env has it). From C:\\Projects\\SmartNav:

  Indoor model (you already have this .pth in your Depth-Anything-V2 folder):
    & "<yolo_env>\\Scripts\\python.exe" tools\\export_depth.py indoor "<path>\\depth_anything_v2_metric_hypersim_vits.pth"

  Outdoor model (download the .pth first - see models\\README.md):
    & "<yolo_env>\\Scripts\\python.exe" tools\\export_depth.py outdoor "<path>\\depth_anything_v2_metric_vkitti_vits.pth"

Writes models\\depth_indoor.onnx or models\\depth_outdoor.onnx

Why a fixed input size: the phone sends 360x640 portrait frames (9:16), so the
model is exported at 252x448 (also exactly 9:16, both multiples of the 14-pixel
patch size). Smaller = faster; bigger = finer detail. Change with --height/--width.
"""

import argparse
import sys
import warnings
from pathlib import Path

import torch

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
from depth_anything_v2.dpt import DepthAnythingV2  # noqa: E402  (bundled copy, Apache-2.0)

SETTINGS = {
    # max_depth values come from the official Depth Anything V2 metric README
    "indoor": {"max_depth": 20.0, "trained_on": "Hypersim (indoor)"},
    "outdoor": {"max_depth": 80.0, "trained_on": "Virtual KITTI 2 (outdoor driving)"},
}

ap = argparse.ArgumentParser()
ap.add_argument("mode", choices=SETTINGS)
ap.add_argument("checkpoint", help="path to the *_vits.pth file")
ap.add_argument("--height", type=int, default=448)
ap.add_argument("--width", type=int, default=252)
args = ap.parse_args()

if args.height % 14 or args.width % 14:
    sys.exit("height and width must be multiples of 14")
if "vits" not in Path(args.checkpoint).name:
    print("WARNING: expected a ViT-Small (vits) checkpoint - bigger ones are far too slow on CPU")

cfg = SETTINGS[args.mode]
model = DepthAnythingV2(encoder="vits", features=64, out_channels=[48, 96, 192, 384],
                        max_depth=cfg["max_depth"])
state = torch.load(args.checkpoint, map_location="cpu")
model.load_state_dict(state)
model.eval()

out = TOOLS.parent / "models" / f"depth_{args.mode}.onnx"
out.parent.mkdir(exist_ok=True)
dummy = torch.randn(1, 3, args.height, args.width)
print(f"Exporting {args.mode} model ({cfg['trained_on']}) at {args.height}x{args.width} ...")
with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    torch.onnx.export(
        model, dummy, str(out),
        input_names=["image"], output_names=["depth"],
        opset_version=17, do_constant_folding=True, dynamo=False,
    )

# quick self-check: ONNX output must match PyTorch output
try:
    import numpy as np
    import onnxruntime as ort
    with torch.no_grad():
        ref = model(dummy).numpy()
    got = ort.InferenceSession(str(out), providers=["CPUExecutionProvider"]).run(
        None, {"image": dummy.numpy()})[0]
    print(f"Check: max difference PyTorch vs ONNX = {np.abs(ref - got).max():.4f} m")
except ImportError:
    print("(onnxruntime not installed in this environment - skipped the self-check)")

print(f"\nDone -> {out}  ({out.stat().st_size / 1e6:.0f} MB)")
