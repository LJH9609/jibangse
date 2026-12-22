# -*- coding: utf-8 -*-
"""진행 기록 파일(``logs/wetax_YYYYMMDD.log``).

화면에 나온 진행 줄을 날짜별 파일에 덧붙인다. 호출하는 쪽이 ``mask_text``로 비밀값을 가린 줄을 넘기고,
여기서 고객 성명·과세대상(주소)·주민번호 조각을 한 번 더 가린다. 성명은 명단 순번으로 바꿔 적어
신청번호와 함께 찾을 수 있게 한다.

기록은 부가 기능이다. 어떤 메서드도 예외를 내지 않는다 — 기록 때문에 발급이 멈추면 안 된다.
"""
from __future__ import annotations

import re
import threading
from datetime import datetime
from pathlib import Path

# 이보다 짧은 과세대상("토지" 등)은 주소가 아니고, 가리면 다른 말까지 지워지므로 등록하지 않는다.
# 조회 줄의 과세대상 칸은 길이와 상관없이 늘 가린다.
MIN_TARGET_LENGTH = 4

_QUERY_LINE = re.compile(r"^(조회: [^|]*\|[^|]*\|[^|]*\| )[^|]*( \|)")
# 등록되지 않은 주소(위택스 대화상자 문구 등): 시·군·구 + 읍·면·동·리·로·길 + 번지 + (동·층·호)
_ADDRESS = re.compile(
    r"(?:[가-힣]+(?:도|시|군|구) ){1,4}(?:[가-힣0-9]+(?:읍|면|동|리|가|로|길) ){1,3}"
    r"(?:산 ?)?\d+(?:-\d+)?(?:번지)?(?:[^|/:]{0,30}?\d+ ?(?:동|층|호)){0,3}")
# 브라우저 오류에 붙는 호출 기록과 화면 HTML에는 다른 사람의 이름·주소까지 들어 있을 수 있다.
_CALL_LOG = re.compile(r"Call log:[^\n]*(?:\n[ \t]+[^\n]*)*")
_HTML_TAIL = re.compile(r"<[A-Za-z/!][^\n]*")


class RunLog:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._lock = threading.Lock()
        self._names = {}          # 공백을 뺀 이름 -> 파일에 대신 적을 말
        self._name_pattern = None
        self._digits = set()      # 주민번호 앞·뒤·전체
        self._targets = set()     # 공백을 뺀 과세대상
        self._failed = False

    def begin(self, people):
        """이번 실행에서 가릴 사람을 알린다(``row``·``name``·``rrn``). 앞선 실행의 이름도 계속 가린다."""
        try:
            rows = {}
            for person in people:
                name = "".join(str(person.name).split())
                if name:
                    rows.setdefault(name, []).append(person.row)
                digits = re.sub(r"\D", "", str(person.rrn))
                if len(digits) == 13:
                    with self._lock:
                        self._digits.update((digits, digits[:6], digits[6:]))
            with self._lock:
                self._names = dict.fromkeys(self._names, "[고객]")
                for name, numbers in rows.items():
                    known = [str(n) for n in numbers if n is not None]
                    self._names[name] = f"[명단 {'·'.join(known)}번]" if known else "[고객]"
                # 긴 이름부터 맞춰야 이름 일부만 가려지는 일이 없다. 화면은 글자 사이를 띄우기도 한다.
                ordered = sorted(self._names, key=len, reverse=True)
                self._name_pattern = re.compile(
                    "|".join(r"\s*".join(map(re.escape, name)) for name in ordered)) if ordered else None
        except Exception:
            pass

    def hide_targets(self, items):
        """조회된 과세내역의 과세대상(주소·차량번호 등)을 가릴 말로 등록한다."""
        try:
            targets = {" ".join(str(item.get("과세대상") or "").split()) for item in items}
            compact = {"".join(t.split()) for t in targets if len(t) >= MIN_TARGET_LENGTH}
            with self._lock:
                self._targets.update(t for t in compact if not t.isdigit())
        except Exception:
            pass

    def _hide_known_targets(self, text):
        """등록된 과세대상을 가린다. 공백·줄바꿈이 어디에 끼어도 찾도록 공백을 뺀 글에서 찾는다."""
        places = [i for i, char in enumerate(text) if not char.isspace()]
        compact = "".join(text[i] for i in places)
        found = sorted((t for t in self._targets if t in compact), key=len, reverse=True)
        if not found:
            return text
        pieces, end = [], 0
        for match in re.finditer("|".join(map(re.escape, found)), compact):
            pieces += [text[end:places[match.start()]], "[과세대상 가림]"]
            end = places[match.end() - 1] + 1
        return "".join(pieces) + text[end:]

    def _hide(self, text):
        text = _HTML_TAIL.sub("[화면 내용 가림]", _CALL_LOG.sub("", text))
        # 줄을 합치면 사이에 "/"가 끼어 줄바꿈으로 갈린 이름·주소를 못 찾으므로 먼저 가린다.
        # 과세대상 안에 성명이 들어 있을 수 있어 과세대상이 먼저다.
        text = self._hide_known_targets(text)
        if self._name_pattern is not None:
            text = self._name_pattern.sub(lambda m: self._names["".join(m.group().split())], text)
        text = " / ".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
        text = _QUERY_LINE.sub(r"\1[과세대상 가림]\2", text)
        text = _ADDRESS.sub("[주소 가림]", text)
        return re.sub(r"\d+", lambda m: "***" if m.group() in self._digits else m.group(), text)

    def write(self, text):
        """한 줄을 덧붙인다. 처음 실패했을 때만 화면에 보여 줄 안내를 돌려준다."""
        try:
            with self._lock:
                now = datetime.now()
                line = f"[{now:%H:%M:%S}] {self._hide(str(text))}\n"
                self.folder.mkdir(parents=True, exist_ok=True)
                with open(self.folder / f"wetax_{now:%Y%m%d}.log", "a", encoding="utf-8") as file:
                    file.write(line)
            return None
        except Exception as exc:
            if self._failed:
                return None
            self._failed = True
            return f"진행 기록 파일을 쓰지 못했습니다({type(exc).__name__}). 작업은 계속하며, 기록은 화면에만 남습니다."
