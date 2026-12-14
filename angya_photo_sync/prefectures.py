"""JIS X 0401 Japanese prefecture codes, ASCII slugs, and folder resolver."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Optional, Tuple

# JIS X 0401 prefecture code -> (canonical lowercase ASCII slug, localized aliases)
PREFECTURES: Dict[int, Tuple[str, Tuple[str, ...]]] = {
    1: ("hokkaido", ("北海道",)),
    2: ("aomori", ("青森", "青森县", "青森県")),
    3: ("iwate", ("岩手", "岩手县", "岩手県")),
    4: ("miyagi", ("宫城", "宫城县", "宮城", "宮城県")),
    5: ("akita", ("秋田", "秋田县", "秋田県")),
    6: ("yamagata", ("山形", "山形县", "山形県")),
    7: ("fukushima", ("福岛", "福岛县", "福島", "福島県")),
    8: ("ibaraki", ("茨城", "茨城县", "茨城県")),
    9: ("tochigi", ("栃木", "栃木县", "栃木県")),
    10: ("gunma", ("群马", "群马县", "群馬", "群馬県")),
    11: ("saitama", ("埼玉", "埼玉县", "埼玉県")),
    12: ("chiba", ("千叶", "千叶县", "千葉", "千葉県")),
    13: ("tokyo", ("东京", "东京都", "東京", "東京都")),
    14: ("kanagawa", ("神奈川", "神奈川县", "神奈川県")),
    15: ("niigata", ("新泻", "新潟", "新泻县", "新潟県")),
    16: ("toyama", ("富山", "富山县", "富山県")),
    17: ("ishikawa", ("石川", "石川县", "石川県")),
    18: ("fukui", ("福井", "福井县", "福井県")),
    19: ("yamanashi", ("山梨", "山梨县", "山梨県")),
    20: ("nagano", ("长野", "长野县", "長野", "長野県")),
    21: ("gifu", ("岐阜", "岐阜县", "岐阜県")),
    22: ("shizuoka", ("静冈", "静冈县", "静岡", "静岡県")),
    23: ("aichi", ("爱知", "爱知县", "愛知", "愛知県")),
    24: ("mie", ("三重", "三重县", "三重県")),
    25: ("shiga", ("滋贺", "滋贺县", "滋賀", "滋賀県")),
    26: ("kyoto", ("京都", "京都府")),
    27: ("osaka", ("大阪", "大阪府")),
    28: ("hyogo", ("兵库", "兵库县", "兵庫", "兵庫県")),
    29: ("nara", ("奈良", "奈良县", "奈良県")),
    30: ("wakayama", ("和歌山", "和歌山县", "和歌山県")),
    31: ("tottori", ("鸟取", "鸟取县", "鳥取", "鳥取県")),
    32: ("shimane", ("岛根", "岛根县", "島根", "島根県")),
    33: ("okayama", ("冈山", "冈山县", "岡山", "岡山県")),
    34: ("hiroshima", ("广岛", "广岛县", "広島", "広島県")),
    35: ("yamaguchi", ("山口", "山口县", "山口県")),
    36: ("tokushima", ("德岛", "德岛县", "徳島", "徳島県")),
    37: ("kagawa", ("香川", "香川县", "香川県")),
    38: ("ehime", ("爱媛", "爱媛县", "愛媛", "愛媛県")),
    39: ("kochi", ("高知", "高知县", "高知県")),
    40: ("fukuoka", ("福冈", "福冈县", "福岡", "福岡県")),
    41: ("saga", ("佐贺", "佐贺县", "佐賀", "佐賀県")),
    42: ("nagasaki", ("长崎", "长崎县", "長崎", "長崎県")),
    43: ("kumamoto", ("熊本", "熊本县", "熊本県")),
    44: ("oita", ("大分", "大分县", "大分県")),
    45: ("miyazaki", ("宫崎", "宫崎县", "宮崎", "宮崎県")),
    46: ("kagoshima", ("鹿儿岛", "鹿儿岛县", "鹿児島", "鹿児島県")),
    47: ("okinawa", ("冲绳", "冲绳县", "沖縄", "沖縄県")),
}


def resolve_prefecture(folder_name: str) -> Optional[Tuple[int, str]]:
    """Resolve a folder name like '26_kyoto', 'kyoto', '26', or '京都' to (code, slug)."""
    raw = folder_name.strip()
    lower = raw.lower()

    m = re.match(r"^0?(\d{1,2})(?:[_\-\s].*)?$", lower)
    if m:
        code = int(m.group(1))
        if code in PREFECTURES:
            return code, PREFECTURES[code][0]

    for code, (slug, aliases) in PREFECTURES.items():
        if lower == slug or raw in aliases:
            return code, slug
    return None


def init_inbox_folders(inbox_dir: Path) -> int:
    """Create all 47 JIS X 0401 prefecture folders (`01_hokkaido` .. `47_okinawa`)."""
    inbox_dir.mkdir(parents=True, exist_ok=True)
    created = 0
    for code, (slug, _) in sorted(PREFECTURES.items()):
        folder = inbox_dir / f"{code:02d}_{slug}"
        if not folder.exists():
            folder.mkdir(parents=True, exist_ok=True)
            created += 1
    return created
