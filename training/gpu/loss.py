"""Detection loss, a PyTorch port of detection_loss() in training/train_edgeguard.py.

objectness: positives + top-64 hard negatives + mean over all negatives
            (cells in the ignore zone around each person are skipped);
boxes:      GIoU + Huber on (x offset, y offset, w, h), positives only.
"""
import torch
import torch.nn.functional as F

from data import GRID_H, GRID_W

ALL_NEG_WEIGHT = 0.5
GIOU_WEIGHT = 1.0
HARD_NEG_K = 64


def detection_loss(pred, target):
    """pred: logits [B,5,30,40] (network output); target: [B,30,40,5] from data.encode."""
    pred = pred.permute(0, 2, 3, 1).float()
    obj = target[..., 0]
    pos = (obj > 0.5).float()
    neg = (obj.abs() < 0.5).float()
    bce = F.binary_cross_entropy_with_logits(pred[..., 0], pos, reduction="none")

    pos_cnt = pos.sum((1, 2))
    has_pos = (pos_cnt > 0).float()
    pos_img = (bce * pos).sum((1, 2)) / pos_cnt.clamp(min=1)
    pos_loss = (pos_img * has_pos).sum() / has_pos.sum().clamp(min=1)

    neg_bce = (bce * neg - (1 - neg) * 1e3).flatten(1)
    hard_neg = neg_bce.topk(HARD_NEG_K, dim=1).values.clamp(min=0).mean()
    all_neg = (bce * neg).sum() / neg.sum().clamp(min=1)
    obj_loss = pos_loss + hard_neg + ALL_NEG_WEIGHT * 20.0 * all_neg

    tv = target[..., 1:5]
    pv = torch.sigmoid(pred[..., 1:5])
    rows = torch.arange(GRID_H, device=pred.device, dtype=torch.float32)[None, :, None]
    cols = torch.arange(GRID_W, device=pred.device, dtype=torch.float32)[None, None, :]

    def corners(v):
        x = (cols + v[..., 0]) / GRID_W
        y = (rows + v[..., 1]) / GRID_H
        return x - v[..., 2] / 2, y - v[..., 3] / 2, x + v[..., 2] / 2, y + v[..., 3] / 2

    tx1, ty1, tx2, ty2 = corners(tv)
    px1, py1, px2, py2 = corners(pv)
    inter = (torch.minimum(tx2, px2) - torch.maximum(tx1, px1)).clamp(min=0) * \
            (torch.minimum(ty2, py2) - torch.maximum(ty1, py1)).clamp(min=0)
    union = (tx2 - tx1) * (ty2 - ty1) + (px2 - px1) * (py2 - py1) - inter
    iou = inter / (union + 1e-7)
    enc = (torch.maximum(tx2, px2) - torch.minimum(tx1, px1)) * (torch.maximum(ty2, py2) - torch.minimum(ty1, py1))
    giou = iou - (enc - union) / (enc + 1e-7)
    n = pos.sum().clamp(min=1)
    giou_loss = ((1 - giou) * pos).sum() / n
    err = (pv - tv).abs()
    huber = torch.where(err <= 0.1, 0.5 * err ** 2, 0.1 * (err - 0.05))
    coord = (huber * pos[..., None]).sum() / (n * 4)
    total = obj_loss + GIOU_WEIGHT * giou_loss + coord
    return total, {"obj": obj_loss.detach(), "giou": giou_loss.detach(), "coord": coord.detach()}
