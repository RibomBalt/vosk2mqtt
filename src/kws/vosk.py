from .utils import get_logger
from .config import APP_CONFIG
from .model import (
    VoskMessage,
    VoskResultMessage,
    VoskConfigMessage,
    VoskStopMessage,
    VoskAudioMessage,
    VoskResult,
    QueueProtocol,
)
import vosk
import multiprocessing as mp
import time
import random
import sys
import json
import numpy as np
from pathlib import Path
import pyaudio
from typing import Protocol

logger = get_logger(__name__)


# ========== 识别子进程函数 ==========
def recognizer_worker(
    audio_queue: QueueProtocol[VoskAudioMessage],
    result_queue: QueueProtocol[VoskResultMessage],
    model_path: str,
    sample_rate: int = 16000,
):
    """
    运行在独立进程中，负责加载模型并持续识别音频。
    audio_queue: 接收主进程发来的音频数据（bytes）
    result_queue: 返回识别结果（连续文本）
    """
    try:
        model = vosk.Model(model_path)
        rec = vosk.KaldiRecognizer(model, sample_rate)
        rec.SetWords(True)  # 可选：获取带时间戳的单词级结果
    except Exception as e:
        result_queue.put({"error": f"模型加载失败: {e}"})
        return
    logger.info(f"[识别进程] 已启动，模型: {model_path}")

    try:
        while True:
            msg: VoskMessage = audio_queue.get()  # 阻塞等待音频数据
            match msg.type:
                case "stop":
                    # 收到终止信号
                    logger.info("[识别进程] 收到终止信号，退出")
                    break
                case "audio":
                    data = msg.data
                    if data is None:
                        logger.warning("[识别进程] 收到空音频数据，跳过")
                        continue
                    # Vosk 识别：每次输入一个音频块
                    if rec.AcceptWaveform(data):
                        # 完整的一句话识别结束
                        result = rec.Result()  # JSON 字符串
                        result_queue.put(
                            VoskResultMessage(
                                type="result",
                                result=VoskResult.model_validate_json(result),
                            )
                        )
                    else:
                        # 部分（中间）结果，如需要实时显示可推送
                        partial = rec.PartialResult()
                        # 可选：如果不关心中间结果，可注释掉下行
                        # result_queue.put(partial)
                case "config":
                    # 收到配置更新消息（可选扩展）
                    pass
                case _:
                    logger.warning(f"[识别进程] 收到未知消息类型: {msg.type}")
                    continue

    except KeyboardInterrupt:
        logger.info("[识别进程] 收到 KeyboardInterrupt，退出")
    finally:
        logger.info("[识别进程] 清理资源，退出")
        # 退出前输出最终残留结果
        final = rec.FinalResult()
        if final != '{"text": ""}':
            result_queue.put(
                VoskResultMessage(
                    type="result", result=VoskResult.model_validate_json(final)
                )
            )
        logger.info("[识别进程] 已退出")


# ========== 主进程中的管理类 ==========
class VoskRecognizer:
    """
    封装了多进程识别，主进程只需调用 feed() 送入音频，
    用 get_result() 非阻塞获取结果。
    """

    def __init__(self, model_path, sample_rate=16000):
        self.audio_queue = mp.Queue(maxsize=100)  # 限制队列大小防止内存暴涨
        self.result_queue = mp.Queue(maxsize=100)
        self.process = mp.Process(
            target=recognizer_worker,
            args=(self.audio_queue, self.result_queue, model_path, sample_rate),
            daemon=True,  # 主进程退出时子进程自动结束
        )
        self.process.start()

    def feed(self, audio_data: bytes):
        """主进程调用：送入音频块（非阻塞）"""
        if not self.process.is_alive():
            raise RuntimeError("识别进程已终止")
        self.audio_queue.put(
            VoskAudioMessage(type="audio", data=audio_data), timeout=1
        )  # timeout 防止队列满时永久阻塞

    def get_result(self, block=False, timeout=0.1):
        """
        非阻塞获取一个识别结果。
        返回解析后的 dict 或 None（当前无结果）。
        若 block=True，会阻塞等待直到有结果或超时。
        """
        try:
            raw: VoskMessage = self.result_queue.get(block=block, timeout=timeout)
        except mp.queues.Empty:
            return None

        if raw.type == "result":
            return raw.result
        else:
            logger.warning("[主进程] 获取到未知类型消息: {raw.type}")
            return None

    def stop(self, join_timeout=5):
        """安全停止识别进程"""
        if self.process.is_alive():
            try:
                self.audio_queue.put(
                    VoskStopMessage(type="stop"), timeout=2
                )  # 发送终止信号
            except mp.queues.Full:
                pass
            self.process.join(timeout=join_timeout)
            if self.process.is_alive():
                logger.warning("[主进程] 子进程未响应，强制终止")
                self.process.terminate()
                self.process.join()

    @property
    def is_running(self):
        return self.process.is_alive()


# ========== 使用示例 ==========


def main(
    use_audio_bytes: bytes | None = None,
    output_queue: QueueProtocol[VoskResultMessage] | None = None,
    input_queue: QueueProtocol[VoskMessage] | None = None,
):
    """
    use_audio_bytes: 可选，传入 bytes 音频数据（16bit PCM），用于测试。
    若为 None，则按配置文件捕获麦克风音频
    """
    # 请将下面的路径替换为你自己的 vosk 模型路径
    kws_config = APP_CONFIG.model.get("kws", None)  # 中文小模型
    if kws_config is None:
        logger.error("未在配置中找到 'kws' 模型，请检查 config.yml")
        return
    MODEL_PATH = (Path(kws_config.model_dir) / Path(kws_config.name)).as_posix()

    logger.info("初始化异步 Vosk 识别器...")
    recognizer = VoskRecognizer(MODEL_PATH, sample_rate=kws_config.sample_rate)

    if use_audio_bytes is not None:
        # 测试模式：直接送入传入的音频数据
        logger.info("使用传入的音频数据进行测试...")
        recognizer.feed(use_audio_bytes)
        time.sleep(0.5)  # 等待识别结果
        result = recognizer.get_result(block=True, timeout=2)
        logger.info(f"[测试结果] {result}")
        if output_queue is not None:
            output_queue.put(result)
        recognizer.stop()
        return

    pyaudio_instance = pyaudio.PyAudio()
    audio_stream = pyaudio_instance.open(
        format=pyaudio.paInt16,
        channels=1,
        rate=kws_config.sample_rate,
        input=True,
        frames_per_buffer=8000,
    )
    logger.info("开始监听麦克风音频，按 Ctrl+C 停止...")
    try:
        while True:
            if input_queue is not None:
                # 检查是否有停止信号
                try:
                    msg: VoskMessage = input_queue.get(block=False)
                    if msg.type == "stop":
                        logger.info("[主进程] 收到停止信号，退出监听")
                        break
                except mp.queues.Empty:
                    pass
            data = audio_stream.read(4000, exception_on_overflow=False)
            if len(data) == 0:
                continue
            recognizer.feed(data)
            # 非阻塞获取结果
            result = recognizer.get_result(block=False)
            if result is not None:
                logger.debug(f"[识别结果] {result}")
                if output_queue is not None:
                    output_queue.put(result)
    except KeyboardInterrupt:
        logger.info("收到 Ctrl+C，停止监听...")
    finally:
        audio_stream.stop_stream()
        audio_stream.close()
        pyaudio_instance.terminate()
        recognizer.stop()

    # 查看是否有残留结果
    while True:
        result = recognizer.get_result(block=False)
        if result is None:
            break
        logger.debug(f"[残留结果] {result}")
        if output_queue is not None:
            output_queue.put(result)
    logger.info("主进程结束。")


if __name__ == "__main__":
    # 重要：在 Windows 上必须放在 if __name__ == "__main__" 下
    if sys.platform == "win32" or sys.platform == "darwin":
        mp.set_start_method("spawn")  # Windows 及 macOS 建议 spawn
    else:
        mp.set_start_method("fork")  # Linux 可用 fork（更高效）
    main()
