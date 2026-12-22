from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cv2

from ok.test.TaskTestCase import TaskTestCase

from config import config
from src.task.ChangeEchoTask import ChangeEchoTask, CONFIRM_REGION


class TestChangeEchoOcrROI(TaskTestCase):
    task_class = ChangeEchoTask
    config = {**config, 'template_matching': dict(config['template_matching'])}

    def test_production_confirmation_crop_preserves_text_and_position(self):
        source = cv2.imread(str(Path(__file__).resolve().parents[1] / 'ok_templates/echo_enhance.png'))
        left, top, right, bottom = CONFIRM_REGION
        self.assertLess((right - left) * (bottom - top), 0.03)
        for width, height in ((1280, 720), (1920, 1080), (3840, 2160)):
            with self.subTest(size=(width, height)), TemporaryDirectory() as directory:
                image = cv2.resize(source, (width, height))
                path = str(Path(directory) / 'echo.png')
                self.assertTrue(cv2.imwrite(path, image))
                self.set_image(path)
                self.assertIsNone(self.task._active_button('确认', *CONFIRM_REGION, dark=True))

                # 旧图是强化弹窗。仅将其真实按钮移到重构弹窗的位置，验证局部 OCR 和坐标还原。
                dx, dy = round(.11 * width), round(.11 * height)
                image[dy:, dx:] = image[:-dy, :-dx].copy()
                self.assertTrue(cv2.imwrite(path, image))
                self.set_image(path)
                button = self.task._active_button('确认', *CONFIRM_REGION, dark=True)
                self.assertIsNotNone(button)
                x, y = button.center()
                self.assertAlmostEqual(x / width, .80, delta=.03)
                self.assertAlmostEqual(y / height, .835, delta=.03)


if __name__ == '__main__':
    unittest.main()
