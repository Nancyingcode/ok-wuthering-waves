import re

import cv2

from ok import Logger, TaskDisabledException
from src.Labels import Labels
from src.task.FarmEchoTask import FarmEchoTask
from src.task.ForgeryTask import ForgeryTask
from src.task.GardenTask import GardenTask
from src.task.MergeEchoTask import MergeEchoTask
from src.task.NightmareNestTask import NightmareNestTask
from src.task.TacetTask import TacetTask
from src.task.SimulationTask import SimulationTask
from src.task.WWOneTimeTask import WWOneTimeTask
from src.task.BaseCombatTask import BaseCombatTask
from src.task.BaseWWTask import f_white_color

logger = Logger.get_logger(__name__)

DAILY_WAVEPLATES = re.compile(r'^([0-9]{1,3})/180$')
MAIL_CLAIM_ALL = re.compile(
    r'全部[领領]取|一[键鍵][领領]取|Claim\s*All|Collect\s*All|一括受取|すべて受け取る|모두\s*받기|Reclamar todo', re.I)
BATTLE_PASS_UNLOCK = re.compile(r'^(?:立即解[锁鎖]|Unlock Now)$', re.I)
BATTLE_PASS_CONFIRM = re.compile(r'^(?:确定|確定|Confirm|OK)$', re.I)
BATTLE_PASS_UNSAFE_DIALOG = re.compile(
    r'取消|解[锁鎖][确確][认認]|[确確][认認定](?:购买|購買|解[锁鎖])|消耗星[声聲]|cancel|confirm (?:purchase|unlock)', re.I)
REWARD_POPUP = re.compile(r'^(?:获得|獲得|获得物品|獲得物品|获得奖励|獲得獎勵|Items Obtained|Rewards Obtained)$', re.I)
GIFT_RESTRICTIONS = re.compile(r'购买|購買|消耗|充值|自选|自選|兑换|兌換|purchase|spend|select one|exchange', re.I)
EVENTS_HEADER = re.compile(r'^(推荐活动|推薦活動|Featured Events|Recommended Events|Events)$', re.I)
GIFT_EVENT = re.compile(r'赠礼|贈禮|签到|簽到|献礼|獻禮|\b(?:gifts?|check[ -]?in|log[ -]?in rewards?)\b', re.I)
CLAIM_CARD = re.compile(r'^(可[领領]取|Claimable|Claim)$', re.I)
CHECK_IN_STATE = re.compile(r'^(?:[待已](?:签到|簽到|[领領]取)|Claimed|Locked|Not Claimed)$', re.I)
FREE_GIFT = re.compile(r'^(?:免[费費][领領]取(?:[奖獎][励勵])?|Free Claim|Claim (?:for Free|Free(?: Rewards?)?))$', re.I)
GIFT_ACTION = re.compile(r'^(?:(?:全部|一[键鍵])?[领領]取(?:[奖獎][励勵])?|Claim (?:All|Rewards?))$', re.I)
GIFT_UNSAFE = re.compile(
    r'[付消][费費]|支付|[储儲]值|[购購售价價]|[选選][择擇]|任[选選]|[补補][签簽领領]|解[锁鎖]|[确確][认認]|[$¥￥€£]|'
    r'\b(?:buy|paid|pay|cost|price|top[ -]?up|recharge|redeem|choose|select(?:ion|or)?|choice|premium|'
    r'unlock|confirm|USD|CNY)\b', re.I)
GIFT_BLOCKERS = [GIFT_RESTRICTIONS, GIFT_UNSAFE, BATTLE_PASS_UNSAFE_DIALOG, BATTLE_PASS_CONFIRM]
NOTIFICATION_RED = {'r': (150, 255), 'g': (0, 100), 'b': (0, 150)}
CLAIM_FREE_EVENT_GIFTS = 'Claim Free Event Gifts'
CHECK_WEEKLY_GARDEN = 'Check Weekly Garden'
AUTO_FARM_NIGHTMARE_NEST = 'Auto Farm all Nightmare Nest'
MERGE_ECHO_IF_DISCARDED_OVER_1000 = 'Merge Echo If discarded > 1000'
TELEPORT_AND_FARM_4C_ECHO = 'Teleport and Farm 4C Echo'
ADDITIONAL_TASKS = 'Additional Tasks to Run After Daily Task'


class DailyTask(WWOneTimeTask, BaseCombatTask):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "📅 Daily Task"
        self.support_schedule_task = True
        self.support_tasks = ["Tacet Suppression", "Forgery Challenge", "Simulation Challenge"]
        self.default_config = {
            'Which to Farm': self.support_tasks[0],
            'Which Tacet Suppression to Farm': 1,  # starts with 1
            'Which Forgery Challenge to Farm': 1,  # starts with 1
            'Material Selection': 'Shell Credit',
            'Farm Nightmare Nest for Daily Echo': True,
            CLAIM_FREE_EVENT_GIFTS: False,
            ADDITIONAL_TASKS: [CHECK_WEEKLY_GARDEN],
        }
        self.config_description = {
            'Which Tacet Suppression to Farm': 'The Tacet Suppression number in the F2 list.',
            'Which Forgery Challenge to Farm': 'The Forgery Challenge number in the F2 list.',
            'Material Selection': 'Resonator EXP / Weapon EXP / Shell Credit',
            'Farm Nightmare Nest for Daily Echo': 'Farm 1 Echo from Nightmare Nest to complete Daily Task when needed.',
            CLAIM_FREE_EVENT_GIFTS: 'Claim free event check-ins and gifts at the start of each run. Excludes mail.',
            ADDITIONAL_TASKS: 'Select optional tasks. Nightmare Nest runs before stamina farming to help complete '
                              'the daily task; the other tasks run afterward.',
        }
        material_option_list = ['Resonator EXP', 'Weapon EXP', 'Shell Credit']
        self.config_type = {
            'Which to Farm': {
                'type': "drop_down",
                'options': self.support_tasks,
                'sub_configs': {
                    'Tacet Suppression': ['Which Tacet Suppression to Farm'],
                    'Forgery Challenge': ['Which Forgery Challenge to Farm'],
                    'Simulation Challenge': [
                        'Material Selection'],
                }
            },
            'Material Selection': {
                'type': 'drop_down',
                'options': material_option_list
            },
            ADDITIONAL_TASKS: {
                'type': 'multi_selection',
                'options': [
                    CHECK_WEEKLY_GARDEN,
                    AUTO_FARM_NIGHTMARE_NEST,
                    MERGE_ECHO_IF_DISCARDED_OVER_1000,
                    TELEPORT_AND_FARM_4C_ECHO,
                ],
            },
        }
        self.add_exit_after_config()
        self.description = "Login, claim monthly card, farm echo, and claim daily reward"

    def run(self):
        self.validate_additional_tasks()

        WWOneTimeTask.run(self)
        self.logged_in = False
        self.ensure_main(time_out=180)
        self.leave_realm_after_login()
        if self.config.get(CLAIM_FREE_EVENT_GIFTS, False) is True:
            self.claim_free_event_gifts()

        additional_tasks = self.config.get(ADDITIONAL_TASKS) or []
        farm_all_nests = AUTO_FARM_NIGHTMARE_NEST in additional_tasks
        farm_daily_echo = self.config.get('Farm Nightmare Nest for Daily Echo')

        used_stamina, daily_reward_ready = self.open_daily()
        # 未知活跃度不能当作未达标。独立勾选的全量巢穴不依赖活跃度。
        activity_incomplete = daily_reward_ready is False
        target = self.config.get('Which to Farm', self.support_tasks[0])
        # 从其他版本导入的刷取目标可能未注册，不能默认把波片花在模拟挑战上。
        known_target = target in self.support_tasks
        if activity_incomplete and not known_target:
            self.log_warning(self.tr('Unknown daily farming target. Skipping activity-based farming.'))
        farm_for_activity = activity_incomplete and known_target
        need_stamina = farm_for_activity and used_stamina is not None and used_stamina < 180
        need_daily_echo = farm_for_activity and farm_daily_echo and target != self.support_tasks[0]

        if farm_all_nests or need_daily_echo:
            self._run_daily_nightmare(farm_all_nests)

        if need_stamina:
            if target == self.support_tasks[0]:
                self.get_task_by_class(TacetTask).farm_tacet(daily=True, used_stamina=used_stamina,
                                                             config=self.config)
            elif target == self.support_tasks[1]:
                self.get_task_by_class(ForgeryTask).farm_forgery(daily=True, used_stamina=used_stamina,
                                                                 config=self.config)
            else:
                self.get_task_by_class(SimulationTask).farm_simulation(daily=True, used_stamina=used_stamina,
                                                                       config=self.config)
            self.sleep(4)

        self.claim_daily()

        self.claim_mail()
        self.sleep(1)
        battle_pass_claimed = self.claim_battle_pass()
        self.run_additional_tasks()
        if battle_pass_claimed:
            self.log_info(self.tr('Daily Task Completed'), notify=True)
        else:
            self.log_warning(self.tr('Daily tasks finished. Battle Pass rewards skipped because the page was not detected.'),
                             notify=True)

    def _run_daily_nightmare(self, farm_all_nests):
        nightmare_task = self.get_task_by_class(NightmareNestTask)
        # 日常衔接时保留已打开的指南。任务实例会跨账号复用，须还原进入前的实例覆盖。
        missing = object()
        previous = nightmare_task.__dict__.get('ensure_main', missing)
        try:
            nightmare_task.ensure_main = lambda *args, **kwargs: None
            if farm_all_nests:
                self.log_debug('Auto Farm all Nightmare Nest')
                self.run_task_by_class(NightmareNestTask)
            else:
                self.log_debug('Farm Nightmare Nest for Daily Echo')
                nightmare_task.run_capture_mode()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_error(self.tr('NightmareNestTask Failed'), e)
            self.screenshot('NightmareNestTask')
            self.ensure_main(time_out=180)
        finally:
            if previous is missing:
                nightmare_task.__dict__.pop('ensure_main', None)
            else:
                nightmare_task.ensure_main = previous

    def validate_additional_tasks(self):
        additional_tasks = self.config.get(ADDITIONAL_TASKS) or []
        if TELEPORT_AND_FARM_4C_ECHO in additional_tasks:
            farm_echo_task = self.get_task_by_class(FarmEchoTask)
            if farm_echo_task.config.get('Teleport to Boss', 'No') == 'No':
                raise Exception(
                    self.tr(
                        'Teleport and Farm 4C Echo requires "Teleport to Boss" to be enabled in Farm Echo Task.'
                    )
                )
        if AUTO_FARM_NIGHTMARE_NEST in additional_tasks:
            nightmare_task = self.get_task_by_class(NightmareNestTask)
            if not nightmare_task.config.get('Which to Farm'):
                raise Exception(
                    self.tr(
                        'Auto Farm all Nightmare Nest requires at least one "Which to Farm" option.'
                    )
                )
        return True

    def leave_realm_after_login(self, time_out=20):
        # 重登时退出副本弹窗可能遮住副本图标，但队伍 HUD 仍会让 ensure_main 提前成功。
        def in_open_world():
            if self.in_world():
                return True
            if self.find_one([Labels.confirm_btn_hcenter_vcenter, Labels.confirm_btn_highlight_hcenter_vcenter]):
                self.log_info('a dialog covers the HUD after login, closing it')
                self.back(after_sleep=2)
            elif self.in_realm():
                self.log_info('Daily Task started inside a realm, leaving it first')
                self.esc_world_confirm()
            return False

        if not self.wait_until(in_open_world, time_out=time_out, raise_if_not_found=False) and not self.in_world():
            self.log_info('world icon not found after login, continuing')

    def run_additional_tasks(self):
        additional_tasks = self.config.get(ADDITIONAL_TASKS) or []
        if CHECK_WEEKLY_GARDEN in additional_tasks:
            self.check_weekly_garden()
        if MERGE_ECHO_IF_DISCARDED_OVER_1000 in additional_tasks:
            self.check_discarded_echo()
        if TELEPORT_AND_FARM_4C_ECHO in additional_tasks:
            self.log_info(self.tr('Daily task completed, start teleport to farm 4C echo'), notify=True)
            self.run_task_by_class(FarmEchoTask)

    def check_weekly_garden(self):
        self.info_set('current task', 'check weekly garden')
        self.log_info(self.tr('check weekly garden'))
        try:
            garden_task = self.get_task_by_class(GardenTask)
            garden_task.open_garden_weekly_page()
            if garden_task.is_weekly_garden_completed():
                self.log_info(self.tr('weekly garden already completed'))
                return
            self.log_info(self.tr('weekly garden not completed, run GardenTask'))
            self.run_task_by_class(GardenTask)
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_error(self.tr('GardenTask Failed'), e)
            self.screenshot('GardenTask')
            self.ensure_main(time_out=180)

    def check_discarded_echo(self):
        self.info_set('current task', 'check discarded echo')
        self.log_info(self.tr('check discarded echo'))
        merge_echo_task = self.get_task_by_class(MergeEchoTask)
        old_notify_if_not_enough = merge_echo_task.notify_if_not_enough
        try:
            merge_echo_task.notify_if_not_enough = False
            self.run_task_by_class(MergeEchoTask)
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_error(self.tr('MergeEchoTask Failed'), e)
            self.screenshot('MergeEchoTask')
            self.ensure_main(time_out=180)
        finally:
            merge_echo_task.notify_if_not_enough = old_notify_if_not_enough

    def battle_pass_open(self):
        if self.in_team()[0] or self.in_world():
            return False
        return bool(self.ocr(0.2, 0.13, 0.32, 0.22, match=re.compile(r'\d+')))

    def _open_battle_pass(self):
        try:
            self.send_key_down('alt')
            self.sleep(0.05)
            self.click_relative(0.86, 0.05)
        finally:
            self.send_key_up('alt')
        return self._wait_for_battle_pass_rewards(allow_confirm=False)

    def _battle_pass_dialog(self):
        # 底层经验数字可能透过弹窗被识别。保留异常弹窗的标志，禁止回退到坐标领取。
        texts = self.ocr(0.16, 0.18, 0.84, 0.96, threshold=0.8)
        # 任务描述本身也可能含有“消耗”，仅在确认奖励时才检查全部消费词。
        markers = (REWARD_POPUP, BATTLE_PASS_UNLOCK, BATTLE_PASS_CONFIRM, BATTLE_PASS_UNSAFE_DIALOG)
        if any(pattern.search(box.name) for box in texts for pattern in markers):
            return texts
        return []

    def _battle_pass_reward_confirm(self, texts):
        # 付费解锁与免费确认在同一行，只接受同一帧中标题和两个按钮都唯一且位置正确的组合。
        if any(GIFT_RESTRICTIONS.search(box.name) or BATTLE_PASS_UNSAFE_DIALOG.search(box.name) for box in texts):
            return None
        title = self.find_boxes(texts, match=REWARD_POPUP)
        unlock = self.find_boxes(texts, match=BATTLE_PASS_UNLOCK)
        confirm = self.find_boxes(texts, match=BATTLE_PASS_CONFIRM)
        if len(title) != 1 or len(unlock) != 1 or len(confirm) != 1:
            return None
        if not self.find_boxes(title, boundary=self.box_of_screen(0.35, 0.19, 0.65, 0.34)):
            return None
        if not self.find_boxes(unlock, boundary=self.box_of_screen(0.21, 0.85, 0.46, 0.96)):
            return None
        if self.find_boxes(confirm, boundary=self.box_of_screen(0.54, 0.85, 0.79, 0.96)):
            return confirm[0]

    def _wait_for_battle_pass_rewards(self, allow_confirm=True):
        confirmed = False

        def page_ready():
            nonlocal confirmed
            dialog = self._battle_pass_dialog()
            if not dialog:
                return self.battle_pass_open()
            # 回执可能延迟多帧，每次领取最多确认一次，直到电台页重新稳定。
            if allow_confirm and not confirmed:
                if button := self._battle_pass_reward_confirm(dialog):
                    # 取消可能发生在 OCR 期间，点击后的 sleep 才检查就晚了。
                    self.executor.check_enabled()
                    self.click(button, after_sleep=0.5)
                    confirmed = True
            return False

        return self.wait_until(page_ready, time_out=10, settle_time=1, raise_if_not_found=False)

    def claim_battle_pass(self):
        self.log_info(self.tr('battle pass'))
        opened = self._open_battle_pass()
        if opened:
            self.executor.check_enabled()
            self.click_relative(0.04, 0.3, after_sleep=1)
            opened = not self._battle_pass_dialog()
        if opened:
            self.executor.check_enabled()
            self.click_relative(0.68, 0.91, hcenter=True, after_sleep=3)
            self.click_relative(0.04, 0.17, after_sleep=2)
            opened = self._wait_for_battle_pass_rewards()
        if opened:
            self.executor.check_enabled()
            self.click_relative(0.68, 0.91, hcenter=True, after_sleep=2)
            opened = self._wait_for_battle_pass_rewards()
        if not opened:
            self.log_warning(self.tr('Battle Pass page not detected. Skipping rewards.'))
        self.ensure_main()
        return bool(opened)

    def open_daily(self):
        self.log_info(self.tr('open_daily'))
        self.openF2Book("gray_book_quest")
        self.click(0.17, 0.12, after_sleep=1)
        progress = self.ocr(0.1, 0.1, 0.5, 0.75, match=DAILY_WAVEPLATES)
        if not progress:
            self.click(0.974, 0.6, after_sleep=1)
            progress = self.ocr(0.1, 0.1, 0.5, 0.75, match=DAILY_WAVEPLATES)
        # 已完成的波片任务翻页后仍可能看不到，不能据此再消耗 180 点。
        current = None
        if len(progress) == 1 and (match := DAILY_WAVEPLATES.fullmatch(progress[0].name)):
            used = int(match[1])
            if used <= 180:
                current = used
        self.info_set('current daily progress', current if current is not None else '?')
        points = self._wait_for_daily_points()
        self.info_set('total daily points', points if points is not None else '?')
        if points is None:
            self.log_warning(self.tr('Could not confirm daily activity. Skipping activity-based farming.'))
            return current, None
        if current is None and points < 100:
            self.log_warning(self.tr('Could not confirm Waveplates used. Skipping stamina farming.'))
        return current, points >= 100

    def get_total_daily_points(self):
        # 保留原有整数接口，涉及消耗的判断使用可区分未知值的稳定读数。
        points = self._read_daily_points() or 0
        self.info_set('total daily points', points)
        return points

    def _read_daily_points(self, recheck=False):
        # 排除标题和里程碑，保留区域内所有候选，避免过滤后将拆开的数字误判为唯一结果。
        if recheck:
            # 左边缘漏掉首位时，20 或 100 都可能只剩下 0。扩大左侧留白并放大复核。
            boxes = self.ocr(0.16, 0.82, 0.285, 0.885, threshold=0.8,
                             frame_processor=lambda image: cv2.resize(image, None, fx=2, fy=2,
                                                                       interpolation=cv2.INTER_CUBIC))
        else:
            boxes = self.ocr(0.175, 0.82, 0.285, 0.885, threshold=0.8)
        if len(boxes) != 1:
            return None
        text = boxes[0].name.strip()
        if re.fullmatch(r'0|[1-9][0-9]{0,2}', text):
            return int(text)
        return None

    def _wait_for_daily_points(self):
        previous = None

        def read_stable():
            nonlocal previous
            points = self._read_daily_points()
            stable = points is not None and points == previous
            previous = points
            if not stable:
                return None
            if points < 100 and self._read_daily_points(recheck=True) != points:
                previous = None
                return None
            # wait_until 需要真值，元组可保留有效的零分。
            return (points,)

        result = self.wait_until(read_stable, time_out=5, settle_time=0)
        return result[0] if result else None

    def claim_free_event_gifts(self):
        self.info_set('current task', 'check free event gifts')
        try:
            self.executor.check_enabled()
            self.send_key('f1', after_sleep=1.5)
            self._check_event_gifts()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f'Skipping event gifts: {e}')
        self.ensure_main(time_out=20)

    def _event_texts(self):
        # 全屏 OCR 期间可能已收到取消请求，不能等到点击后的 sleep 才检查。
        texts = self.ocr(log=False)
        self.executor.check_enabled()
        return texts

    def _event_page(self):
        texts = self._event_texts()
        headers = self.find_boxes(texts, match=EVENTS_HEADER, boundary=self.box_of_screen(0, 0, 0.3, 0.12))
        # 弹窗背景可能透出活动标题和按钮，不在遮罩下尝试领取或翻页。
        if len(headers) == 1 and not self.find_boxes(texts, match=[REWARD_POPUP, *GIFT_BLOCKERS]):
            return texts
        return None

    def _check_event_gifts(self):
        visited = set()
        page = 1
        sidebar = self.box_of_screen(0.078, 0.12, 0.21, 0.925)
        arrow = self.box_of_screen(0.135, 0.925, 0.153, 0.945)
        # 领奖会刷新或重排列表，每帧只操作一个入口。分页可能重叠，限制总操作次数。
        for _ in range(8):
            texts = self._event_page()
            if not texts:
                return
            events = self.find_boxes(texts, match=GIFT_EVENT, boundary=sidebar)
            names = [event.name.casefold() for event in events]
            if len(set(names)) != len(names):
                return
            event = next((box for box in events if box.name.casefold() not in visited), None)
            if event:
                visited.add(event.name.casefold())
                self.click(event, after_sleep=1.2)
                if not self._claim_event_gift(event.name):
                    return
                continue
            if page >= 3 or self.calculate_color_percentage(NOTIFICATION_RED, arrow) < 0.25:
                return
            self.click(arrow, after_sleep=1)
            page += 1

    def _claim_event_gift(self, name):
        texts = self._event_page()
        if not texts:
            return False
        titles = self.find_boxes(texts, match=GIFT_EVENT, boundary=self.box_of_screen(0.5, 0.09, 1, 0.25))
        if len(titles) != 1 or titles[0].name != name:
            return False
        if not (button := self._free_gift_button(texts)):
            return True
        self.click(button, after_sleep=1.5)
        popup = self._event_texts()
        rewards = self.find_boxes(popup, match=REWARD_POPUP)
        if len(rewards) != 1 or self.find_boxes(popup, match=GIFT_BLOCKERS):
            return False
        if not self.find_boxes(rewards, boundary=self.box_of_screen(0.3, 0.15, 0.7, 0.35)):
            return False
        self.back(after_sleep=1)
        return True

    def _free_gift_button(self, texts):
        buttons = self.find_boxes(texts, match=[CLAIM_CARD, FREE_GIFT, GIFT_ACTION])
        if len(buttons) != 1:
            return None
        button = buttons[0]
        # 单次赠礼必须明确免费，普通的“领取”也可能是付费活动的入口。
        if FREE_GIFT.fullmatch(button.name):
            footer = self.find_boxes(texts, boundary=self.box_of_screen(0.74, 0.87, 0.98, 0.96))
            return button if len(footer) == 1 and footer[0] is button else None

        # 签到卡片通常只写“可领取”，需同一行的其他日期状态共同佐证。
        cards = self.box_of_screen(0.5, 0.3, 1, 0.86)
        if not self.find_boxes(buttons, match=CLAIM_CARD, boundary=cards):
            return None
        for state in self.find_boxes(texts, match=CHECK_IN_STATE, boundary=cards):
            same_row = abs(state.center()[1] - button.center()[1]) < button.height
            separate_card = state.x + state.width <= button.x or button.x + button.width <= state.x
            if same_row and separate_card:
                return button
        return None

    def claim_daily(self):
        self.info_set('current task', 'claim daily')
        self.openF2Book('gray_book_quest')
        if not self.find_one('boss_proceed', box=self.box_of_screen(0.803, 0.189, 0.960, 0.312)):
            self.log_info(self.tr('no_boss_proceed, click claim'))
            # Click [Guidebook] in [Terminal] interface
            self.click(0.885, 0.250, after_sleep=2)
        self.log_info(self.tr('claim daily reward via  coordinate'))
        self.click(0.930, 0.882, after_sleep=1)
        self.ensure_main(time_out=10)

    def claim_mail(self):
        self.info_set('current task', 'claim mail')
        try:
            self.back(after_sleep=1.5)
            self._claim_mail_attachments()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f'Skipping mail: {e}')
        self.ensure_main(time_out=20)

    def _claim_mail_attachments(self):
        # 新终端把旧信封位置换成了空心时钟。只接受唯一具有实心白色底边的入口。
        envelopes = []
        for x in (0.573, 0.64):
            base = self.box_of_screen(x - 0.01, 0.962, x + 0.01, 0.972)
            if self.calculate_color_percentage(f_white_color, base) >= 0.65:
                envelopes.append(x)
        if len(envelopes) != 1:
            return
        self.click(envelopes[0], 0.958, after_sleep=1.2)

        # 相邻按钮会删除已读邮件。领取区内的文字必须唯一、完整，且按钮已亮起。
        claim_area = self.box_of_screen(0.03, 0.87, 0.21, 0.96)
        buttons = self.ocr(box=claim_area, threshold=0.8, log=False)
        if len(buttons) != 1 or not MAIL_CLAIM_ALL.fullmatch(buttons[0].name):
            return
        if not self.find_boxes(buttons, boundary=claim_area):
            return
        background = self.box_of_screen(0.07, 0.91, 0.086, 0.925)
        if self.calculate_color_percentage(f_white_color, background) > 0.6:
            self.executor.check_enabled()
            self.click(buttons[0], after_sleep=1.5)


from ok import run_task
from config import config

if __name__ == "__main__":
    run_task(config, task=DailyTask, debug=True)
