import threading
from .config import APP_CONFIG
from .utils import get_logger, StaticSoundThread, TTSPlayThread
from .model import (
    VoskStopMessage,
    QueueProtocol,
    VoskResultMessage,
    VoskMessage,
    VoskState,
    KWSCommandConfig,
    VoskConfig,
    VoskConfigMessage,
)
from .vosk import main as vosk_main
from queue import Queue, Empty
from enum import Enum
from .mqtt import MQTTPublishThread
from .season import current_season, season_label
from pypinyin import lazy_pinyin, Style
from functools import lru_cache
from typing import Sequence
import time

logger = get_logger(__name__)


@lru_cache(maxsize=256)
def get_pinyin(text: str) -> str:
    """将中文文本转换为不带声调的拼音"""
    return ",".join(lazy_pinyin(text, style=Style.NORMAL, strict=False))


class VoskStateMachine:
    """ """

    _state: VoskState
    last_state_change_time: float
    buffer: str
    actions: dict[str, KWSCommandConfig]
    current_command: KWSCommandConfig | None
    kws_config: VoskConfig
    # 状态切换时需要通过输入队列发送配置消息，因此需要传入
    # 可能同时有从状态机线程
    # 这里输入是针对vosk_queue的
    input_queue: QueueProtocol[VoskMessage]

    def __init__(self, input_queue: QueueProtocol[VoskMessage]):
        """
        初始化状态机
        """
        self._state = VoskState.DETECTING
        self.last_state_change_time = time.time()
        # buffer for pinyin text, to match keywords and commands
        self.buffer = ""
        kws_config = APP_CONFIG.model.get("kws", None)
        if kws_config is None:
            raise ValueError("未在配置中找到 'kws' 模型，请检查 config.yml")
        self.kws_config = kws_config
        self.input_queue = input_queue

        self.actions = {}
        for command in APP_CONFIG.command:
            if command.type == "kws":
                for kw in command.keywords:
                    self.actions[kw] = command

        self.current_command = None

    @property
    def state(self):
        return self._state

    @state.setter
    def state(self, new_state: VoskState):
        logger.debug(f"状态切换: {self._state} -> {new_state}")
        self._state = new_state
        self.buffer = ""

        match new_state:
            case VoskState.DETECTING:
                # 切换到检测状态时，更新识别进程的关键词列表
                config_msg = VoskConfigMessage(
                    type="config",
                    keywords=list(self.kws_config.keywords),
                    timeout=None,
                )
            case VoskState.KEYWORD_ACTION:
                # 切换到关键词动作状态时，更新识别进程的关键词列表
                config_msg = VoskConfigMessage(
                    type="config",
                    keywords=list(self.actions.keys()),
                    timeout=self.kws_config.command_timeout,
                )
            case VoskState.CONTINUOUS_RECOGNITION:
                # TODO 目前未明确连续识别行为
                logger.warning("连续识别状态暂时没有实现")
                config_msg = VoskConfigMessage(
                    type="config",
                    keywords=None,  # 连续识别不限制关键词
                    timeout=self.kws_config.command_timeout,
                )
            case _:
                logger.error(f"未知状态: {new_state}")
                return

        # 发送配置更新消息给识别进程
        self.last_state_change_time = time.time()
        self.input_queue.put(config_msg)

    def action(self):
        """ """

        logger.debug(f"当前状态: {self.state}, 缓冲区: {self.buffer}")
        match self.state:
            #
            case VoskState.DETECTING:
                matched_kw = self.check_match(self.kws_config.keywords)
                if matched_kw:
                    logger.info(f"检测到关键词: {matched_kw}")
                    StaticSoundThread(
                        self.kws_config.detect_sound or "assets/detect.wav"
                    ).start()
                    self.state = VoskState.KEYWORD_ACTION
                else:
                    logger.debug(f"未检测到关键词，当前缓冲区: {self.buffer}")

            case VoskState.KEYWORD_ACTION:
                matched_kw = self.check_match(list(self.actions.keys()))
                if matched_kw:
                    logger.info(f"执行关键词动作: {matched_kw}")
                    self.current_command = self.actions.get(matched_kw, None)
                    if self.current_command is None:
                        # Shouldn't reach
                        # 理论上self.check_match保证了matched_kw一定在self.actions中，但这里还是加个保护
                        logger.warning(f"未找到匹配的命令配置: {matched_kw}")
                        return

                    action = self.current_command.action

                    # 季节性限制：春分~秋分为夏季，其余为冬季，见 kws.season
                    allowed_seasons = getattr(action, "seasons", None)
                    if allowed_seasons and current_season() not in allowed_seasons:
                        season = season_label(current_season())
                        logger.info(
                            f"当前为{season}，命令 {matched_kw} 不在允许季节 {allowed_seasons} 内，已拒绝"
                        )
                        TTSPlayThread(
                            *(
                                getattr(action, "season_denied_response", None)
                                or [f"当前为{season}，不支持{matched_kw}。"]
                            )
                        ).start()
                        self.state = VoskState.DETECTING
                        return

                    # sound effects / tts response for matched command
                    if self.current_command.action.sound:
                        StaticSoundThread(self.current_command.action.sound).start()
                    if self.current_command.action.response:
                        TTSPlayThread(*self.current_command.action.response).start()

                    # 执行动作
                    if self.current_command.action.type == "mqtt":
                        MQTTPublishThread(self.current_command.action).start()

                        # 动作执行完毕，回到检测状态
                        self.state = VoskState.DETECTING

                    elif self.current_command.action.type == "change_state":
                        logger.info(
                            f"切换状态到: {self.current_command.action.new_state}"
                        )
                        self.state = self.current_command.action.new_state

                    else:
                        logger.warning(
                            f"未找到匹配的动作或动作类型不支持: {matched_kw}"
                        )

                else:
                    logger.debug(f"未找到匹配的关键词动作: {self.buffer}")

            case VoskState.CONTINUOUS_RECOGNITION:
                # 处理连续识别状态的逻辑
                pass
                logger.warning("连续识别状态未实现，暂时回到检测状态")
                self.state = VoskState.DETECTING

    def rotate_buffer(self, max_size=500):
        """限制缓冲区长度，防止无限增长"""
        if len(self.buffer) > max_size:
            self.buffer = self.buffer[-max_size:]

    def push_result(self, result: VoskResultMessage, rotate_buffer_size=500):
        """将识别结果推送到状态机"""
        if result is not None and result.result.text:
            clean_result = result.result.text.strip().replace(" ", "")
            # 转换为不带声调拼音，增加匹配概率
            clean_result = get_pinyin(clean_result)

            self.buffer += clean_result + ","
            self.rotate_buffer(max_size=rotate_buffer_size)
            self.action()

    def check_match(self, keywords: Sequence[str]):
        """检查缓冲区是否包含指定的关键词"""
        for kw in keywords:
            pinyin_kw = get_pinyin(kw)
            if pinyin_kw in self.buffer:
                return kw
        return None


class VoskThread(threading.Thread):
    output_queue: QueueProtocol[VoskMessage]
    input_queue: QueueProtocol[VoskMessage]

    def __init__(self, output_queue=None, input_queue=None):
        super().__init__()
        if output_queue is None:
            output_queue = Queue(maxsize=100)
        if input_queue is None:
            input_queue = Queue(maxsize=100)

        self.output_queue = output_queue
        self.input_queue = input_queue

    def run(self):
        try:
            vosk_main(
                output_queue=self.output_queue,
                input_queue=self.input_queue,
            )
        except KeyboardInterrupt:
            logger.info("Vosk 线程收到停止信号，正在退出...")
            self.stop()

    def stop(self):
        # 这里可以实现停止线程的逻辑，例如设置一个标志位
        if self.input_queue is not None:
            logger.debug("[主线程] 向vosk调度线程发送停止信号")
            self.input_queue.put(VoskStopMessage(type="stop"))  # 发送停止信号


def main():
    vosk_thread = VoskThread(
        input_queue=Queue(maxsize=100),
        output_queue=Queue(maxsize=100),
    )
    vosk_thread.start()
    logger.info("[主线程] Vosk 识别线程已启动，开始监听音频输入...")
    state_machine = VoskStateMachine(input_queue=vosk_thread.input_queue)
    logger.info("[主线程] 状态机已初始化，等待识别结果...")

    try:
        while True:
            # 这里可以实现主线程的逻辑，例如处理识别结果
            try:
                result = vosk_thread.output_queue.get(block=True, timeout=1)

                if result.type == "result":
                    state_machine.push_result(result)
                elif result.type == "stop":
                    logger.info("[主线程] Vosk 线程已请求停止，正在退出...")
                    break

            except Empty:
                continue

    except KeyboardInterrupt:
        logger.info("[主线程] 收到 Ctrl+C，停止监听...")
    finally:
        vosk_thread.stop()
        vosk_thread.join()


if __name__ == "__main__":
    main()
