"""Resolve a single news target without expanding order or market permissions."""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path


def normalize(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).casefold())


@lru_cache(maxsize=1)
def master():
    from .intake import ALIASES

    entries = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf8"))
    names = {}
    codes = set(ALIASES)
    for entry in entries:
        code = entry["symbol"]
        if re.fullmatch("[0-9]{6}", code):
            codes.add(code)
            names.setdefault(normalize(entry["query"]), set()).add(code)
    for code, aliases in ALIASES.items():
        for alias in aliases:
            names.setdefault(alias, set()).add(code)
    # Prefer 카카오뱅크 over 카카오, SK하이닉스 over SK, etc.
    alternatives = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    return codes, names, re.compile(alternatives)


def news_symbol(query, selected):
    codes, names, pattern = master()
    words = unicodedata.normalize("NFKC", query).casefold().split()
    text = "".join(words)
    boundaries = set()
    offset = 0
    for word in words:
        offset += len(word)
        boundaries.add(offset)
    found = set(re.findall(r"(?<![0-9,])[0-9]{6}(?![0-9,]|원|주)", text))
    if selected:
        found.add(selected)
        # Never silently substitute the selection for an unknown company.
        if not pattern.search(text) and not re.search(r"[0-9]{6}", text):
            prefix = re.split("뉴스|공시|기사", text, maxsplit=1)[0]
            if not re.fullmatch(
                r"(?:선택한?|이종목|이회사|해당종목|관련|최근|최신|주요|오늘|어제|지난|"
                r"이번|새로운|한달|일주일|[0-9]+(?:일|주|개월|년))*",
                prefix,
            ):
                return None
    if re.search("삼성전자우|현대차우|카카오게임즈", text):
        return None
    for match in pattern.finditer(text):
        tail = text[match.end() :]
        if match.end() not in boundaries and not re.match(
            r"^(?:의|은|는|이|가|을|를|도|와|과|랑|하고|관련|최근|오늘|어제|이번|지난|"
            r"뉴스|기사|공시|최신|주요|현재가|차트|시세|주가|실적|배당|자기주식|자사주|한달|일주일|[^가-힣a-z])",
            tail,
        ):
            return None
        found.update(names[match.group()])
    if len(found) != 1 or not found.issubset(codes):
        return None
    return next(iter(found))
