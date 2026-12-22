"""Writes stub-model.onnx, a tiny stand-in with the input and output names of the real model.

It marks bright pixels as foreground. Needs: pip install onnx
"""
from pathlib import Path

from onnx import TensorProto, checker, helper, save

image = helper.make_tensor_value_info("input_image", TensorProto.FLOAT, [1, 3, "h", "w"])
mask = helper.make_tensor_value_info("output_image", TensorProto.FLOAT, [1, 1, "h", "w"])
nodes = [
    helper.make_node("ReduceMean", ["input_image"], ["mean"], axes=[1], keepdims=1),
    helper.make_node("Mul", ["mean", "gain"], ["output_image"]),
]
gain = helper.make_tensor("gain", TensorProto.FLOAT, [], [10.0])
model = helper.make_model(
    helper.make_graph(nodes, "stub", [image], [mask], [gain]),
    opset_imports=[helper.make_opsetid("", 17)],
    ir_version=8,
)
checker.check_model(model)
save(model, Path(__file__).with_name("stub-model.onnx"))
