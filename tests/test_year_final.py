"""연도 정수 변환 경계. unittest 직접 실행 시 conftest·앱·Tk·금고를 불러오지 않는다."""
import ast
import re
import unittest
from pathlib import Path
from unittest.mock import Mock

from wetax import batch


def method(name, **namespace):
    source = next(Path(__file__).resolve().parents[1].glob('지방세_v*.py'))
    tree = ast.parse(source.read_text(encoding='utf-8-sig'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'App')
    node = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), 'exec'), namespace)
    return namespace[name]


def fake_app(start, end):
    app = Mock()
    app._using_vault_ui = True
    for var, value in [('name_var', '가상'), ('rrn1_var', '000000'),
                       ('rrn2_var', '0000000'), ('year1_var', start), ('year2_var', end)]:
        getattr(app, var).get.return_value = value
    app.cfg = {'year1': 2024, 'year2': 2025}
    app.years = [2024, 2025]
    return app


def pairs(value):
    return [(value, '1000'), ('1000', value), (value, value)]


class YearFinalTests(unittest.TestCase):
    def call_single(self, app):
        boxes, save = Mock(), Mock()
        method('on_run', re=re, messagebox=boxes, normalize_rrn=lambda value: value,
               save_config=save)(app)
        return boxes, save

    def test_invalid_single_years_stop_before_credentials_settings_and_job(self):
        for bad in ('0202', '0000', '0999'):
            for start, end in pairs(bad):
                with self.subTest(start=start, end=end):
                    app = fake_app(start, end)
                    boxes, save = self.call_single(app)
                    boxes.showwarning.assert_called_once()
                    self.assertIn('4자리', boxes.showwarning.call_args.args[1])
                    self.assertIn('0으로 시작하지 않는', boxes.showwarning.call_args.args[1])
                    self.assertNotIn('정수', boxes.showwarning.call_args.args[1])
                    app._resolve_gui_credentials.assert_not_called()
                    app._start_job.assert_not_called()
                    app._store_settings.assert_not_called()
                    save.assert_not_called()
                    self.assertEqual(app.cfg, {'year1': 2024, 'year2': 2025})
                    self.assertEqual(app.years, [2024, 2025])

    def test_invalid_batch_first_and_next_person_stop_before_credentials(self):
        for bad in ('0202', '0000', '0999'):
            for start, end in pairs(bad):
                for person_row in (1, 2):
                    with self.subTest(start=start, end=end, person_row=person_row):
                        rows = [(1, ['가상첫째', 0, '1000', '1000']),
                                (2, ['가상둘째', 1, '1000', '1000'])]
                        rows[person_row - 1][1][2:] = [start, end]
                        def read(_):
                            return batch.parse_rows(rows)
                        app = fake_app('2025', '2025')
                        boxes, dialog = Mock(), Mock()
                        dialog.askopenfilename.return_value = '가상명단.xlsx'
                        method('on_run_batch', messagebox=boxes, filedialog=dialog,
                               read_batch_list=read, BatchListError=batch.BatchListError,
                               Path=Path)(app)
                        boxes.showwarning.assert_called_once()
                        self.assertIn(f'{person_row}행', boxes.showwarning.call_args.args[1])
                        self.assertIn('4자리', boxes.showwarning.call_args.args[1])
                        self.assertIn('0으로 시작하지 않는', boxes.showwarning.call_args.args[1])
                        self.assertNotIn('정수', boxes.showwarning.call_args.args[1])
                        app._resolve_gui_credentials.assert_not_called()
                        app._start_job.assert_not_called()
                        app._store_settings.assert_not_called()
                        boxes.askyesno.assert_not_called()
                        self.assertEqual(app.cfg, {'year1': 2024, 'year2': 2025})

    def test_normal_four_digit_single_years_and_existing_span(self):
        cases = [('1000', '1000', [1000]), ('9999', '9999', [9999]),
                 (' 1000 ', ' 1010 ', list(range(1000, 1011))),
                 ('2025', '2015', list(range(2015, 2026)))]
        for start, end, expected in cases:
            with self.subTest(start=start, end=end):
                app = fake_app(start, end)
                boxes, save = self.call_single(app)
                boxes.showwarning.assert_not_called()
                self.assertEqual(app.years, expected)
                self.assertEqual((app.cfg['year1'], app.cfg['year2']), (expected[0], expected[-1]))
                app._start_job.assert_called_once()
                save.assert_called_once()
        for start, end in [('1000', '1011'), ('1011', '1000')]:
            app = fake_app(start, end)
            self.call_single(app)
            app._start_job.assert_not_called()
            app._resolve_gui_credentials.assert_not_called()

    def test_normal_batch_numeric_cells_spaces_reverse_and_rrn_leading_zero(self):
        cases = [(1000, 1000, [1000]), (9999.0, '9999', [9999]),
                 (' 1000 ', 1010.0, list(range(1000, 1011))),
                 (2025, '2015', list(range(2015, 2026)))]
        for start, end, expected in cases:
            with self.subTest(start=start, end=end):
                person = batch.parse_rows([(1, ['가상', 100000000001, start, end])])[0]
                self.assertEqual(person.years, expected)
                self.assertEqual(person.rrn[:7], '010000-')
        for start, end in [(1000, 1011), (1011, 1000)]:
            with self.assertRaises(batch.BatchListError):
                batch.parse_rows([(1, ['가상', 0, start, end])])


if __name__ == '__main__':
    unittest.main()
