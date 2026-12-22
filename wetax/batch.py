# -*- coding: utf-8 -*-
"""일괄 처리 명단 엑셀 읽기.

명단 양식(첫 시트, 1행은 머리글이어도 되고 바로 데이터여도 된다):
    A: 이름   B: 주민등록번호   C: 시작연도   D: 끝연도

모든 행을 먼저 검사해서 하나라도 틀리면 아무것도 처리하지 않도록 오류 목록을 돌려준다.
사용자가 채운 명단은 읽기만 한다(다시 저장하지 않는다). 쓰는 것은 빈 양식을 새로
만드는 make_template 하나뿐이다.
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
    year = int(text)
    if len(str(year)) != 4:
        raise ValueError("과세연도는 0으로 시작하지 않는 4자리 숫자로 입력하세요")
    return year


def _looks_like_header(values) -> bool:
    labels = [re.sub(r"\s+", "", _text(value)) for value in values]
    accepted = ({"이름", "성명"}, {"주민등록번호", "주민번호"},
                {"시작연도", "시작년도"}, {"끝연도", "끝년도", "종료연도", "종료년도"})
    return len(labels) == 4 and all(label in options for label, options in zip(labels, accepted))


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


HEADERS = ("이름", "주민등록번호", "시작연도", "끝연도")
GUIDE = (
    "일괄 처리 명단 작성 방법",
    "",
    "1. '명단' 시트의 2행부터 한 사람씩 적습니다. 머리글(1행)은 지우지 않아도 됩니다.",
    "2. 이름: 위택스에 등록된 이름과 똑같이 적습니다.",
    "3. 주민등록번호: 000000-0000000 또는 숫자 13자리. 칸이 텍스트 형식이라 앞자리 0이 사라지지 않습니다.",
    "4. 시작연도·끝연도: 4자리 연도. 한 해만 발급하면 두 칸에 같은 연도를 적습니다. 차이는 최대 10년.",
    f"5. 한 번에 최대 {MAX_PEOPLE}명. 같은 주민등록번호를 두 번 적으면 시작하지 않습니다.",
    "6. 적은 연도에 조회되는 과세내역은 전부 발급합니다.",
    "7. 모두 성공하면 이 파일은 자동으로 삭제됩니다. 실패한 사람이 있으면 파일이 남으니,",
    "   다시 실행하기 전에 완료된 행을 지워 주세요(그대로 두면 중복 발급됩니다).",
    "   '조회 건수 확인 필요'인 행도 이미 신청한 항목이 있으니 지우고, 위택스에서 빠진 항목만 확인하세요.",
    "",
    "프로그램은 첫 번째 시트('명단')만 읽습니다. 이 시트는 읽지 않습니다.",
)


def make_template(path) -> None:
    """빈 일괄 처리 명단 양식을 새로 만든다(머리글·텍스트 형식 주민번호 칸·작성 방법 시트)."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.worksheet.datavalidation import DataValidation
    except ImportError:
        raise BatchListError(["명단 양식을 만들려면 openpyxl이 필요합니다: py -3.12 -m pip install openpyxl"])

    wb = Workbook()
    ws = wb.active
    ws.title = "명단"
    ws.append(HEADERS)
    fill = PatternFill("solid", fgColor="DDEBF7")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center")
    for col, width in zip("ABCD", (16, 20, 11, 11)):
        ws.column_dimensions[col].width = width
    last = MAX_PEOPLE + 1
    for row in range(2, last + 1):
        # 주민번호를 숫자로 바꿔 앞자리 0을 잃지 않도록 텍스트 형식으로 둔다.
        ws.cell(row, 2).number_format = "@"
    years = DataValidation(type="whole", operator="between", formula1="1990", formula2="2100",
                           showErrorMessage=True, errorTitle="연도",
                           error="4자리 연도를 입력하세요.")
    years.add(f"C2:D{last}")
    ws.add_data_validation(years)
    ws.freeze_panes = "A2"

    guide = wb.create_sheet("작성 방법")
    guide.column_dimensions["A"].width = 100
    for line in GUIDE:
        guide.append([line])
    guide["A1"].font = Font(bold=True, size=12)
    wb.save(str(path))
