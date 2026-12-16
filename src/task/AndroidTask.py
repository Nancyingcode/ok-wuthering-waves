"""Shared navigation for the 1280x720 Simplified Chinese MuMu layout."""

import re

import numpy as np
from ok import BaseTask, Box, Config

PACKAGES = {'cloud': 'com.kuro.cloudgame', 'native': 'com.kurogame.mingchao'}


def read_number(boxes, pattern, maximum=None):
    values = [int(match[1]) for box in boxes if (match := re.fullmatch(pattern, box.name))]
    if len(values) == 1 and (maximum is None or values[0] <= maximum):
        return values[0]


class AndroidTask(BaseTask):
    report = None
    config_class = Config

    def load_config(self):
        # Keep per-instance settings from the former Android launcher without changing the PC working directory.
        self.config = self.config_class(self.__class__.__name__, self.default_config,
                                        folder=self.executor.device_manager.task_folder, validator=self.validate)

    def guide_tab(self, name, frame):
        # Controller shoulder-button hints shift both tabs 46 pixels right.
        x = 375 if name == 'weekly_tab' else 177
        return self.find_one(name, frame=frame, box=Box(x, 75, 150, 39))

    def verify_target(self):
        package = PACKAGES[self.executor.config.get('client', 'cloud')]
        self.executor.device_manager.verify_target(package)

    def page(self, frame):
        if frame is None or frame.shape != (720, 1280, 3):
            raise RuntimeError('Expected a 1280x720 MuMu game frame')

        def visible(name):
            box = self.find_one(name, frame=frame)
            if box is None:
                return False
            # Normalized template scores stay high under the disconnect overlay.
            return np.mean(box.crop_frame(frame).min(axis=2) > 210) > 0.05

        # Sprint can be replaced by a character action after casting a skill.
        if visible('world_terminal') and (visible('world_run') or visible('world_jump')):
            return 'world'
        if visible('world_pad_menu'):
            # A character action can replace sprint while the controller prompts remain.
            if visible('world_pad_run') or (visible('pad_lb') and visible('pad_rt')):
                return 'world'
        if visible('terminal_close'):
            if visible('terminal_book') and visible('terminal_guide'):
                return 'terminal'
            # Controller focus enlarges the guide and tints it gold on return.
            if visible('terminal_mail') and self.find_one('terminal_pad_guide', frame=frame):
                return 'terminal'
        if visible('guide_title') and visible('guide_close'):
            # Weekly travel has a similar counter and chests at the same height.
            if self.guide_tab('daily_tab', frame) and visible('daily_activity'):
                return 'daily'
            if self.guide_tab('weekly_tab', frame) and self.guide_tab('daily_inactive', frame):
                return 'weekly'
        if visible('reward_obtained') and self.reward_exit(frame):
            return 'reward'
        if visible('menu_close'):
            if visible('mail_title') and self.find_one('mail_all', frame=frame, box=Box(70, 97, 155, 37)):
                return 'mail'
            if self.find_one('radio_limit', frame=frame):
                if visible('radio_title') and self.find_one('radio_channel', frame=frame):
                    return 'radio'
                if visible('radio_tasks_title') and self.find_one('radio_rewards_tab', frame=frame):
                    return 'radio_tasks'
        return None

    def verified_frame(self, expected):
        self.verify_target()
        frame = self.next_frame()
        if self.page(frame) != expected:
            raise RuntimeError(f'Expected {expected}, screen changed or blocked')
        return frame

    def wait_page(self, *pages):
        def check():
            page = self.page(self.frame)
            return page if page in pages else None

        page = self.wait_until(check, time_out=6, settle_time=0.2, pre_action=lambda: self.sleep(0.12))
        if not page:
            raise RuntimeError(f'Could not confirm {pages}')
        return page

    def navigate(self, page, name, *destinations):
        frame = self.verified_frame(page)
        target = self.find_one(name, frame=frame)
        if not target and name == 'terminal_guide':
            target = self.find_one('terminal_pad_guide', frame=frame)
        self.click_box(target, raise_if_not_found=True, after_sleep=0.3)
        return self.wait_page(*destinations)

    def reward_exit(self, frame):
        return self.find_one('reward_continue', frame=frame) or self.find_one('reward_pad_back', frame=frame)

    def dismiss_reward(self, destination):
        self.wait_page('reward')
        frame = self.verified_frame('reward')
        self.click_box(self.reward_exit(frame), raise_if_not_found=True, after_sleep=0.3)
        self.wait_page(destination)

    def open_terminal(self):
        # Switching to a controller moves the menu, but IPC taps still work.
        frame = self.verified_frame('world')
        menu = self.find_one('world_terminal', frame=frame) or self.find_one('world_pad_menu', frame=frame)
        self.click_box(menu, raise_if_not_found=True, after_sleep=0.3)
        return self.wait_page('terminal')

    def open_menu(self, entry, *pages):
        page = self.wait_page('world', 'terminal', *pages)
        if page == 'world':
            page = self.open_terminal()
        if page == 'terminal':
            page = self.navigate('terminal', entry, *pages)
        return page

    def close_menu(self, page, close='menu_close'):
        destination = self.navigate(page, close, 'terminal', 'world')
        if destination == 'terminal':
            self.navigate('terminal', 'terminal_close', 'world')
        self.verified_frame('world')
