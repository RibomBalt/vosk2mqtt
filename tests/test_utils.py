from kws.utils import calculate_dB, play_sound
import numpy as np
import pytest
from io import BytesIO


@pytest.fixture
def sine_wave():
    """生成一个1秒钟的440Hz正弦波，采样率为16000Hz"""
    sample_rate = 16000
    frequency = 440
    duration = 1
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    audio_data = (0.5 * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
    return audio_data.tobytes()


def test_calculate_db(sine_wave):
    db = calculate_dB(sine_wave)
    assert isinstance(db, float)
    print(f"Calculated dB for 440Hz sine wave: {db:.2f} dB")


def test_play_sound():
    """测试播放声音功能，确保不会抛出异常
    TODO: play_sound requires .wav file
    """
    try:
        play_sound("assets/detect.wav")
    except Exception as e:
        pytest.fail(f"play_sound raised an exception: {e}")
