"""입력 회귀 시험: 앱을 import하거나 창·금고·브라우저를 만들지 않는다."""
import ast
from pathlib import Path
from unittest.mock import Mock, patch
import io
import json
import re

import pytest
from wetax import batch


def app_method(name, **namespace):
    source = next(Path(__file__).resolve().parents[1].glob('지방세_v*.py'))
    tree = ast.parse(source.read_text(encoding='utf-8-sig'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'App')
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), 'exec'), namespace)
    return namespace[name]


def on_run(app):
    namespace = {'re': re, 'messagebox': Mock(), 'normalize_rrn': lambda value: value,
                 'save_config': Mock()}
    app_method('on_run', **namespace)(app)
    return namespace


@pytest.mark.parametrize('bad', ['', '202', '20250', '20x5'])
@pytest.mark.parametrize('row', [1, 2])
def test_bad_person_year_never_disappears(bad, row):
    rows = [(1, ['가상첫째', '000000-0000000', 2025, 2025]),
            (2, ['가상둘째', 100000000001, 2025, 2025])]
    rows[row - 1][1][2] = bad
    with pytest.raises(batch.BatchListError) as caught:
        batch.parse_rows(rows)
    assert f'{row}행' in str(caught.value)
    assert '4자리' in str(caught.value)


@pytest.mark.parametrize('first', [('이름', '주민등록번호', '시작연도', '끝연도'),
                                  ('성명', '주민번호', '시작 연도', '종료 연도')])
def test_clear_headers_and_leading_zero_numbers(first):
    people = batch.parse_rows(enumerate([first, ('가상', 100000000001, 2025, 2015)], 1))
    assert people[0].rrn[:7] == '010000-'
    assert people[0].years == list(range(2015, 2026))


@pytest.mark.parametrize('bad', ['', '25', '202', '20250', '+2025', '02025', '2025.0', '20x5'])
@pytest.mark.parametrize('column', [1, 2])
def test_gui_bad_year_stops_before_credentials_or_job(bad, column):
    app = Mock()
    app._using_vault_ui = True
    app.name_var.get.return_value = '가상'
    app.rrn1_var.get.return_value = '000000'
    app.rrn2_var.get.return_value = '0000000'
    app.year1_var.get.return_value = '2025'
    app.year2_var.get.return_value = '2025'
    getattr(app, f'year{column}_var').get.return_value = bad
    app.cfg = {}
    on_run(app)
    assert not app._resolve_gui_credentials.called
    assert not app._start_job.called
    assert app.cfg == {}


@pytest.mark.parametrize('value', ['25', '202', '+2025', '02025'])
def test_both_gui_years_invalid_do_not_reach_vault(value):
    app = input_app(value, value)
    on_run(app)
    assert not app._resolve_gui_credentials.called
    assert not app._start_job.called


def input_app(start, end):
    app = Mock()
    app._using_vault_ui = True
    app.name_var.get.return_value = '가상'
    app.rrn1_var.get.return_value = '000000'
    app.rrn2_var.get.return_value = '0000000'
    app.year1_var.get.return_value = start
    app.year2_var.get.return_value = end
    app.cfg = {}
    return app


@pytest.mark.parametrize('start,end,years', [('1000', '1000', [1000]), ('9999', '9999', [9999]),
                                           ('2025', '2015', list(range(2015, 2026)))])
def test_gui_keeps_custom_years_and_existing_reverse_span(start, end, years):
    app = input_app(start, end)
    on_run(app)
    assert app.years == years
    app._start_job.assert_called_once()


@pytest.mark.parametrize('header', [None, ('이름', '주민등록번호', '시작연도', '끝연도')])
@pytest.mark.parametrize('rrn', ['000000-0000000', '0000000000000', 0, 0.0])
def test_header_optional_number_text_zero_and_blank_rows(header, rrn):
    rows = ([header] if header else []) + [('', None, None, None), ('가상', rrn, 2025.0, '2025')]
    people = batch.parse_rows(enumerate(rows, 1))
    assert len(people) == 1
    assert people[0].rrn[:7] == '000000-'
    assert people[0].years == [2025]


def test_unrecognized_header_is_reported_instead_of_discarded():
    with pytest.raises(batch.BatchListError) as caught:
        batch.parse_rows([(1, ['이름', '주민등록번호', '시작오타', '끝연도']),
                          (2, ['가상', 0, 2025, 2025])])
    assert '1행' in str(caught.value)


def test_registration_only_is_unconfirmed_and_stage_failure_is_separate():
    class Stopped(Exception):
        pass
    boxes = Mock()
    worker = app_method('_worker', wrap_secret=lambda value: value,
                        StopRequested=Stopped, CertAuthBlockedError=Stopped,
                        mask_text=str, messagebox=boxes)
    app = Mock()
    app._already_registered.return_value = False
    app.after.side_effect = lambda _, callback: callback()
    worker(app, '가상', '', '', 1, True, False)
    assert boxes.showinfo.call_args.args[0] == '등록 결과 미확인'
    assert '요청됨' in boxes.showinfo.call_args.args[1]
    app._register_with_temporary_excel.side_effect = RuntimeError('가상 검증 오류')
    worker(app, '가상', '', '', 1, True, False)
    assert '위임자 등록 단계 실패' in boxes.showerror.call_args.args[1]


def test_unconfirmed_registration_preserves_list_and_is_not_a_failure():
    boxes = Mock()
    finish = app_method('_finish_batch', messagebox=boxes, PRINT_CHECK_NEEDED='신청 완료·출력 확인 필요')
    app, source = Mock(), Mock()
    app.after.side_effect = lambda _, callback: callback()
    people = [batch.Person(1, '가상', '', [2025])]
    finish(app, people, source, {0: ('등록 결과 미확인', '요청됨')}, False, None)
    source.unlink.assert_not_called()
    text = boxes.showwarning.call_args.args[1]
    assert '완료 0명 / 실패 0명' in text
    assert '등록 결과 미확인 1명' in text


@pytest.mark.parametrize('bad', ['', '202', '20250', '20x5'])
def test_batch_input_errors_stop_before_vault_or_start(bad):
    def read(_):
        return batch.parse_rows([(1, ['가상', 0, bad, 2025])])
    app = Mock()
    app._using_vault_ui = True
    boxes, dialog = Mock(), Mock()
    dialog.askopenfilename.return_value = '가상명단.xlsx'
    app_method('on_run_batch', filedialog=dialog, messagebox=boxes,
               read_batch_list=read, BatchListError=batch.BatchListError, Path=Path)(app)
    app._resolve_gui_credentials.assert_not_called()
    app._start_job.assert_not_called()
    boxes.askyesno.assert_not_called()
    assert '1행' in boxes.showwarning.call_args.args[1]


def test_cli_no_issue_preserves_unconfirmed_result_and_existing_exit_code():
    from wetax import headless
    people = [batch.Person(1, '가상', '', [2025])]
    result = {'results': [(1, '가상', '등록 결과 미확인', '위임자 등록 요청됨 · 확인 전 재등록하지 마세요')],
              'pdfs': {}, 'stopped': False, 'fatal': None, 'exit_code': 0}
    out = io.StringIO()
    with patch.object(headless, 'read_batch_list', return_value=people), \
            patch.object(headless, 'run_headless', return_value=result) as run:
        code = headless.run_cli(['run', '--excel', '가상명단.xlsx', '--no-issue'],
                                stdout=out, stderr=io.StringIO(), vault=Mock())
    assert code == 0
    assert run.call_args.kwargs['do_issue'] is False
    assert json.loads(out.getvalue().removeprefix('RESULT '))['results'][0][2] == '등록 결과 미확인'
    assert '브라우저' not in out.getvalue()
