#!/usr/bin/env python3
"""Rebuild and validate a Colibry-friendly YOLOv8n layer-4 feature extractor.

This script does not modify the source ONNX model. It creates reference and
rewritten subgraphs in ~/models/colibry_yolo/compression_trial and compares
outputs using ONNX Runtime.
"""
from __future__ import annotations

import copy
from collections import Counter
from pathlib import Path

import numpy as np
import onnx
from onnx import helper, numpy_helper
import onnxruntime as ort

SOURCE = Path.home() / "models/colibry_yolo/relu_experiment/yolov8n_relu_experiment.onnx"
TARGET = "/model.4/cv2/act/Relu_output_0"
OUTDIR = Path.home() / "models/colibry_yolo/compression_trial"


def attrs(node):
    return {a.name: helper.get_attribute_value(a) for a in node.attribute}


def value_shapes(model):
    result = {}
    for v in list(model.graph.input) + list(model.graph.output) + list(model.graph.value_info):
        try:
            dims = []
            for d in v.type.tensor_type.shape.dim:
                dims.append(int(d.dim_value) if d.HasField("dim_value") and d.dim_value > 0 else None)
            result[v.name] = dims
        except Exception:
            pass
    return result


def producer_map(nodes):
    return {out: i for i, node in enumerate(nodes) for out in node.output if out}


def ancestor_indices(nodes, target, initializer_names, graph_input_names):
    producers = producer_map(nodes)
    selected = set()
    stack = [target]
    while stack:
        tensor = stack.pop()
        if not tensor or tensor in initializer_names or tensor in graph_input_names:
            continue
        idx = producers.get(tensor)
        if idx is None:
            raise RuntimeError(f"Cannot trace tensor {tensor!r} to a node, initializer, or graph input")
        if idx in selected:
            continue
        selected.add(idx)
        stack.extend(x for x in nodes[idx].input if x)
    return selected


def get_target_info(inferred_model, target):
    for v in list(inferred_model.graph.value_info) + list(inferred_model.graph.output):
        if v.name == target:
            return copy.deepcopy(v)
    # Known YOLOv8n layer-4 shape for a 160x128 input.
    return helper.make_tensor_value_info(target, onnx.TensorProto.FLOAT, [1, 64, 16, 20])


def make_slice(base_model, nodes, init_map, target, inferred_model, name):
    base_inputs = {v.name: v for v in base_model.graph.input if v.name not in init_map}
    used_nodes = ancestor_indices(nodes, target, set(init_map), set(base_inputs))
    selected_nodes = [copy.deepcopy(node) for i, node in enumerate(nodes) if i in used_nodes]
    used_init = {tensor for node in selected_nodes for tensor in node.input if tensor in init_map}
    selected_inits = [copy.deepcopy(init_map[n]) for n in sorted(used_init)]
    used_graph_inputs = {tensor for node in selected_nodes for tensor in node.input if tensor in base_inputs}
    selected_inputs = [copy.deepcopy(base_inputs[n]) for n in base_inputs if n in used_graph_inputs]
    output_info = get_target_info(inferred_model, target)
    graph = helper.make_graph(
        selected_nodes,
        name,
        inputs=selected_inputs,
        outputs=[output_info],
        initializer=selected_inits,
    )
    result = helper.make_model(
        graph,
        producer_name="colibry-yolo-layer4-rebuild",
        opset_imports=[copy.deepcopy(op) for op in base_model.opset_import],
    )
    result.ir_version = base_model.ir_version
    onnx.checker.check_model(result)
    return result


def replace_field(node, field, values):
    node.ClearField(field)
    getattr(node, field).extend(values)


def main():
    if not SOURCE.is_file():
        raise FileNotFoundError(f"Source YOLO ONNX model not found: {SOURCE}")
    OUTDIR.mkdir(parents=True, exist_ok=True)

    original = onnx.load(str(SOURCE))
    onnx.checker.check_model(original)
    inferred = onnx.shape_inference.infer_shapes(original)
    shapes = value_shapes(inferred)
    nodes = list(original.graph.node)
    init_map = {item.name: item for item in original.graph.initializer}
    input_names = {v.name for v in original.graph.input if v.name not in init_map}
    initial_ancestors = ancestor_indices(nodes, TARGET, set(init_map), input_names)
    producers = producer_map(nodes)

    # Save a reference subgraph from the original graph for numerical comparison.
    reference = make_slice(original, nodes, init_map, TARGET, inferred, "yolov8n_layer4_reference")
    reference_path = OUTDIR / "yolov8n_layer4_reference.onnx"
    onnx.save(reference, str(reference_path))

    split_replacements = {}
    concat_conv_replacements = {}
    new_initializers = []

    # Rewrite Split fed by Conv->Relu (the C2f channel split pattern).
    split_count = 0
    for split_idx in sorted(initial_ancestors):
        split = nodes[split_idx]
        if split.op_type != "Split":
            continue
        split_attrs = attrs(split)
        axis = int(split_attrs.get("axis", 0))
        if axis not in (1, -3):
            raise RuntimeError(f"Unsupported Split axis {axis} for {split.name or split.output[0]}")
        data_tensor = split.input[0]
        pred_idx = producers.get(data_tensor)
        if pred_idx is None:
            raise RuntimeError(f"No producer for Split input {data_tensor}")
        pred = nodes[pred_idx]
        relu = pred if pred.op_type == "Relu" else None
        if relu is not None:
            conv_input_tensor = relu.input[0]
        else:
            conv_input_tensor = data_tensor
        conv_idx = producers.get(conv_input_tensor)
        if conv_idx is None or nodes[conv_idx].op_type != "Conv":
            raise RuntimeError(
                f"Expected Conv->Relu->Split or Conv->Split for {split.name!r}; got "
                f"{pred.op_type} and upstream node "
                f"{nodes[conv_idx].op_type if conv_idx is not None else 'missing'}"
            )
        conv = nodes[conv_idx]
        ca = attrs(conv)
        if int(ca.get("group", 1)) != 1:
            raise RuntimeError(f"Split rewrite only supports group=1 Conv; got {ca.get('group')} in {conv.name}")
        weight_name = conv.input[1]
        if weight_name not in init_map:
            raise RuntimeError(f"Conv weight {weight_name} is not an initializer")
        weights = numpy_helper.to_array(init_map[weight_name])
        bias_name = conv.input[2] if len(conv.input) > 2 and conv.input[2] else None
        bias = numpy_helper.to_array(init_map[bias_name]) if bias_name else None
        sizes = []
        for out_name in split.output:
            sh = shapes.get(out_name)
            sizes.append(sh[1] if sh and len(sh) > 1 and sh[1] else None)
        if any(v is None for v in sizes):
            in_shape = shapes.get(data_tensor)
            channels = in_shape[axis] if in_shape and len(in_shape) > axis else None
            if channels is None or channels % len(split.output):
                raise RuntimeError(f"Cannot infer split sizes for {split.name!r}: {sizes}")
            sizes = [channels // len(split.output)] * len(split.output)
        sizes = [int(v) for v in sizes]
        if sum(sizes) != weights.shape[0]:
            raise RuntimeError(
                f"Split channel sizes {sizes} do not match Conv output channels {weights.shape[0]} ({conv.name})"
            )

        branches = []
        offset = 0
        for part, (out_name, size) in enumerate(zip(split.output, sizes)):
            suffix = f"split{split_idx}_part{part}"
            wname = f"colibry_{suffix}_weight"
            wpart = np.ascontiguousarray(weights[offset:offset + size])
            init_map[wname] = numpy_helper.from_array(wpart, name=wname)
            new_initializers.append(wname)
            conv_tmp = f"colibry_{suffix}_conv_out"
            cnode = copy.deepcopy(conv)
            cnode.name = f"colibry_{suffix}_conv"
            conv_inputs = [conv.input[0], wname]
            if bias is not None and part == 0:
                bname = f"colibry_{suffix}_bias"
                bpart = np.ascontiguousarray(bias[offset:offset + size])
                init_map[bname] = numpy_helper.from_array(bpart, name=bname)
                new_initializers.append(bname)
                conv_inputs.append(bname)
            replace_field(cnode, "input", conv_inputs)
            replace_field(cnode, "output", [conv_tmp if relu is not None else out_name])
            branches.append(cnode)
            if relu is not None:
                rnode = copy.deepcopy(relu)
                rnode.name = f"colibry_{suffix}_relu"
                replace_field(rnode, "input", [conv_tmp])
                replace_field(rnode, "output", [out_name])
                branches.append(rnode)
            offset += size
        split_replacements[split_idx] = branches
        split_count += 1

    # Rewrite each channel-axis Concat consumed by Conv into parallel Conv branches + Add.
    concat_count = 0
    concat_idxs = [i for i in sorted(initial_ancestors) if nodes[i].op_type == "Concat"]
    for concat_idx in concat_idxs:
        concat = nodes[concat_idx]
        concat_attrs = attrs(concat)
        axis = int(concat_attrs.get("axis", 0))
        if axis not in (1, -3):
            raise RuntimeError(f"Unsupported Concat axis {axis} for {concat.name or concat.output[0]}")
        consumers = [
            i for i in sorted(initial_ancestors)
            if concat.output[0] in nodes[i].input
        ]
        if not consumers:
            raise RuntimeError(f"No consumer found for required feature Concat {concat.name!r}")
        for conv_idx in consumers:
            conv = nodes[conv_idx]
            if conv.op_type != "Conv" or not conv.input or conv.input[0] != concat.output[0]:
                raise RuntimeError(
                    f"Feature Concat {concat.name!r} has an unsupported ancestor consumer: "
                    f"{conv.op_type} {conv.name}"
                )
            ca = attrs(conv)
            if int(ca.get("group", 1)) != 1:
                raise RuntimeError(f"Concat rewrite only supports group=1 Conv; got {ca.get('group')} in {conv.name}")
            weight_name = conv.input[1]
            if weight_name not in init_map:
                raise RuntimeError(f"Conv weight {weight_name} is not an initializer")
            weights = numpy_helper.to_array(init_map[weight_name])
            channels = []
            for in_name in concat.input:
                shape = shapes.get(in_name)
                if not shape or len(shape) < 2 or not shape[1]:
                    raise RuntimeError(f"Cannot infer channels for Concat input {in_name!r} in {concat.name}")
                channels.append(int(shape[1]))
            if sum(channels) != weights.shape[1]:
                raise RuntimeError(
                    f"Concat input channels {channels} sum to {sum(channels)}, but Conv {conv.name} "
                    f"expects {weights.shape[1]} input channels"
                )
            bias_name = conv.input[2] if len(conv.input) > 2 and conv.input[2] else None
            bias = numpy_helper.to_array(init_map[bias_name]) if bias_name else None
            branches = []
            branch_outputs = []
            offset = 0
            for part, (in_name, size) in enumerate(zip(concat.input, channels)):
                suffix = f"concat{concat_idx}_conv{conv_idx}_part{part}"
                wname = f"colibry_{suffix}_weight"
                wpart = np.ascontiguousarray(weights[:, offset:offset + size, :, :])
                init_map[wname] = numpy_helper.from_array(wpart, name=wname)
                new_initializers.append(wname)
                out_tmp = f"colibry_{suffix}_out"
                branch_outputs.append(out_tmp)
                cnode = copy.deepcopy(conv)
                cnode.name = f"colibry_{suffix}"
                conv_inputs = [in_name, wname]
                if bias is not None and part == 0:
                    # Bias is included once; adding it to every branch would multiply it.
                    conv_inputs.append(bias_name)
                replace_field(cnode, "input", conv_inputs)
                replace_field(cnode, "output", [out_tmp])
                branches.append(cnode)
                offset += size

            add_nodes = []
            running = branch_outputs[0]
            for part, next_output in enumerate(branch_outputs[1:], start=1):
                final_part = part == len(branch_outputs) - 1
                add_output = conv.output[0] if final_part else f"colibry_concat{concat_idx}_sum{part}"
                add_nodes.append(helper.make_node(
                    "Add", [running, next_output], [add_output],
                    name=f"colibry_concat{concat_idx}_add{part}",
                ))
                running = add_output
            concat_conv_replacements[conv_idx] = branches + add_nodes
            concat_count += 1

    overlap = set(split_replacements) & set(concat_conv_replacements)
    if overlap:
        raise RuntimeError(f"Unexpected node rewrite collision at indexes {sorted(overlap)}")

    rewritten_nodes = []
    for idx, node in enumerate(nodes):
        if idx in split_replacements:
            rewritten_nodes.extend(split_replacements[idx])
        elif idx in concat_conv_replacements:
            rewritten_nodes.extend(concat_conv_replacements[idx])
        else:
            rewritten_nodes.append(copy.deepcopy(node))

    candidate = make_slice(
        original, rewritten_nodes, init_map, TARGET, inferred,
        "yolov8n_layer4_colibry_candidate",
    )
    candidate_path = OUTDIR / "yolov8n_layer4_candidate.onnx"
    onnx.save(candidate, str(candidate_path))

    print("Source model:", SOURCE)
    print("Reference subgraph:", reference_path)
    print("Candidate subgraph:", candidate_path)
    print("Split nodes rewritten:", split_count)
    print("Concat->Conv nodes rewritten:", concat_count)
    counts = Counter(n.op_type for n in candidate.graph.node)
    print("Candidate operators:", dict(sorted(counts.items())))
    unsupported = {"Split", "Concat", "Resize", "Constant"}.intersection(counts)
    if unsupported:
        raise RuntimeError(f"Candidate still contains unsupported operators: {sorted(unsupported)}")

    ref_session = ort.InferenceSession(str(reference_path), providers=["CPUExecutionProvider"])
    cand_session = ort.InferenceSession(str(candidate_path), providers=["CPUExecutionProvider"])
    input_name = ref_session.get_inputs()[0].name
    input_shape = ref_session.get_inputs()[0].shape
    concrete_shape = [int(d) if isinstance(d, int) else 1 for d in input_shape]
    tests = {
        "zeros": np.zeros(concrete_shape, dtype=np.float32),
        "ones": np.ones(concrete_shape, dtype=np.float32),
        "random": np.random.default_rng(2026).random(concrete_shape, dtype=np.float32),
    }
    all_pass = True
    for label, sample in tests.items():
        ref_out = ref_session.run([TARGET], {input_name: sample})[0]
        cand_out = cand_session.run([TARGET], {input_name: sample})[0]
        diff = np.abs(ref_out - cand_out)
        ok = bool(np.allclose(ref_out, cand_out, rtol=1e-4, atol=1e-5))
        all_pass &= ok
        print(
            f"{label}: reference_shape={ref_out.shape}, candidate_shape={cand_out.shape}, "
            f"max_abs_diff={float(diff.max()):.8g}, mean_abs_diff={float(diff.mean()):.8g}, "
            f"allclose={ok}"
        )
    if not all_pass:
        raise RuntimeError("Numerical comparison failed; do not use candidate for quantization yet")
    print("RESULT: candidate matches reference within tolerance.")
    print("Both files are separate from the original YOLO model.")


if __name__ == "__main__":
    main()
