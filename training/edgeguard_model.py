"""EdgeGuard grid detector, NNPA-friendly (Conv2D, DepthwiseConv2D, ReLU, Add only).

Input/output contract (shared with training/gpu/models.py and the firmware):
  input  (120, 160, 1) grayscale in [0, 1]
  output (30, 40, 5)   raw logits: objectness, x offset, y offset, width, height

Differences from the earlier phase-1 baseline (5.5k params):
  * configurable width (stem / feature channels) and depth,
  * 5x5 depthwise kernels -> receptive field ~135 px instead of ~55 px, so a
    whole standing person (up to the full 120 px image height) is visible to
    the cell that predicts it.
"""
import tf_keras as keras

IMAGE_W, IMAGE_H = 160, 120
GRID_W, GRID_H = 40, 30


def build_edgeguard_model(stem=16, features=32, blocks=8, kernel=5, name="edgeguard_detector"):
    inputs = keras.Input(shape=(IMAGE_H, IMAGE_W, 1), name="grayscale_input")
    x = keras.layers.Conv2D(stem, 3, strides=2, padding="same", activation="relu",
                            kernel_initializer="he_normal", name="stem_conv")(inputs)
    x = keras.layers.DepthwiseConv2D(3, strides=2, padding="same", activation="relu",
                                     depthwise_initializer="he_normal", name="downsample_dw")(x)
    x = keras.layers.Conv2D(features, 1, padding="same", activation="relu",
                            kernel_initializer="he_normal", name="expand_pw")(x)
    for b in range(1, blocks + 1):
        y = keras.layers.DepthwiseConv2D(kernel, padding="same", activation="relu",
                                         depthwise_initializer="he_normal", name=f"dw_{b}")(x)
        y = keras.layers.Conv2D(features, 1, padding="same", activation="linear",
                                kernel_initializer=keras.initializers.RandomNormal(stddev=0.02),
                                name=f"pw_{b}")(y)
        x = keras.layers.Add(name=f"add_{b}")([x, y])
        x = keras.layers.ReLU(name=f"relu_{b}")(x)
    out = keras.layers.Conv2D(5, 1, padding="same", activation="linear",
                              kernel_initializer=keras.initializers.RandomNormal(stddev=0.01),
                              name="grid_predictions")(x)
    model = keras.Model(inputs, out, name=name)
    k, bias = model.get_layer("grid_predictions").get_weights()
    bias[0] = -4.0          # start with "no person" everywhere (prior ~2%)
    model.get_layer("grid_predictions").set_weights([k, bias])
    return model
