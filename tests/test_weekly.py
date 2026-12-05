import re
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest
from weekly_analytics import parse_weekly, potential_snapshot, office_summary, report_summary, SUMMARY_NAMES
from ui_assertions import metric_value


class Sheet:
    """Типизированная книга для проверки парсера без генерации Excel-файлов."""
    title = "1кв"
    max_column = 7

    def __init__(self):
        self.cells = {}
        self.max_row = 1

    def put(self, row, column, value):
        address = f"{chr(64 + column)}{row}"
        self.cells[address] = SimpleNamespace(row=row, column=column, coordinate=address,
            value=value, data_type="f" if isinstance(value, str) and value.startswith("=") else "n")
        self.max_row = max(self.max_row, row)

    def cell(self, row, column):
        address = f"{chr(64 + column)}{row}"
        return self.cells.get(address, SimpleNamespace(row=row, column=column,
            coordinate=address, value=None, data_type="n"))

    def __getitem__(self, address):
        col, row = re.fullmatch(r"([A-Z])(\d+)", address).groups()
        return self.cell(int(row), ord(col) - 64)

    def iter_rows(self, max_row=None):
        for row in range(1, (max_row or self.max_row) + 1):
            yield tuple(self.cell(row, col) for col in range(1, 8))


class Book:
    sheetnames = ["1кв"]

    def __init__(self, sheet):
        self.sheet = sheet

    def __iter__(self):
        return iter([self.sheet])

    def __getitem__(self, name):
        return self.sheet

    def close(self):
        pass


def workbook_pair():
    formula, cached = Sheet(), Sheet()
    labels = ["Дистрибьютор", "период", "план", "факт", "% выполнения", "Потенциальные отгрузки"]
    for col, label in enumerate(labels, 2):
        formula.put(1, col, label)
        cached.put(1, col, label)
    names = ["ЭТМ А", "Русский Свет Б"] + sorted(SUMMARY_NAMES - {"Толедо Север"})
    row_numbers = {}
    for name in names:
        for month, text in [(1, "январь"), (2, "февраль")]:
            row = formula.max_row + 1
            row_numbers[(name, month)] = row
            for col, value in [(2, name), (3, text), (4, 100.), (5, 50.), (7, 10. if month == 1 else 20.)]:
                formula.put(row, col, value)
                cached.put(row, col, value)
    for region, office in [("Север", "ЭТМ А"), ("Юг", "Русский Свет Б")]:
        for month in [1, 2]:
            formula.put(row_numbers[(region, month)], 5, f"=E{row_numbers[(office, month)]}")
    return formula, cached


class WeeklyTests(TestCase):
    def parse(self, formula, cached):
        with patch("weekly_analytics.load_workbook", side_effect=[Book(cached), Book(formula)]):
            return parse_weekly(b"fixture")

    def test_parser_excludes_summaries_and_derives_regions(self):
        formula, cached = workbook_pair()
        parsed = self.parse(formula, cached)
        self.assertEqual(len(parsed["offices"]), 4)
        mapping = parsed["offices"].drop_duplicates("office").set_index("office").region.to_dict()
        self.assertEqual(mapping, {"ЭТМ А": "Север", "Русский Свет Б": "Юг"})
        self.assertEqual(len(parsed["regions"]), 4)
        self.assertEqual(len(parsed["networks"]), 12)
        self.assertEqual(len(parsed["total"]), 2)

    def test_overview_uses_official_total_not_raw_office_sum(self):
        formula, cached = workbook_pair()
        data = self.parse(formula, cached)
        result, monthly = report_summary(data, 1, [1, 2], 2)
        offices = office_summary(data["offices"], 2)
        self.assertEqual(result.plan, 200)
        self.assertEqual(result.actual, 100)
        self.assertNotEqual(result.plan, offices.plan.sum())
        self.assertNotEqual(result.actual, offices.actual.sum())
        self.assertEqual(result.potential, 20)
        self.assertEqual(result.execution, 50)
        self.assertEqual(result.expected_execution, 53)
        self.assertEqual(result.remaining, 94)
        self.assertEqual(monthly.index.tolist(), [1, 2])
        partial, _ = report_summary(data, 1, [2], 2)
        self.assertEqual(partial.plan, 100)
        self.assertEqual(partial.actual, 50)
        self.assertEqual(partial.potential, 20)

    def test_overview_does_not_invent_missing_potential_or_zero_plan_rate(self):
        data = {"total": pd.DataFrame({"quarter": [1], "month": [1],
            "plan": [0.], "actual": [20.], "potential": [None]})}
        result, _ = report_summary(data, 1, [1], None)
        self.assertTrue(pd.isna(result.potential))
        self.assertTrue(pd.isna(result.expected_execution))
        self.assertTrue(pd.isna(result.execution))
        self.assertTrue(pd.isna(result.remaining))

    def test_parser_rejects_bad_number_and_missing_formula_cache(self):
        formula, cached = workbook_pair()
        cached.put(2, 4, "плохое число")
        with self.assertRaisesRegex(ValueError, "некорректное число"):
            self.parse(formula, cached)
        formula, cached = workbook_pair()
        formula.put(2, 5, "=1+2")
        cached.put(2, 5, None)
        with self.assertRaisesRegex(ValueError, "Пересохраните"):
            self.parse(formula, cached)

    def test_parser_rejects_duplicate_office_month(self):
        formula, cached = workbook_pair()
        for sheet in [formula, cached]:
            row = sheet.max_row + 1
            for col, value in [(2, "ЭТМ А"), (3, "январь"), (4, 100), (5, 50)]:
                sheet.put(row, col, value)
        with self.assertRaisesRegex(ValueError, "повторяются"):
            self.parse(formula, cached)

    def test_potential_is_one_common_snapshot_without_fallback(self):
        rows = pd.DataFrame({"office": ["А", "А", "Б", "Б"], "quarter": [1]*4,
            "month": [1, 2, 1, 2], "plan": [100]*4, "actual": [20, 40, 10, 30],
            "potential": [900., 0., 700., None]})
        snapshot = potential_snapshot(rows, 1, [1, 2])
        self.assertEqual(snapshot, 2)
        summary = office_summary(rows, snapshot)
        self.assertEqual(summary.loc["А", "potential"], 0)
        self.assertTrue(pd.isna(summary.loc["Б", "potential"]))
        self.assertEqual(summary.loc["А", "expected"], 60)
        self.assertEqual(summary.loc["А", "expected_execution"], 30)
        self.assertEqual(potential_snapshot(rows, 1, [1]), 1)

    def test_weekly_only_app_and_independent_filters(self):
        formula, cached = workbook_pair()
        data = self.parse(formula, cached)
        source = '''
import runpy
import streamlit as st
from unittest.mock import patch
st.session_state.setdefault('weekly_bytes', b'fixture')
with patch('tabs.tab_weekly._read_weekly',return_value=st.session_state['fixture']):
    runpy.run_path(APP,run_name='__main__')
'''.replace("APP", repr(str(Path(__file__).resolve().parents[1] / "app.py")))
        app = AppTest.from_string(source, default_timeout=30)
        app.session_state["fixture"] = data
        app.run()
        self.assertFalse(app.exception, app.exception)
        weekly = next(t for t in app.tabs if t.label == "📋 Еженедельная отчетность")
        self.assertEqual([t.label for t in weekly.tabs], ["Обзор", "По офисам", "Исходные данные"])
        self.assertEqual(metric_value(weekly.tabs[0], "План"), "200")
        self.assertEqual(metric_value(weekly.tabs[0], "Факт"), "100")
        self.assertEqual(metric_value(weekly.tabs[0], "Ожидаемое выполнение"), "53")
        app.multiselect(key="weekly_filter_networks").set_value(["ЭТМ"]).run()
        self.assertFalse(app.exception, app.exception)
        self.assertEqual(app.multiselect(key="weekly_filter_offices").value, ["ЭТМ А"])
        weekly = next(t for t in app.tabs if t.label == "📋 Еженедельная отчетность")
        self.assertEqual(metric_value(weekly.tabs[0], "План"), "200")
        self.assertEqual(metric_value(weekly.tabs[0], "Факт"), "100")
        self.assertIsNone(app.session_state["sales_bytes"])
        self.assertIsNone(app.session_state["etm_bytes"])
        app.multiselect(key="weekly_filter_networks").set_value(["ЭТМ", "Русский Свет"]).run()
        self.assertEqual(len(app.multiselect(key="weekly_filter_offices").value), 2)
        app.button(key="clear_weekly").click().run()
        self.assertIsNone(app.session_state["weekly_bytes"])
        self.assertFalse(app.exception, app.exception)

    def test_network_percentages_keep_values_and_supported_colors_in_both_themes(self):
        formula, cached = workbook_pair()
        data = self.parse(formula, cached)
        network = data["networks"]
        network.loc[(network.network == "Русский Свет") & (network.region == "Север") &
                    (network.month == 2), "potential"] = 400.
        source = '''
import streamlit as st
from types import SimpleNamespace
from unittest.mock import patch
from tabs import tab_weekly
data = st.session_state['fixture']
with patch('tabs.tab_weekly.st.context', SimpleNamespace(theme=SimpleNamespace(type=st.session_state['theme']))):
    tab_weekly.render({'data': data, 'quarter': 1, 'months': [1, 2],
        'offices': data['offices'].office.unique().tolist(),
        'networks': data['offices'].network.unique().tolist(), 'filename': 'fixture.xlsx'})
'''
        for theme in ["light", "dark"]:
            with self.subTest(theme=theme):
                app = AppTest.from_string(source, default_timeout=30)
                app.session_state["fixture"] = data
                app.session_state["theme"] = theme
                app.run()
                self.assertFalse(app.exception, app.exception)
                tables = [t for t in app.dataframe if t.value.index.name == "Регион" and
                          "Ожидаемое выполнение, %" in t.value.columns]
                self.assertEqual(len(tables), 2)
                for table in tables:
                    self.assertEqual(table.value["Выполнение, %"].tolist(), [50., 50.])
                    self.assertFalse(table.value[["Выполнение, %", "Ожидаемое выполнение, %"]].isna().any().any())
                    self.assertNotIn("light-dark", table.proto.arrow_data.styler.styles)
                    self.assertIn("#ff858d" if theme == "dark" else "#a92735", table.proto.arrow_data.styler.styles)
                rs = tables[0]
                self.assertAlmostEqual(rs.value.loc["Юг", "Ожидаемое выполнение, %"], 53.)
                self.assertAlmostEqual(rs.value.loc["Север", "Ожидаемое выполнение, %"], 110.)
                self.assertIn("#6bd4a5" if theme == "dark" else "#087f5b", rs.proto.arrow_data.styler.styles)
