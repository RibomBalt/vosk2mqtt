import logging
from dotenv import load_dotenv
import os
import pyaudio
import wave
import threading
import numpy as np
import noisereduce as nr
import edge_tts
from contextlib import contextmanager
from functools import lru_cache, wraps
from io import BytesIO
from typing import BinaryIO, Sequence, Iterator, Any, Callable, AsyncGenerator
import asyncio
import queue
from pydub import AudioSegment
import shelve
from .config import APP_CONFIG

FileLike = BinaryIO | str

load_dotenv()

# ==========================
# Logger setup
# ==========================


def get_logger(name: str) -> logging.Logger:
    """
    Get a logger instance with the specified name.

    Args:
        name (str): The name of the logger.

    Returns:
        logging.Logger: The logger instance.
    """
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

    logger = logging.getLogger(name)
    if not logger.handlers:
        # Configure the logger if it hasn't been configured yet
        handler = logging.StreamHandler()
        formatter = logging.Formatter("%(asctime)s|%(name)s|%(levelname)s::%(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.setLevel(getattr(logging, LOG_LEVEL))
    return logger


logger = get_logger(__name__)

# =========================
# asyncio to thread utilities
# =========================


class AsyncToSyncIterator[T]:
    """
    将异步生成器包装为同步迭代器（普通生成器）。
    用法:
        sync_iter = AsyncToSyncIterator(async_gen_func, *args, **kwargs)
        for item in sync_iter:
            process(item)
    """

    _sentinel = object()  # 用于标记结束

    def __init__(
        self, async_gen_func: Callable[..., AsyncGenerator[T, None]], *args, **kwargs
    ):
        self._queue: queue.Queue[T] = queue.Queue()  # 无界队列，避免 put 阻塞
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run_loop,
            args=(async_gen_func, args, kwargs),
            daemon=True,  # 主线程退出时自动结束（但可能丢失资源，建议显式 close）
        )
        self._thread.start()

    def _run_loop(self, func, args, kwargs):
        """在独立线程中运行事件循环，消费异步生成器"""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._iterate(func, args, kwargs))
        finally:
            loop.close()

    async def _iterate(self, func, args, kwargs):
        """核心：迭代异步生成器，将结果放入队列"""
        try:
            async_gen = func(*args, **kwargs)
            try:
                async for item in async_gen:
                    if self._stop_event.is_set():
                        # 收到停止信号，优雅关闭异步生成器
                        await async_gen.aclose()
                        break
                    self._queue.put(item)
            except Exception as e:
                # 将异常放入队列，让主线程抛出
                self._queue.put(e)
        finally:
            # 无论正常结束、异常还是被停止，最后都放入哨兵
            self._queue.put(self._sentinel)

    def __iter__(self) -> Iterator[T]:
        return self

    def __next__(self) -> T:
        item = self._queue.get()
        if item is self._sentinel:
            raise StopIteration
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        """显式停止异步生成器，并释放线程资源"""
        self._stop_event.set()
        # 线程收到事件后会放入哨兵，并结束；不需要 join，因为 daemon 线程会在主线程退出时自动消亡
        # 但如果你希望立即停止，可以等待线程结束（这里不阻塞，避免死锁）

    def __del__(self):
        self.close()


DB_CACHE_PATH = APP_CONFIG.shelve_cache
os.makedirs(os.path.dirname(DB_CACHE_PATH), exist_ok=True)


def file_cache(db_path=DB_CACHE_PATH):
    """最简单的文件缓存装饰器，替代 lru_cache"""

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            key = str((args, frozenset(kwargs.items())))
            with shelve.open(db_path) as cache:
                if key in cache:
                    return cache[key]
                result = func(*args, **kwargs)
                cache[key] = result
                return result

        return wrapper

    return decorator


# ======================================
# Audio processing utilities
# ======================================


def find_audio_device_index(
    pyaudio_instance: pyaudio.PyAudio, target_name: str
) -> int | None:
    """查找指定名称的音频输入设备索引"""
    for i in range(pyaudio_instance.get_device_count()):
        device_info = pyaudio_instance.get_device_info_by_index(i)
        if (
            target_name in device_info.get("name", "")
            and device_info.get("maxInputChannels", 0) > 0
        ):
            return i
    return None


@contextmanager
def sound_output_stream(wf: wave.Wave_read, CHUNK=1024):
    """上下文管理器，简化音频输出流的创建和清理"""
    pyaudio_instance = pyaudio.PyAudio()
    pulse_index = find_audio_device_index(pyaudio_instance, "pulse")
    if pulse_index is None:
        logger.warning("[vosk调度线程] 未找到包含 'pulse' 的音频输入设备，使用默认设备")
    stream = pyaudio_instance.open(
        format=pyaudio_instance.get_format_from_width(wf.getsampwidth()),
        channels=wf.getnchannels(),
        rate=wf.getframerate(),
        output=True,
        output_device_index=pulse_index,  # None 会使用默认设备
    )
    try:
        yield stream
    finally:
        stream.stop_stream()
        stream.close()
        pyaudio_instance.terminate()


# # TODO allow interrupt
# # TODO make this a method
# def play_sound(sound_path: FileLike, CHUNK=1024):


@file_cache(db_path=DB_CACHE_PATH)
def tts(text: str) -> bytes:
    """使用edge-tts将文本转换为语音并返回音频数据"""
    communicate = edge_tts.Communicate(text, "zh-CN-XiaoxiaoNeural")
    audio_data = b""
    for chunk in AsyncToSyncIterator(communicate.stream):
        if chunk["type"] == "audio":
            audio_data += chunk["data"]
    logger.debug(
        f"audio_data: {audio_data.hex(' ')[:100]}... (total {len(audio_data)} bytes)"
    )
    return audio_data


class PlaySoundThread(threading.Thread):
    sound: FileLike
    format: str
    stop_event: threading.Event

    def __init__(self, format: str = "wav"):
        super().__init__()
        self.stop_event = threading.Event()
        self.format = format

    def run(self):
        self.play_sound()

    def play_sound(self, CHUNK=1024):
        audio = AudioSegment.from_file(self.sound, format=self.format)
        # play(audio)

        wave_data = audio.export(format="wav").read()
        wf = wave.open(BytesIO(wave_data), "rb")

        # Play the sound by writing the audio data to the stream chunk by chunk
        with sound_output_stream(wf, CHUNK) as stream:
            data = wf.readframes(CHUNK)
            while len(data) > 0 and not self.stop_event.is_set():
                stream.write(data)
                data = wf.readframes(CHUNK)


class StaticSoundThread(PlaySoundThread):
    def __init__(self, sound_path: str):
        super().__init__()
        self.sound = sound_path


class TTSPlayThread(PlaySoundThread):
    text: list[str]

    def __init__(self, *args: Sequence[str]):
        super().__init__(format="mp3")
        self.text = list(args)

    def run(self):
        # TODO better pipeline for multiple texts
        for text in self.text:
            self.sound = BytesIO(tts(text))
            self.play_sound()


def calculate_dB(audio_data: bytes) -> float:
    """计算音频数据的分贝值"""
    if len(audio_data) == 0:
        return -np.inf  # 无声音时返回负无穷

    # 将字节数据转换为整数列表
    audio_samples = np.frombuffer(audio_data, dtype=np.int16)
    # 计算均方根（RMS）值
    rms = np.sqrt(np.mean(audio_samples.astype(np.float32) ** 2)).item()
    db = 20 * np.log10(rms) if rms > 0 else -np.inf
    return db


def get_noise_sample(audio_int16: bytes):
    noise_sample = (
        np.frombuffer(audio_int16, dtype=np.int16).astype(np.float32) / 32768.0
    )
    return noise_sample


def reduce_noise(audio_int16: bytes, noise_sample: np.ndarray, rate=16000):
    audio_data = np.frombuffer(audio_int16, dtype=np.int16).astype(np.float32) / 32768.0
    reduced_noise = nr.reduce_noise(
        y=audio_data, sr=rate, y_noise=noise_sample, prop_decrease=0.8, stationary=True
    )
    reduced_noise_int16 = (reduced_noise * 32768).astype(np.int16)
    return reduced_noise_int16.tobytes()


# ======================================
