import json
import pyaudio
import os
from vosk import Model, KaldiRecognizer

# ------------------------------------------------------------------
# 关键词触发时的打印函数（独立封装）
# keyword: 匹配到的具体关键词
# text   : 本次识别到的完整文本（最终结果或部分结果）
def on_keyword_detected(keyword, text):
    print(f"[关键词 '{keyword}'] 识别文本: {text}")

# ------------------------------------------------------------------
def main():
    # ---------- 配置参数 ----------
    model_path = os.path.expanduser("~/.cache/vosk/vosk-model-small-cn-0.22")   # 请替换为你的模型路径
    keywords = ["你好", "启动", "关闭"]              # 预设关键词列表（可自行修改）
    # -----------------------------

    # 加载模型
    model = Model(model_path)
    recognizer = KaldiRecognizer(model, 16000)   # 16000 Hz, 单声道
    recognizer.SetWords(True)                     # 允许获取词级信息（可选）

    # 打开麦克风
    p = pyaudio.PyAudio()
    stream = p.open(format=pyaudio.paInt16,
                    channels=1,
                    rate=16000,
                    input=True,
                    frames_per_buffer=8000)   # 每次读取 8000 样本（约 0.5 秒）
    stream.start_stream()

    print("开始监听，说出关键词...")
    print("按 Ctrl+C 退出\n")

    try:
        while True:
            data = stream.read(4000, exception_on_overflow=False)  # 每块约 0.25 秒
            if len(data) == 0:
                continue

            # Vosk 识别处理
            if recognizer.AcceptWaveform(data):
                # ----- 最终结果（一个句子结束）-----
                result = json.loads(recognizer.Result())
                text = result.get("text", "")
            else:
                # ----- 部分结果（正在说，未结束）-----
                partial = json.loads(recognizer.PartialResult())
                text = partial.get("partial", "")

            # 检查文本中是否包含关键词
            if text:
                for kw in keywords:
                    if kw in text:
                        on_keyword_detected(kw, text)

    except KeyboardInterrupt:
        print("\n停止监听")
    finally:
        stream.stop_stream()
        stream.close()
        p.terminate()

if __name__ == "__main__":
    main()
