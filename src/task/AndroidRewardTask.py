"""Mail attachments and Pioneer Podcast rewards in Cloud Wuthering Waves."""

from ok import Box

from src.task.AndroidTask import AndroidTask, read_number


class AndroidMailTask(AndroidTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Collect mail rewards'
        self.description = 'Collect mail attachments without deleting any messages.'

    def mail_button(self, frame):
        # Collect All stays enabled even when all gifts have been claimed.
        button = self.find_one('mail_collect', frame=frame, box=Box(110, 640, 150, 43), threshold=0.93)
        if not button:
            raise RuntimeError('Cannot confirm Collect All in the mailbox')
        if self.find_one('mail_gift', frame=frame, box=Box(78, 146, 78, 470), threshold=0.9):
            return button

    def collect_mail(self):
        button = self.mail_button(self.verified_frame('mail'))
        if not button:
            return False
        self.click_box(button, after_sleep=0.5)
        self.dismiss_reward('mail')
        if self.mail_button(self.verified_frame('mail')):
            raise RuntimeError('Mail attachments still visible after collection, stopping without retry')
        return True

    def run(self):
        self.report = None
        self.info_clear()
        self.verify_target()
        self.open_menu('terminal_mail', 'mail')
        collected = self.collect_mail()
        self.close_menu('mail')
        self.report = {'mail': collected}
        self.info_set('Mail rewards collected', 'Yes' if collected else 'No')
        return self.report


class AndroidRadioTask(AndroidTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Collect Pioneer Podcast rewards'
        self.description = 'Collect task EXP and unlocked level rewards without buying levels or upgrading the pass.'

    def progress(self, frame):
        boxes = self.ocr(frame=frame, box=Box(130, 112, 350, 76), threshold=0.9, target_height=1440)
        level = read_number(boxes, r'([0-9]{1,2})')
        exp = read_number(boxes, r'([0-9]{1,4})/1000', 1000)
        if level is not None and exp is not None:
            return level, exp

    def collect_button(self, frame, page):
        # Controller shortcuts shift the text inside the button. The paid
        # upgrade beside it starts at x=1000 and must stay outside this search.
        button = self.find_one('radio_collect', frame=frame, box=Box(790, 625, 166, 56), threshold=0.9)
        tab_y = 211 if page == 'radio_tasks' else 121
        dot = self.find_one('radio_dot', frame=frame, box=Box(58, tab_y - 24, 42, 48))
        if bool(dot) != bool(button):
            raise RuntimeError('Podcast reward marker and Collect All disagree')
        return button

    def tap_collect(self, page):
        frame = self.verified_frame(page)
        if not self.collect_button(frame, page):
            return None
        before = self.progress(frame)
        if before is None:
            raise RuntimeError('Cannot confirm Podcast level and EXP')
        # Loading OCR can take longer than an entire page transition.
        button = self.collect_button(self.verified_frame(page), page)
        self.click_box(button, raise_if_not_found=True, after_sleep=0.5)
        return before

    def collect_exp(self):
        before = self.tap_collect('radio_tasks')
        if before is None:
            return False

        def increased():
            frame = self.frame
            if self.page(frame) == 'radio_tasks':
                current = self.progress(frame)
                return current is not None and current > before

        # EXP rolls over on level-up without opening the item reward dialog.
        if not self.wait_until(increased, time_out=6, settle_time=0.5, pre_action=lambda: self.sleep(0.2)):
            raise RuntimeError('Podcast EXP unconfirmed, stopping without retry')
        frame = self.verified_frame('radio_tasks')
        after = self.progress(frame)
        if after is None or after <= before or self.collect_button(frame, 'radio_tasks'):
            raise RuntimeError('Podcast EXP unconfirmed, stopping without retry')
        return True

    def collect_levels(self):
        if self.tap_collect('radio') is None:
            return False
        self.dismiss_reward('radio')
        if self.collect_button(self.verified_frame('radio'), 'radio'):
            raise RuntimeError('Podcast rewards still available, stopping without retry')
        return True

    def run(self):
        self.report = None
        self.info_clear()
        self.verify_target()
        page = self.open_menu('terminal_radio', 'radio', 'radio_tasks')
        if page == 'radio':
            self.navigate('radio', 'radio_tasks_tab', 'radio_tasks')
        exp = self.collect_exp()
        self.info_set('Podcast EXP collected', 'Yes' if exp else 'No')
        self.navigate('radio_tasks', 'radio_rewards_tab', 'radio')
        levels = self.collect_levels()
        self.info_set('Podcast level rewards collected', 'Yes' if levels else 'No')
        self.close_menu('radio')
        self.report = {'exp': exp, 'levels': levels}
        return self.report
