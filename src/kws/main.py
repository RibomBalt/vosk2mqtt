import threading
from .config import APP_CONFIG
from .utils import get_logger, PlaySoundThread
from .model import (
    VoskStopMessage,
    QueueProtocol,
    VoskResultMessage,
    VoskMessage,
    KWSCommandConfig,
)
from .vosk import main as vosk_main
from queue import Queue, Empty
from enum import Enum
from .mqtt import MQTTPublishThread
from pypinyin import lazy_pinyin, Style
from functools import lru_cache

logger = get_logger(__name__)


@lru_cache(maxsize=256)
def get_pinyin(text: str) -> str:
    """将中文文本转换为不带声调的拼音"""
    return ",".join(lazy_pinyin(text, style=Style.NORMAL, strict=False))


class VoskState(int, Enum):
    """状态机较简单，暂时不上设计模式
    首先是检测关键词。然后必然进入关键词动作状态。根据动作选择特定分支，可能回到检测关键词状态，或者进入连续识别状态。连续识别状态结束后，回到检测关键词状态。
    """

    DETECTING = 1
    KEYWORD_ACTION = 2
    CONTINUOUS_RECOGNITION = 3


class VoskStateMachine:
    state: VoskState
    buffer: str
    detecting_keywords: list[str]
    actions: dict[str, KWSCommandConfig]
    current_action: KWSCommandConfig | None

    def __init__(self):
        self.state = VoskState.DETECTING
        # buffer for pinyin text, to match keywords and commands
        self.buffer = ""

        self.detecting_keywords = APP_CONFIG.model.get("kws", {}).keywords or []
        if not self.detecting_keywords:
            logger.warning("未配置关键词列表，使用默认关键词“小派小派、你好小派")
            self.detecting_keywords = ["小派小派", "你好小派"]

        self.actions = {}
        for command in APP_CONFIG.command:
            if command.type == "kws":
                for kw in command.keywords:
                    self.actions[kw] = command

        self.current_action = None

    def action(self):
        """ """

        logger.debug(f"当前状态: {self.state}, 缓冲区: {self.buffer}")
        match self.state:
            #
            case VoskState.DETECTING:
                matched_kw = self.check_match(self.detecting_keywords)
                if matched_kw:
                    logger.info(f"检测到关键词: {matched_kw}")
                    PlaySoundThread(
                        APP_CONFIG.model.get("kws", {}).detect_sound
                        or "assets/detect.wav"
                    ).start()
                    self.state = VoskState.KEYWORD_ACTION
                    self.buffer = ""  # 清空缓冲区，准备执行动作
                else:
                    logger.debug(f"未检测到关键词，当前缓冲区: {self.buffer}")

            case VoskState.KEYWORD_ACTION:
                matched_kw = self.check_match(self.actions.keys())
                if matched_kw:
                    logger.info(f"执行关键词动作: {matched_kw}")
                    self.current_action = self.actions.get(matched_kw, None)
                    if self.current_action is not None:
                        # 执行动作
                        mqtt_thread = MQTTPublishThread(self.current_action.action)
                        mqtt_thread.start()
                        # 动作执行完毕，回到检测状态
                        self.state = VoskState.DETECTING
                        self.buffer = ""  # 清空缓冲区，准备下一次检测
                else:
                    logger.debug(f"未找到匹配的关键词动作: {self.buffer}")

            case VoskState.CONTINUOUS_RECOGNITION:
                # 处理连续识别状态的逻辑
                pass
                logger.warning("连续识别状态未实现，暂时回到检测状态")
                self.state = VoskState.DETECTING
                self.buffer = ""  # 清空缓冲区，准备下一次检测

    def rotate_buffer(self, max_size=500):
        """限制缓冲区长度，防止无限增长"""
        if len(self.buffer) > max_size:
            self.buffer = self.buffer[-max_size:]

    def push_result(self, result: VoskResultMessage, rotate_buffer_size=500):
        """将识别结果推送到状态机"""
        if result is not None and result.text:
            clean_result = result.text.strip().replace(" ", "")
            # 转换为不带声调拼音，增加匹配概率
            clean_result = get_pinyin(clean_result)

            self.buffer += clean_result + ","
            self.rotate_buffer(max_size=rotate_buffer_size)
            self.action()

    def check_match(self, keywords: list[str]):
        """检查缓冲区是否包含指定的关键词"""
        for kw in keywords:
            pinyin_kw = get_pinyin(kw)
            if pinyin_kw in self.buffer:
                return kw
        return None


class VoskThread(threading.Thread):
    output_queue: QueueProtocol[VoskResultMessage] | None
    input_queue: QueueProtocol[VoskMessage] | None

    def __init__(self, output_queue=None, input_queue=None):
        super().__init__()
        self.output_queue = output_queue
        self.input_queue = input_queue
        self.state = VoskState.DETECTING

    def run(self):
        vosk_main(
            output_queue=self.output_queue,
            input_queue=self.input_queue,
        )

    def stop(self):
        # 这里可以实现停止线程的逻辑，例如设置一个标志位
        if self.input_queue is not None:
            self.input_queue.put(VoskStopMessage(type="stop"))  # 发送停止信号


def main():
    vosk_thread = VoskThread(
        input_queue=Queue(maxsize=100),
        output_queue=Queue(maxsize=100),
    )
    vosk_thread.start()
    logger.info("Vosk 识别线程已启动，开始监听音频输入...")
    state_machine = VoskStateMachine()
    logger.info("Vosk 状态机已启动，开始处理识别结果...")

    try:
        while True:
            # 这里可以实现主线程的逻辑，例如处理识别结果
            try:
                result = vosk_thread.output_queue.get(block=True, timeout=1)
                state_machine.push_result(result)
            except Empty:
                continue

    except KeyboardInterrupt:
        logger.info("收到 Ctrl+C，停止监听...")
    finally:
        vosk_thread.stop()
        vosk_thread.join()


if __name__ == "__main__":
    main()
