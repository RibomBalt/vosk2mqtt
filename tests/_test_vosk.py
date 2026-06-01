import numpy as np
import time
from kws.vosk import VoskRecognizer, get_logger
from kws.config import APP_CONFIG

logger = get_logger(__name__)


def generate_sine_wave(freq=440, duration=0.1, sample_rate=16000):
    """
    生成模拟音频数据（单声道 16bit PCM）。
    实际使用中请用 pyaudio 或其他库获取真实麦克风音频。
    """

    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    waveform = 0.5 * np.sin(2 * np.pi * freq * t)
    return (waveform * 32767).astype(np.int16).tobytes()


def test_generate_sine_wave():
    """测试生成的音频数据是否符合预期"""
    kws_config = APP_CONFIG.model.get("kws", None)
    if kws_config is None:
        raise RuntimeError("未在配置中找到 'kws' 模型，请检查 config.yml")

    sample_rate = kws_config.sample_rate
    logger.info("开始发送模拟音频（持续 3 秒，每 100ms 送一块）...")
    start_time = time.time()
    feed_count = 0
    while time.time() - start_time < 3:
        # 模拟音频输入：440Hz 正弦波（实际应替换为麦克风录音）
        chunk = generate_sine_wave(
            freq=440, duration=0.1, sample_rate=kws_config.sample_rate
        )
        try:
            recognizer.feed(chunk)
            feed_count += 1
        except RuntimeError as e:
            logger.error(f"喂送失败: {e}")
            break
        # 非阻塞检查结果（每 200ms 检查一次）
        if feed_count % 2 == 0:
            result = recognizer.get_result(block=False)
            if result:
                logger.info(f"[主进程] 收到识别结果: {result}")
        time.sleep(0.05)  # 模拟主进程做其他事情
    logger.info(f"\n共送入 {feed_count} 个音频块，耗时 {time.time() - start_time:.2f}s")
    # 停止识别器
    logger.info("停止识别器...")
    recognizer.stop()
