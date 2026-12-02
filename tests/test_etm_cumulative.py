from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from tabs.tab_etm import (
    _cumulative_dimension_execution, LBL_CUM_FACT_CURR, LBL_CUM_PLAN_CURR,
    _render_cumulative_dimensions,
)


class EtmCumulativeExecutionTests(TestCase):
    def test_individual_plan_marks_use_full_period_and_match_category_order(self):
        rows = pd.DataFrame({"Товарная категория": ["А", "Б"],
                             "Факт_2_2026": [10, 90], "План_2_2026": [20, 30],
                             "Факт_3_2026": [30, 30], "План_3_2026": [60, 370]})
        context = {"period_start": 2, "period_end": 3,
                   "overview_dimensions": {"Товарная категория": (rows, [2, 3])}}
        with patch("tabs.tab_etm.st") as ui, patch("dashboard_ui.st", new=ui):
            _render_cumulative_dimensions(context)
        figure = ui.plotly_chart.call_args.args[0]
        fact, plan = figure.data
        self.assertEqual(list(fact.x), ["Б", "А"])
        self.assertEqual(list(plan.x), list(fact.x))
        self.assertEqual(list(fact.y), [120, 40])
        self.assertEqual(list(plan.y), [400, 80])
        self.assertEqual(plan.marker.symbol, "line-ew")
        self.assertEqual(plan.mode, "markers")
        self.assertEqual(list(fact.customdata[:, 2]), ["30.0%", "50.0%"])
        self.assertFalse(figure.layout.shapes)

    def test_specialization_chart_excludes_empty_labels_and_empty_values(self):
        names = [None, "", "\u200b", "( Пусто )", "[Не указано]", "Без специализации",
                 "nan", "—", "Без оборота", "Без плана", "Нет продаж", "Кабель"]
        rows = pd.DataFrame({"Специализация": names,
                             "Факт_2_2026": [10] * 8 + [0, 30, 0, 50],
                             "План_2_2026": [20] * 8 + [0, 0, 100, 100]})
        context = {"period_start": 2, "period_end": 2,
                   "overview_dimensions": {"Специализация": (rows, [2])}}
        with patch("tabs.tab_etm.st") as ui, patch("dashboard_ui.st", new=ui):
            _render_cumulative_dimensions(context)
        self.assertEqual(ui.plotly_chart.call_count, 1)
        figure = ui.plotly_chart.call_args.args[0]
        self.assertEqual(list(figure.data[0].x), ["Кабель", "Нет продаж"])
        self.assertEqual(list(figure.data[0].y), [50, 0])
        self.assertEqual(list(figure.layout.xaxis.categoryarray), ["Кабель", "Нет продаж"])

    def test_sums_offices_before_dividing_and_starts_at_selected_month(self):
        rows = pd.DataFrame({
            "Товарная категория": ["А", "А", "Б"],
            "Факт_1_2026": [999, 999, 999], "План_1_2026": [1, 1, 1],
            "Факт_2_2026": [10, 90, 50], "План_2_2026": [20, 180, 25],
            "Факт_3_2026": [30, 70, 0], "План_3_2026": [40, 60, 75],
        })
        result = _cumulative_dimension_execution(rows, "Товарная категория", [3, 2])
        category = result[result["Товарная категория"] == "А"]
        self.assertEqual(category["Месяц"].tolist(), ["Февраль", "Март"])
        self.assertEqual(category[LBL_CUM_FACT_CURR].tolist(), [100, 200])
        self.assertEqual(category[LBL_CUM_PLAN_CURR].tolist(), [200, 300])
        self.assertAlmostEqual(category.iloc[-1]["Выполнение, %"], 200 / 300 * 100)
        other = result[result["Товарная категория"] == "Б"]
        self.assertEqual(other["Выполнение, %"].tolist(), [200, 50])

    def test_zero_plan_is_undefined_then_recovers(self):
        rows = pd.DataFrame({"Специализация": ["С"],
                             "Факт_2_2026": [20], "План_2_2026": [0],
                             "Факт_3_2026": [30], "План_3_2026": [100]})
        result = _cumulative_dimension_execution(rows, "Специализация", [2, 3])
        self.assertTrue(pd.isna(result.iloc[0]["Выполнение, %"]))
        self.assertEqual(result.iloc[1]["Выполнение, %"], 50)

    def test_empty_source_has_no_series(self):
        rows = pd.DataFrame(columns=["Специализация", "Факт_1_2026", "План_1_2026"])
        self.assertTrue(_cumulative_dimension_execution(rows, "Специализация", [1]).empty)
