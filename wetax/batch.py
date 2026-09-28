# -*- coding: utf-8 -*-
"""일괄 처리 명단 엑셀 읽기.

명단 양식(첫 시트, 1행은 머리글이어도 되고 바로 데이터여도 된다):
    A: 이름   B: 주민등록번호   C: 시작연도   D: 끝연도

모든 행을 먼저 검사해서 하나라도 틀리면 아무것도 처리하지 않도록 오류 목록을 돌려준다.
파일은 읽기만 한다(다시 저장하지 않는다).
"""
import re
from dataclasses import dataclass, field
from typing import List

MAX_PEOPLE = 500      # 위택스 위임자 등록 서식의 1회 업로드 최대 건수
MAX_YEAR_SPAN = 10    # 화면 입력과 같은 규칙: 끝연도 - 시작연도 <= 10


@dataclass
class Person:
    row: int
    name: str
    rrn: str                      # ######-#######
    years: List[int] = field(default_factory=list)


class BatchListError(ValueError):
    def __init__(self, errors: List[str]):
        super().__init__("\n".join(errors))
        self.errors = errors


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _rrn(value) -> str:
    """숫자 셀로 저장돼 앞자리 0이 사라진 주민번호도 13자리로 되살린다."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        digits = _text(value).zfill(13)
    else:
        digits = re.sub(r"\D", "", _text(value))
    if len(digits) != 13:
        raise ValueError("주민등록번호는 숫자 13자리여야 합니다")
    return f"{digits[:6]}-{digits[6:]}"


def _year(value) -> int:
    text = _text(value)
    if not re.fullmatch(r"\d{4}", text):
        raise ValueError("연도는 4자리 숫자여야 합니다")
    return int(text)


def _looks_like_header(values) -> bool:
    try:
        _year(values[2])
        return False
    except (ValueError, IndexError):
        return True


def parse_rows(rows) -> List[Person]:
    """(행 번호, [A, B, C, D]) 목록을 검사해 Person 목록으로 바꾼다."""
    people, errors, seen = [], [], {}
    for index, (row, values) in enumerate(rows):
        values = list(values)[:4] + [None] * (4 - len(list(values)[:4]))
        if all(_text(v) == "" for v in values):
            continue
        if index == 0 and _looks_like_header(values):
            continue
        name = _text(values[0])
        problems = []
        if not name:
            problems.append("이름이 비어 있습니다")
        try:
            rrn = _rrn(values[1])
        except ValueError as e:
            rrn = None
            problems.append(str(e))
        try:
            start, end = _year(values[2]), _year(values[3])
            if start > end:
                start, end = end, start
            if end - start > MAX_YEAR_SPAN:
                problems.append(f"연도 범위는 최대 {MAX_YEAR_SPAN}년 차이까지입니다")
        except ValueError as e:
            start = end = None
            problems.append(str(e))
        if rrn and rrn in seen:
            problems.append(f"{seen[rrn]}행과 주민등록번호가 같습니다")
        if problems:
            errors.append(f"{row}행: " + ", ".join(problems))
            continue
        seen[rrn] = row
        people.append(Person(row, name, rrn, list(range(start, end + 1))))
    if not people and not errors:
        errors.append("명단에 처리할 사람이 없습니다")
    if len(people) > MAX_PEOPLE:
        errors.append(f"한 번에 최대 {MAX_PEOPLE}명까지 처리할 수 있습니다 (현재 {len(people)}명)")
    if errors:
        raise BatchListError(errors)
    return people


def read_batch_list(path) -> List[Person]:
    """명단 엑셀(xlsx)을 읽는다. 틀린 행이 있으면 BatchListError(행별 사유)."""
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise BatchListError(["명단을 읽으려면 openpyxl이 필요합니다: py -3.12 -m pip install openpyxl"])
    try:
        wb = load_workbook(str(path), read_only=True, data_only=True)
    except Exception as e:
        raise BatchListError([f"엑셀 파일을 열 수 없습니다: {e}"])
    try:
        ws = wb.worksheets[0]
        rows = [(i, row) for i, row in enumerate(ws.iter_rows(max_col=4, values_only=True), start=1)]
    finally:
        wb.close()
    return parse_rows(rows)
