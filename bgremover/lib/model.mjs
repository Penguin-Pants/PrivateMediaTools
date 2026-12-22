import { fileURLToPath } from "node:url";

export const MODELS_DIR = fileURLToPath(new URL("../models/", import.meta.url));
export const MODEL_ID = "onnx-community/BiRefNet_lite-ONNX";
export const MODEL_REVISION = "de15b22ba131738a16dff04aab8bdf8dc32e3ac1";
export const MODEL_FILES = [
  { file: "config.json", sha256: "50acd2d700ee3d5facdcf3aab2312bb586372726dce8bdd5741bdae0ca6eb84f" },
  { file: "preprocessor_config.json", sha256: "447d9ccb2c4129ab0ca045fc293e7d79dbc45e293ac1e94818d865db77f65a54" },
  { file: "onnx/model.onnx", sha256: "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333" },
];
