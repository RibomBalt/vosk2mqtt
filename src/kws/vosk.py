from .utils import (
    get_logger,
    calculate_dB,
    get_noise_sample,
    reduce_noise,
    find_audio_device_index,
)
from .config import APP_CONFIG
from .model import (
    VoskMessage,
    VoskResultMessage,
    VoskConfigMessage,
    VoskStopMessage,
    VoskAudioMessage,
    VoskResult,
    QueueProtocol,
    MPQueue,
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
from typing import Protocol, Sequence
from .mqtt import debug_push_mic_db
import logging
import queue


logger = get_logger(__name__)


def keyword_to_grammar(keyword: str) -> str:
    ""
    return " ".join(
        list(keyword)
    )  # 将关键词拆分成单个字符，并用空格连接，形成 Vosk 语法格式


def keywords_to_grammar(keywords: Sequence[str]) -> str:
    result = list(keyword_to_grammar(kw) for kw in keywords) + [
        "[unk]"
    ]  # 添加 [unk] 以允许识别其他非关键词的输入
    return json.dumps(result, ensure_ascii=False)  # Vosk 语法需要 JSON 格式的字符串列表


# ========== 识别子进程函数 ==========
def recognizer_worker(
    audio_queue: QueueProtocol[VoskMessage],
    result_queue: QueueProtocol[VoskMessage],
    model_path: str,
    sample_rate: int = 16000,
    detecting_keywords: Sequence[str] | None = None,
):
    """
    运行在独立进程中，负责加载模型并持续识别音频。
    audio_queue: 接收主进程发来的音频数据（bytes）
    result_queue: 返回识别结果（连续文本）
    detecting_keywords: 需要检测的关键词列表
    """
    if detecting_keywords is None:
        logger.warning("[识别进程] 未指定 detecting_keywords，默认")
        detecting_keywords = ["小派", "树莓派"]

    try:
        model = vosk.Model(model_path)
        rec = vosk.KaldiRecognizer(
            model, sample_rate, keywords_to_grammar(detecting_keywords)
        )
        rec.SetWords(True)  # 可选：获取带时间戳的单词级结果
    except Exception as e:
        # TODO 发送报错消息？
        result_queue.put(VoskStopMessage(type="stop"))  # 发送终止信号
        logger.error(f"[识别进程] 初始化失败: {e}")
        return
    logger.info(
        f"[识别进程] 已启动，模型: {model_path}; 关键词列表：{detecting_keywords}"
    )

    try:
        noise_buffer = bytearray()
        # TODO write this into config
        MAX_NOISE_BUFFER_SIZE = sample_rate * 2 * 5  # 5秒的单声道16bit音频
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

                    if len(noise_buffer) > 0:
                        # 进行降噪处理
                        data = reduce_noise(
                            data, get_noise_sample(noise_buffer), rate=sample_rate
                        )
                    # Vosk 识别：每次输入一个音频块
                    if rec.AcceptWaveform(data):
                        # 完整的一句话识别结束
                        result = VoskResultMessage(
                            type="result",
                            result=VoskResult.model_validate_json(rec.Result()),
                        )
                        if result.result.text:
                            result_queue.put(result)
                        else:
                            # TODO noise sample buffer not always required
                            noise_buffer.extend(data)
                            if len(noise_buffer) > MAX_NOISE_BUFFER_SIZE:
                                noise_buffer = noise_buffer[-MAX_NOISE_BUFFER_SIZE:]
                    else:
                        # 部分（中间）结果，如需要实时显示可推送
                        partial = rec.PartialResult()
                        # 可选：如果不关心中间结果，可注释掉下行
                        # result_queue.put(partial)
                case "config":
                    # 收到配置更新消息（可选扩展）
                    if msg.keywords is not None:
                        logger.info(f"[识别进程] 更新关键词列表: {msg.keywords}")

                        # NOTE: ERROR (VoskAPI:SetGrm():recognizer.cc:235) Can't add speaker model to already running recognizer
                        # rec.SetGrammar(keywords_to_grammar(msg.keywords))
                        del rec
                        rec = vosk.KaldiRecognizer(
                            model, sample_rate, keywords_to_grammar(msg.keywords)
                        )  # 重新创建识别器以更新语法
                        rec.SetWords(True)

                    if msg.timeout is not None:
                        logger.info(f"[识别进程] 更新超时时间: {msg.timeout}秒")
                        # TODO 实现超时机制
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

    # 外部输入队列，可能是音频数据、配置信息、停止信号
    audio_queue: QueueProtocol[VoskMessage]
    # 结果传输队列，结果信息、停止信号（如内部发生错误）
    result_queue: QueueProtocol[VoskMessage]

    def __init__(self, model_path, sample_rate=16000):
        self.audio_queue = MPQueue(maxsize=100)  # 限制队列大小防止内存暴涨
        self.result_queue = MPQueue(maxsize=100)
        kws_config = APP_CONFIG.model.get("kws", None)
        if kws_config is None:
            raise ValueError("未在配置中找到 'kws' 模型，请检查 config.yml")
        self.process = mp.Process(
            target=recognizer_worker,
            args=(
                self.audio_queue,
                self.result_queue,
                model_path,
                sample_rate,
                kws_config.keywords,
            ),
            daemon=True,  # 主进程退出时子进程自动结束
        )
        self.process.start()

    def feed(self, audio_data: bytes):
        """主进程调用：送入音频块（非阻塞）"""
        if not self.process.is_alive():
            logger.warning("[主进程] feed: 识别进程已终止")
            return
        # 计算音频分贝值并记录（可选）
        audio_dB = calculate_dB(audio_data)
        # logger.debug(f"[音频分贝] {audio_dB:.2f} dB")
        if logger.level <= logging.DEBUG:
            debug_push_mic_db(audio_dB)
        # 非阻塞送入音频数据，若队列满则丢弃当前块并记录警告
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
        except queue.Empty:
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
            except queue.Full:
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
    output_queue: QueueProtocol[VoskMessage] | None = None,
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

    logger.info("[vosk调度线程] 初始化异步 Vosk 识别器...")
    recognizer = VoskRecognizer(MODEL_PATH, sample_rate=kws_config.sample_rate)

    if use_audio_bytes is not None:
        # 测试模式：直接送入传入的音频数据
        logger.info("[vosk调度线程] 使用传入的音频数据进行测试...")
        recognizer.feed(use_audio_bytes)
        time.sleep(0.5)  # 等待识别结果
        result = recognizer.get_result(block=True, timeout=2)
        logger.info(f"[测试结果] {result}")
        if output_queue is not None and result is not None:
            output_queue.put(VoskResultMessage(type="result", result=result))
        recognizer.stop()
        return

    pyaudio_instance = pyaudio.PyAudio()
    pulse_index = find_audio_device_index(pyaudio_instance, "pulse")
    if pulse_index is None:
        logger.warning("[vosk调度线程] 未找到包含 'pulse' 的音频输入设备，使用默认设备")

    audio_stream = pyaudio_instance.open(
        format=pyaudio.paInt16,
        channels=1,
        rate=kws_config.sample_rate,
        input=True,
        frames_per_buffer=8000,
        input_device_index=pulse_index,  # None 会使用默认设备
    )
    logger.info("[vosk调度线程] 开始监听麦克风音频，按 Ctrl+C 停止...")
    try:
        config_timeout: float | None = None
        while True:
            if config_timeout is not None and time.time() > config_timeout:
                logger.debug("[vosk调度线程] 配置超时，返回空值指令")
                if output_queue is not None:
                    output_queue.put(
                        VoskResultMessage(
                            type="result", result=VoskResult(text="%%恢复待机模式%%")
                        )
                    )
                config_timeout = None

            if input_queue is not None:
                # 检查是否有停止信号
                try:
                    msg = input_queue.get(block=False)

                    if msg.type == "stop":
                        logger.info("[vosk调度线程] 收到停止信号，退出监听")
                        recognizer.stop()
                        break
                    elif msg.type == "config":
                        recognizer.audio_queue.put(msg)  # 转发给识别进程
                        if msg.timeout is not None:
                            config_timeout = time.time() + msg.timeout
                        else:
                            config_timeout = None
                except queue.Empty:
                    pass

            # read from audio stream buffer
            # TODO timeout参数可能是在这里设置的
            data = audio_stream.read(4000, exception_on_overflow=False)
            if len(data) == 0:
                continue

            recognizer.feed(data)
            # 非阻塞获取结果
            result = recognizer.get_result(block=False)
            if result is not None:
                logger.debug(f"[识别结果] {result}")
                if output_queue is not None:
                    output_queue.put(VoskResultMessage(type="result", result=result))
    except KeyboardInterrupt:
        logger.info("[vosk调度线程] 收到 Ctrl+C，停止监听...")
    finally:
        audio_stream.stop_stream()
        audio_stream.close()
        pyaudio_instance.terminate()
        logger.debug("[vosk调度线程] PyAudio 资源已清理")
        recognizer.stop()

    # 查看是否有残留结果
    while True:
        result = recognizer.get_result(block=False)
        if result is None:
            break
        logger.debug(f"[残留结果] {result}")
        if output_queue is not None and result is not None:
            output_queue.put(VoskResultMessage(type="result", result=result))
    logger.info("主进程结束。")


if __name__ == "__main__":
    # 重要：在 Windows 上必须放在 if __name__ == "__main__" 下
    if sys.platform == "win32" or sys.platform == "darwin":
        mp.set_start_method("spawn")  # Windows 及 macOS 建议 spawn
    else:
        mp.set_start_method("fork")  # Linux 可用 fork（更高效）
    main()
