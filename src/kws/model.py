from pydantic import BaseModel
from typing import Literal, Protocol, TypeVar
import multiprocessing as mp
from enum import Enum


# ======================================
# 配置文件结构定义
# ======================================
class VoskConfig(BaseModel):
    type: Literal["vosk"] = "vosk"
    model_dir: str
    name: str
    keywords: list[str]
    sample_rate: int = 16000
    device: int | str = 0
    detect_sound: str = "assets/detect.wav"  # 检测到关键词时播放的提示音文件路径
    command_timeout: float = 10.0  # 在关键词动作状态下等待命令的最长时间，单位为秒
    timeout_sound: str = "assets/detach.wav"  # 命令超


class Season(str, Enum):
    """北半球季节，以春分/秋分为界，见 kws.season"""

    WINTER = "winter"  # 秋分 ~ 次年春分
    SUMMER = "summer"  # 春分 ~ 秋分


class MQTTActionConfig(BaseModel):
    type: Literal["mqtt"] = "mqtt"
    topic: str
    payload: str
    response: list[str] | None = (
        None  # 可选的响应文本列表，识别到关键词后会通过 TTS 播报
    )
    sound: str | None = None  # 可选的提示音文件路径，识别到关键词后会播放
    seasons: list[Season] | None = (
        None  # 允许执行的季节；None 表示不限季节
    )
    season_denied_response: list[str] | None = (
        None  # 季节不符时通过 TTS 播报的提示，缺省为「当前为X季，不支持命令词。」
    )


class VoskState(str, Enum):
    """状态机较简单，暂时不上设计模式
    首先是检测关键词。然后必然进入关键词动作状态。根据动作选择特定分支，可能回到检测关键词状态，或者进入连续识别状态。连续识别状态结束后，回到检测关键词状态。
    """

    DETECTING = "detecting"
    KEYWORD_ACTION = "keyword_action"
    CONTINUOUS_RECOGNITION = "continuous_recognition"


class ChangeStateActionConfig(BaseModel):
    type: Literal["change_state"] = "change_state"
    new_state: VoskState
    response: list[str] | None = (
        None  # 可选的响应文本列表，识别到关键词后会通过 TTS 播报
    )
    sound: str | None = None  # 可选的提示音文件路径，识别到关键词后会播放
    # 这个动作不执行任何操作，主要用于测试和占位


ActionConfig = (
    MQTTActionConfig | ChangeStateActionConfig
)  # 目前仅支持 MQTT 和 Dummy 动作，后续可扩展


class KWSCommandConfig(BaseModel):
    type: Literal["kws"] = "kws"
    keywords: list[str]
    action: ActionConfig


class MQTTConfig(BaseModel):
    host: str = "mqtt://localhost"
    port: int = 1883
    username: str | None = None
    password: str | None = None


class AppConfig(BaseModel):
    model: dict[str, VoskConfig]
    command: list[KWSCommandConfig]
    mqtt: MQTTConfig
    shelve_cache: str


# ======================================
# Vosk: Message between main process and recognition process
# ======================================


class VoskAudioMessage(BaseModel):
    type: Literal["audio"] = "audio"
    data: bytes


class _VoskOneWordResult(BaseModel):
    # {'result': [{'conf': 0.635473, 'end': 38.43, 'start': 38.128286, 'word': '小'}, {'conf': 0.418369, 'end': 38.871174, 'start': 38.7, 'word': '小'}, {'conf': 0.232027, 'end': 39.296891, 'start': 38.871174, 'word': '小胖'}], 'text': '小 小 小胖'}
    conf: float
    end: float
    start: float
    word: str


class VoskResult(BaseModel):
    # {'result': [{'conf': 0.389242, 'end': 52.5, 'start': 44.64, 'word': '呢'}], 'text': '呢'}
    result: list[_VoskOneWordResult] | None = None
    text: str


class VoskResultMessage(BaseModel):
    type: Literal["result"]
    result: VoskResult


class VoskConfigMessage(BaseModel):
    type: Literal["config"] = "config"
    # If keywords, then do keyword spotting, otherwise do continuous recognition
    keywords: list[str] | None = None
    # if timeout is None, then wait indefinitely for a result, otherwise wait for the specified time in seconds, and response
    timeout: float | None = None


class VoskStopMessage(BaseModel):
    type: Literal["stop"] = "stop"


VoskMessage = VoskAudioMessage | VoskResultMessage | VoskConfigMessage | VoskStopMessage


class QueueProtocol[T](Protocol):
    def put(self, item: T, block=True, timeout=None) -> None: ...

    def get(self, block=True, timeout=None) -> T: ...


class MPQueue(QueueProtocol[VoskMessage]):
    def __init__(self, maxsize=0):
        self.queue = mp.Queue(maxsize=maxsize)

    def put(self, item: VoskMessage, block=True, timeout=None) -> None:
        self.queue.put(item, block=block, timeout=timeout)

    def get(self, block=True, timeout=None) -> VoskMessage:
        return self.queue.get(block=block, timeout=timeout)
