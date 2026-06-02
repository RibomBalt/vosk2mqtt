## dependency

- `pulseaudio`: capture microphone audio from Linux system
- `sudo apt install python3-dev portaudio19-dev` for building `pyaudio` on Linux

## 线程/进程模型

- VOSK工作进程：`vosk.recognizer_worker`, 由`vosk.main`启动，通过两个队列通信。负责调用VOSK模型，传回数据。
- VOSK主线程：`vosk.main`，仅负责从麦克风读取音频数据，发送给工作进程，并处理工作进程返回的结果。与上级通过两个线程队列通信，输出结果，输入控制命令。
- 主状态机：`main.VoskThread`：顶层外部控制，通过`main.VoskThread`启动VOSK主线程，处理MQTT消息等。
- MQTT线程：`mqtt`模块中大量独立类，可作为独立线程启动。