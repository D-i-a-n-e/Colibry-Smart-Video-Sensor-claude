#!/usr/bin/env python3
"""NNPA memory helpers shared by the PC tools: register addresses, SPIS
handshake codes and the descrambling of an image stored in NNPA memory
(depth 1, packing level 3) into a 160x120 array."""
import numpy as np

INPUT_START_MADDR_ADDR = 0x30000018   # NNPA input_start_maddr register
CAMIF_IMG_SIZE_CFG_ADDR = 0x2001E004  # CAMIF img_size_cfg register
NNPA_MEM_BASE = 0x30001000
MSG_NO_STREAMING = 0
MSG_READ_REGISTER = 3
MSG_WAIT_IMAGE_READY = 5
MSG_IMAGE_READY_FOR_DL = 10


def descramble_nnpa_image(raw: bytes, height: int, width: int) -> np.ndarray:
    """Reorder an NNPA-memory image (depth 1, packing level 3) into H x W.

    Same addressing as Colibry_spis_api.descramble_spi_img_nnpa, vectorised.
    """
    pack_lvl = 3
    h = np.arange(height)[:, None]
    w = np.arange(width)[None, :]
    row_addr_incr = (width + 1) // 2
    mem_row = h * row_addr_incr + w // 2
    mem_bank = (h + w) % 2
    mem_col = mem_bank * 8 + (mem_row & ((1 << pack_lvl) - 1)) * (8 >> pack_lvl)
    mem_row = mem_row >> pack_lvl
    idx = mem_row * 16 + mem_col
    buf = np.frombuffer(bytes(raw), dtype=np.uint8)
    return buf[idx].astype(np.uint8)
