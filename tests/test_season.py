from datetime import date
from pathlib import Path

import pytest
import yaml

from kws.model import Season, VoskResult, VoskResultMessage, VoskState
from kws.season import current_season, season_label


@pytest.mark.parametrize(
    "today, expected",
    [
        (date(2026, 1, 1), Season.WINTER),
        (date(2026, 3, 19), Season.WINTER),
        (date(2026, 3, 20), Season.SUMMER),  # 春分
        (date(2026, 6, 21), Season.SUMMER),
        (date(2026, 9, 22), Season.SUMMER),
        (date(2026, 9, 23), Season.WINTER),  # 秋分
        (date(2026, 12, 24), Season.WINTER),
    ],
)
def test_current_season_boundaries(today, expected):
    assert current_season(today) == expected


def test_season_label():
    assert season_label(Season.SUMMER) == "夏季"
    assert season_label(Season.WINTER) == "冬季"


def _load_commands():
    config_path = Path(__file__).parents[1] / "config.yml"
    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    return {
        command["keywords"][0]: command
        for command in data["command"]
        if command["type"] == "kws"
    }


def test_config_has_heating_commands():
    commands = _load_commands()
    assert commands["开暖气"]["action"]["payload"] == "heat"
    assert commands["开暖气"]["action"]["seasons"] == ["winter"]
    assert commands["关暖气"]["action"]["payload"] == "off"
    # 变体：同一指令应有多个说法
    assert len(commands["开暖气"]["keywords"]) >= 2
    assert len(commands["关暖气"]["keywords"]) >= 2


class _DummyQueue:
    def __init__(self):
        self.items = []

    def put(self, item, block=True, timeout=None):
        self.items.append(item)

    def get(self, block=True, timeout=None):
        return self.items.pop(0)


class _Recorder:
    """替代真正会播报/发 MQTT 的线程，记录调用"""

    def __init__(self, sink, value):
        self.sink = sink
        self.value = value

    def start(self):
        if isinstance(self.value, tuple):
            self.sink.extend(self.value)
        else:
            self.sink.append(self.value)


def _make_state_machine(monkeypatch, season):
    import kws.main as kws_main

    spoken: list[str] = []
    published: list = []
    monkeypatch.setattr(
        kws_main, "TTSPlayThread", lambda *texts: _Recorder(spoken, texts)
    )
    monkeypatch.setattr(
        kws_main, "MQTTPublishThread", lambda action: _Recorder(published, action)
    )
    monkeypatch.setattr(kws_main, "StaticSoundThread", lambda path: _Recorder([], path))
    monkeypatch.setattr(kws_main, "current_season", lambda today=None: season)

    state_machine = kws_main.VoskStateMachine(input_queue=_DummyQueue())
    state_machine.state = VoskState.KEYWORD_ACTION
    return state_machine, spoken, published


def test_season_gate_denies_heating_in_summer(monkeypatch):
    state_machine, spoken, published = _make_state_machine(monkeypatch, Season.SUMMER)
    state_machine.push_result(VoskResultMessage(type="result", result=VoskResult(text="开暖气")))

    assert published == []  # 没有发 MQTT
    assert spoken == ["当前为夏季，不支持开暖气。"]
    assert state_machine.state == VoskState.DETECTING


def test_season_gate_allows_heating_in_winter(monkeypatch):
    state_machine, spoken, published = _make_state_machine(monkeypatch, Season.WINTER)
    state_machine.push_result(VoskResultMessage(type="result", result=VoskResult(text="打开暖气")))

    assert len(published) == 1
    assert published[0].payload == "heat"
    assert spoken == ["好的，暖气已打开。"]
    assert state_machine.state == VoskState.DETECTING


def test_season_gate_denies_ac_cooling_in_winter(monkeypatch):
    state_machine, spoken, published = _make_state_machine(monkeypatch, Season.WINTER)
    state_machine.push_result(VoskResultMessage(type="result", result=VoskResult(text="开空调")))

    assert published == []
    assert spoken == ["当前为冬季，不支持开空调。"]
