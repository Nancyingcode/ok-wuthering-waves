import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.nms import nms_boxes


class NmsBoxesTest(unittest.TestCase):
    # Upstream recorded these indices with cv2.dnn.NMSBoxes (OpenCV 5.0).
    def setUp(self):
        self.enterContext(patch('src.nms.cv2', SimpleNamespace()))

    def check(self, boxes, scores, score_threshold, nms_threshold, expected):
        indices = nms_boxes(boxes, scores, score_threshold, nms_threshold)
        self.assertEqual(indices.tolist(), expected)
        self.assertTrue(np.issubdtype(indices.dtype, np.integer))

    def test_suppresses_overlaps_by_descending_score(self):
        boxes = [[10, 10, 50, 50], [12, 12, 50, 50], [100, 100, 30, 30], [105, 98, 30, 30],
                 [200, 0, 10, 10]]
        self.check(boxes, [0.9, 0.8, 0.7, 0.95, 0.55], 0.6, 0.45, [3, 0])

    def test_iou_equal_to_threshold_is_kept(self):
        self.check([[0, 0, 10, 10], [0, 0, 10, 5]], [0.9, 0.8], 0.1, 0.5, [0, 1])

    def test_distance_is_rounded_before_computing_overlap(self):
        # float32(1) - float32(0.9) 略大于 float32(0.1)，直接算交并比会错误保留第二个框。
        self.check([[0, 0, 10, 10], [0, 0, 10, 1]], [0.9, 0.8], 0.5, 0.1, [0])

    def test_ties_keep_input_order(self):
        self.check([[0, 0, 10, 10]] * 3, [0.7, 0.7, 0.7], 0.5, 0.45, [0])

    def test_empty_boxes_overlap_each_other(self):
        self.check([[0, 0, 0, 0], [0, 0, 0, 0], [5, 5, 4, 4]], [0.9, 0.8, 0.6], 0.5, 0.3, [0, 2])

    def test_score_must_exceed_threshold(self):
        self.check([[0, 0, 10, 10]], [0.5], 0.5, 0.45, [])

    def test_no_boxes(self):
        self.check([], [], 0.5, 0.45, [])

    def test_inconsistent_inputs_raise(self):
        with self.assertRaises(ValueError):
            nms_boxes([], [0.7], 0.5, 0.45)

    def test_missing_or_disabled_method(self):
        for dnn in (SimpleNamespace(), SimpleNamespace(NMSBoxes=None)):
            with self.subTest(dnn=dnn), patch('src.nms.cv2', SimpleNamespace(dnn=dnn)):
                self.check([[0, 0, 10, 10]] * 2, [0.6, 0.8], 0.5, 0.45, [1])


class NativeNmsTest(unittest.TestCase):
    def test_fallback_matches_installed_opencv(self):
        native = getattr(getattr(cv2, 'dnn', None), 'NMSBoxes', None)
        if not callable(native):
            self.skipTest('OpenCV build lacks NMSBoxes')

        rng = np.random.default_rng(42)
        boxes = rng.integers(0, 40, size=(64, 4)).tolist()
        scores = rng.integers(0, 11, size=64) / 10
        for threshold in (0.1, 0.45, 0.75):
            args = (boxes, scores.tolist(), 0.5, threshold)
            expected = np.asarray(native(*args)).reshape(-1)
            with self.subTest(threshold=threshold), patch('src.nms.cv2', SimpleNamespace()):
                np.testing.assert_array_equal(nms_boxes(*args), expected)

    def test_preserves_native_indices_and_order(self):
        args = ([[0, 0, 5, 5], [2, 2, 5, 5]], [0.9, 0.8], 0.5, 0.4)
        for result, expected in (
            (np.array([1, 0]), [1, 0]), (np.array([[1], [0]]), [1, 0]),
            ([[1]], [1]), ((1, 0), [1, 0]), ((), []), (None, []),
        ):
            native = Mock(return_value=result)
            with self.subTest(result=result), patch('src.nms.cv2') as cv:
                cv.dnn.NMSBoxes = native
                indices = nms_boxes(*args)
                native.assert_called_once_with(*args)
                self.assertEqual(indices.tolist(), expected)
                self.assertTrue(np.issubdtype(indices.dtype, np.integer))

    def test_native_failure_does_not_trigger_fallback(self):
        with patch('src.nms.cv2') as cv:
            cv.dnn.NMSBoxes.side_effect = RuntimeError('invalid boxes')
            with self.assertRaisesRegex(RuntimeError, 'invalid boxes'):
                nms_boxes([[0, 0, 5, 5]], [0.9], 0.5, 0.4)


class DetectorNmsTest(unittest.TestCase):
    def setUp(self):
        # Exercise the real detector code without installing optional runtimes or loading weights.
        self.enterContext(patch.dict(sys.modules, {'onnxruntime': Mock(), 'openvino': Mock()}))
        from src.OnnxYolo8Detect import OnnxYolo8Detect
        from src.OpenVinoYolo8Detect import OpenVinoYolo8Detect

        onnx = OnnxYolo8Detect.__new__(OnnxYolo8Detect)
        onnx.preprocess_target_h = onnx.preprocess_target_w = 64
        onnx.input_name, onnx.output_name = 'input', 'output'
        onnx.session = Mock()
        vino = OpenVinoYolo8Detect.__new__(OpenVinoYolo8Detect)
        vino.input_width = vino.input_height = 64
        vino.input_layer, vino.output_layer = 'input', 'output'
        vino.compiled_model = Mock()
        self.detectors = [(onnx, onnx.session.run), (vino, vino.compiled_model)]
        for detector, _ in self.detectors:
            detector.dic_labels = {0: 'echo', 1: 'other'}
            detector.iou_threshold = 0.4

    def test_both_backends_filter_labels_and_suppress_duplicates(self):
        outputs = np.array([
            [10, 10, 8, 8, 0.75, 0],
            [11, 10, 8, 8, 0.875, 0],
            [30, 30, 8, 8, 0, 0.95],
            [40, 40, 8, 8, 0.5, 0],
        ], dtype=np.float32).T[None]
        for detector, _ in self.detectors:
            with self.subTest(backend=type(detector).__name__), patch('src.nms.cv2', SimpleNamespace()):
                boxes = detector._postprocess([outputs.copy()], (0, 0), (64, 64), 0.5, 0)
                self.assertEqual([(b.name, b.x, b.y, b.width, b.height, b.confidence) for b in boxes],
                                 [('echo', 7, 6, 8, 8, 0.875)])

    def test_inference_errors_are_logged_without_nms(self):
        for detector, infer in self.detectors:
            with self.subTest(backend=type(detector).__name__), patch('src.nms.cv2') as cv:
                infer.side_effect = RuntimeError('inference failed')
                with patch(f'{type(detector).__module__}.logger') as logger:
                    self.assertEqual(detector.detect(np.zeros((64, 64, 3), dtype=np.uint8)), [])
                    logger.error.assert_called_once()
                    self.assertIn('inference failed', logger.error.call_args.args[0])
                cv.dnn.NMSBoxes.assert_not_called()


if __name__ == '__main__':
    unittest.main()
