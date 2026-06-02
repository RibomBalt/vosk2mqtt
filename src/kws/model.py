from pydantic import BaseModel
from typing import Literal, Protocol, TypeVar
import multiprocessing as mp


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


class MQTTActionConfig(BaseModel):
    type: Literal["mqtt"] = "mqtt"
    topic: str
    payload: str
    response: list[str] | None = (
        None  # 可选的响应文本列表，识别到关键词后会通过 TTS 播报
    )


ActionConfig = MQTTActionConfig  # 目前仅支持 MQTT 动作，后续可扩展


class KWSCommandConfig(BaseModel):
    type: Literal["kws"] = "kws"
    keywords: list[str]
    action: MQTTActionConfig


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
