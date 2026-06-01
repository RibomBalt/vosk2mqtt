import logging
from dotenv import load_dotenv
import os
import pyaudio
import wave
import threading

load_dotenv()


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
