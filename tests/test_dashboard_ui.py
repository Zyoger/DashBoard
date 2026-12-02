from unittest import TestCase
from unittest.mock import patch
import json

import plotly.graph_objects as go
from streamlit.testing.v1 import AppTest
import dashboard_ui as ui


class DashboardUiTests(TestCase):
    def test_money_formats_millions_without_changing_small_numbers_to_zero(self):
        self.assertEqual(ui.money(1_068_900_000), "1 068.9 млн")
        self.assertEqual(ui.money(800), "0.0008 млн")
        self.assertEqual(ui.money(None), "—")
        self.assertEqual(ui.money(float("nan")), "—")

    def test_status_requires_a_valid_plan(self):
        self.assertTrue(ui.meets_plan(100, 100))
        self.assertFalse(ui.meets_plan(99, 100))
        self.assertIsNone(ui.meets_plan(100, 0))
        self.assertIsNone(ui.meets_plan(float("nan"), 100))
        self.assertIsNone(ui.positive(None))

    def test_chart_preserves_data_and_disables_wheel_zoom(self):
        fig = go.Figure(go.Bar(x=["А", "Б"], y=[20, 40]))
        before = json.loads(fig.to_json())["data"]
        with patch.object(ui, "st") as mock:
            ui.chart(fig, key="check", config={"displaylogo": False, "scrollZoom": True})
        self.assertEqual(before, json.loads(fig.to_json())["data"])
        self.assertFalse(mock.plotly_chart.call_args.kwargs["config"]["scrollZoom"])
        self.assertFalse(mock.plotly_chart.call_args.kwargs["config"]["displaylogo"])

    def test_notes_are_last_and_do_not_leak_between_reports(self):
        source = '''
import streamlit as st
import dashboard_ui as ui
@ui.report
def first():
    overview, sources = st.tabs(["Обзор А", "Источники А"])
    with overview:
        ui.metric("Факт <А>", 2000000, kind="money", good=False)
        ui.note("Пояснение А")
    with sources:
        ui.render_notes()
@ui.report
def second():
    overview, sources = st.tabs(["Обзор Б", "Источники Б"])
    with overview:
        ui.note("Пояснение Б")
    with sources:
        ui.render_notes()
first()
second()
'''
        app = AppTest.from_string(source, default_timeout=30).run()
        self.assertFalse(app.exception, app.exception)
        self.assertEqual([m.value for m in app.tabs[1].markdown], ["Пояснение А"])
        self.assertEqual([m.value for m in app.tabs[3].markdown], ["Пояснение Б"])
        self.assertFalse(app.tabs[0].caption)
        card = app.tabs[0].get("html")[0].proto.body
        self.assertIn("Факт &lt;А&gt;", card)
        self.assertIn("2.0 млн", card)
        self.assertIn("dashboard-kpi-bad", card)
