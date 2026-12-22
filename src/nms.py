import cv2
import numpy as np


def nms_boxes(boxes, scores, score_threshold, nms_threshold):
    """Return flat indices for both legacy and current OpenCV bindings."""
    # 精简版 OpenCV 可能裁掉 dnn。仅在接口缺失时回退，原生调用失败仍需上报。
    native = getattr(getattr(cv2, 'dnn', None), 'NMSBoxes', None)
    if callable(native):
        indices = native(boxes, scores, score_threshold, nms_threshold)
        if indices is None:
            return np.empty(0, dtype=int)
        return np.asarray(indices, dtype=int).reshape(-1)
    return _numpy_nms_boxes(boxes, scores, score_threshold, nms_threshold)


def _numpy_nms_boxes(boxes, scores, score_threshold, nms_threshold):
    """Follow OpenCV's NMSFast_:
    keep scores strictly above score_threshold, visit them by descending score (ties keep
    input order), and drop a box whose IoU with an already kept box exceeds nms_threshold.
    boxes are integer [x, y, w, h]; IoU uses integer areas and float32 comparison, as
    OpenCV's Rect overload does. Returns the kept indices as an int array.
    """
    rects = np.asarray(boxes, dtype=np.int64).reshape(-1, 4)
    scores = np.asarray(scores, dtype=np.float32).reshape(-1)
    if len(rects) != len(scores):
        raise ValueError('boxes and scores must have the same length')

    candidates = np.flatnonzero(scores > np.float32(score_threshold))
    order = candidates[np.argsort(-scores[candidates], kind='stable')]

    x1, y1 = rects[:, 0], rects[:, 1]
    x2, y2 = x1 + rects[:, 2], y1 + rects[:, 3]
    areas = rects[:, 2] * rects[:, 3]
    limit = np.float32(nms_threshold)

    kept = []
    for i in order:
        if kept:
            k = np.asarray(kept)
            inter_w = np.minimum(x2[i], x2[k]) - np.maximum(x1[i], x1[k])
            inter_h = np.minimum(y2[i], y2[k]) - np.maximum(y1[i], y1[k])
            empty = (inter_w <= 0) | (inter_h <= 0)
            inter = np.where(empty, 0, inter_w * inter_h).astype(np.float64)
            total = areas[i] + areas[k]
            with np.errstate(divide='ignore', invalid='ignore'):
                distance = np.where(total <= 0, 0.0, 1.0 - inter / (total - inter))
            # OpenCV 先把距离舍入到 float32，再求重叠率，直接算 IoU 会改变临界值。
            overlap = np.float32(1.0) - distance.astype(np.float32)
            if np.any(overlap > limit):
                continue
        kept.append(int(i))
    return np.asarray(kept, dtype=int)
