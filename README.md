## dependency

- `pulseaudio`: capture microphone audio from Linux system
- `sudo apt install python3-dev portaudio19-dev` for building `pyaudio` on Linux
- `vosk` for speech recognition. 需要手动下载模型，放在`~/.cache/vosk`目录下。
    - 模型目录：[https://alphacephei.com/vosk/models](https://alphacephei.com/vosk/models)。
    - 或者其镜像：[https://github.com/kercre123/vosk-models/](https://github.com/kercre123/vosk-models/)

## 线程/进程模型

- VOSK工作进程：`vosk.recognizer_worker`, 由`vosk.main`启动，通过两个队列通信。负责调用VOSK模型，传回数据。
- VOSK主线程：`vosk.main`，仅负责从麦克风读取音频数据，发送给工作进程，并处理工作进程返回的结果。与上级通过两个线程队列通信，输出结果，输入控制命令。
- 主状态机：`main.VoskThread`：顶层外部控制，通过`main.VoskThread`启动VOSK主线程，处理MQTT消息等。
- MQTT线程：`mqtt`模块中大量独立类，可作为独立线程启动。

## 多用户音频共享

- 添加到`audio`组
- 确保安装了`pipewire-pulse`，并且正在运行
- 配置`pipewire-pulse`以允许其他用户连接（见下文）
- 配置环境变量`PULSE_SERVER`以指向外部用户的PipeWire实例

参考[archlinux wiki](https://wiki.archlinux.org.cn/title/PipeWire#Multi-user_audio_sharing)


> 有时让其他用户连接到您的 PipeWire 实例会很有用。例如，如果您通过 Xephyr 登录到另一个用户的帐户，并且希望在 Xephyr 会话中播放的音频从由外部用户管理的扬声器输出。
> 
> 一种方法是配置外部用户的 pipewire-pulse 配置以侦听 localhost TCP 连接。
> 
> 在外部用户的家庭目录下创建类似的文件
> ```
> ~/.config/pipewire/pipewire-pulse.conf.d/pulse-server.conf
> pulse.properties = {
>     server.address = [
>         "unix:native"
>         "tcp:127.0.0.1:4713"   # Now the outer user's pipewire server listens on the IP4 loopback
>     ]
> }
> ```
> 然后在内部用户的会话中设置环境变量 PULSE_SERVER=tcp:127.0.0.1:4713。例如，在内部用户启动 Xephyr 之前 export 它。有关更多信息和替代设置，请参阅 此论坛主题。