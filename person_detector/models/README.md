# Compiled detector model

| File | Size | SHA-256 |
|---|---:|---|
| `colibry_person_detector_int8.tflite.nnpa` | 14,224 bytes | `e122d3f17509ad22b6a5bb3f8ba0b4db3775bded00834c991b7f91b6eb35a717` |

This NNPA file was present in the original repository. It has the same size
as the reproducible artifact compiled from the recovered 35,280-byte INT8
TFLite detector, but **a different hash**:

| Reproducible artifact (not in Git) | SHA-256 |
|---|---|
| `colibry_person_detector.nnpa` (model ID `0x3F7B`, compiler 0.2.1) | `fe9897ff4694328b22fb3fc91fba9097ca353a18365c197f196011ed14be9fd2` |

Equal sizes do not prove equivalent contents. Do not assume the file above is
the `0x3F7B` detector, and do not replace or delete it until its provenance is
understood. See the
[detector artifact and flash audit](../../docs/hardware/detector_artifact_and_flash_audit_2026-11-15.md).
