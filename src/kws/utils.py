import logging
from dotenv import load_dotenv
import os
import pyaudio
import wave
import threading
import numpy as np
import noisereduce as nr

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

# ======================================
# Audio processing utilities
# ======================================

def play_sound(sound_path: str, CHUNK=1024):
    wf = wave.open(sound_path, "rb")

    pyaudio_instance = pyaudio.PyAudio()
    stream = pyaudio_instance.open(
        format=pyaudio_instance.get_format_from_width(wf.getsampwidth()),
        channels=wf.getnchannels(),
        rate=wf.getframerate(),
        output=True,
    )
    data = wf.readframes(CHUNK)

    # Play the sound by writing the audio data to the stream chunk by chunk
    while len(data) > 0:
        stream.write(data)
        data = wf.readframes(CHUNK)

    # Clean up and close the streams
    stream.stop_stream()
    stream.close()
    pyaudio_instance.terminate()


class PlaySoundThread(threading.Thread):
    def __init__(self, sound_path: str):
        super().__init__()
        self.sound_path = sound_path

    def run(self):
        play_sound(self.sound_path)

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
    noise_sample = np.frombuffer(audio_int16, dtype=np.int16).astype(np.float32) / 32768.0
    return noise_sample

def reduce_noise(audio_int16: bytes, noise_sample: np.ndarray, rate=16000):
    audio_data = np.frombuffer(audio_int16, dtype=np.int16).astype(np.float32) / 32768.0
    reduced_noise = nr.reduce_noise(y=audio_data, sr=rate, y_noise=noise_sample, prop_decrease=0.8, stationary=True)
    reduced_noise_int16 = (reduced_noise * 32768).astype(np.int16)
    return reduced_noise_int16.tobytes()
# ======================================