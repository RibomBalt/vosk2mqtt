"""季节判断（北半球）。

以春分（约 3 月 20 日）和秋分（约 9 月 23 日）为界：
    春分 <= 日期 < 秋分  -> 夏季（夏半年，适合制冷/除湿）
    其余                 -> 冬季（冬半年，适合制热/暖气）
"""

from datetime import date

from .model import Season

# 北半球：春分、秋分（月, 日）
SPRING_EQUINOX = (3, 20)
AUTUMN_EQUINOX = (9, 23)

SEASON_LABEL: dict[Season, str] = {
    Season.SUMMER: "夏季",
    Season.WINTER: "冬季",
}


def current_season(today: date | None = None) -> Season:
    """返回 today（默认今天）所在的季节。"""
    d = today or date.today()
    if SPRING_EQUINOX <= (d.month, d.day) < AUTUMN_EQUINOX:
        return Season.SUMMER
    return Season.WINTER


def season_label(season: Season) -> str:
    """季节的中文名，用于语音提示。"""
    return SEASON_LABEL[season]
