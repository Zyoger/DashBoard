import re
import json
from html import unescape
from unittest import TestCase

from streamlit.testing.v1 import AppTest


SOURCE = '''
import pandas as pd
import streamlit as st
from rs_plans import COLUMNS
from tabs.tab_dynamics import _render_summary
from tabs.tab_rs import _store_quarterly_plans

rows = []
for dist, city, amounts in [
    ('ЭТМ', 'Тверь', (5000, 7000)), ('ЭТМ', 'Тула', (1000, 2000)),
    ('ЭТМ', 'Рязань', (100, 200)), ('Русский Свет', 'Тверь', (150, 450)),
    ('Русский Свет', 'Москва', (300, 600)), ('Другой', 'Казань', (9000, 9000)),
]:
    for year in (2025, 2026):
        for month, amount in enumerate(amounts, 1):
            rows.append({'Дистрибьютор': dist, 'Город': city, 'Год': year,
                         'Месяц': month, 'Сумма_без_НДС': amount if year == 2026 else amount / 2})
sales = pd.DataFrame(rows)
etm = pd.DataFrame([
    {'ОП': op, 'Макрорегион ДКС': region, 'ПОК': 'DKC (138+2572)', 'Тип подразделения': 'ОП',
     'Факт_1_2026': f1, 'Факт_2_2026': f2, 'План_1_2026': p1, 'План_2_2026': p2}
    for op, region, f1, f2, p1, p2 in [
        ('Тверь ОП1', 'Центр (ЦО)', 100, 200, 200, 200),
        ('Тверь ОП2', 'Центр (ЦО)', 60, 30, 100, 100),
        ('Тула ОП1', 'Центр (ЦО)', 600, 900, 300, 300),
        ('Тула ОП1', 'Другой регион', 999, 999, 1, 1),
    ]
])
if not st.session_state.get('no_plan', False):
    _store_quarterly_plans(pd.DataFrame([
        ['Тверь', 2026, 1, 900], ['Москва', 2026, 1, 1800],
    ], columns=COLUMNS), ['Тверь', 'Москва'])
else:
    st.session_state.pop('rs_plans_by_year', None)
    etm = None
if st.session_state.get('only_last_etm_month', False):
    etm = etm.drop(columns=['План_1_2026'])
_render_summary({'base': sales, 'base_year': 2025, 'curr_year': 2026,
                 'etm_summary_source': etm})
'''


def summary_markup(app):
    assert not app.exception, [exception.message for exception in app.exception]
    component = app.get('bidi_component')[0]
    return json.loads(component.proto.json)['markup']


def summary_rows(app):
    html = summary_markup(app)
    headings = [unescape(value) for value in re.findall(r'<th\b[^>]*>(.*?)</th>', html)]
    rows = []
    for row in re.findall(r'<tr>(.*?)</tr>', html, re.S):
        cells = [unescape(re.sub(r'<button\b[^>]*>.*?</button>', '', value)).strip()
                 for value in re.findall(r'<td\b[^>]*>(.*?)</td>', row)]
        if cells:
            rows.append(dict(zip(headings, cells)))
    return headings, rows


class DynamicsSummaryTests(TestCase):
    def test_city_groups_collapse_independently_and_keep_totals(self):
        source = SOURCE.replace('_render_summary({', '''
from tabs.tab_dynamics import _apply_summary_toggle
if st.session_state.get('hide_etm', False):
    sales = sales[sales['Дистрибьютор'] != 'ЭТМ']
if st.session_state.get('test_toggle'):
    _apply_summary_toggle(st.session_state.pop('test_toggle'), sales['Дистрибьютор'].unique())
_render_summary({''')
        app = AppTest.from_string(source, default_timeout=30).run()
        original = summary_rows(app)[1]
        totals = [row for row in original if not row['Наименование'].startswith('└')]
        self.assertEqual(set(re.findall(r'data-distributor="([^"]+)"', summary_markup(app))),
                         {'Другой', 'Русский Свет', 'ЭТМ'})

        def toggle(distributor, expand):
            app.session_state['test_toggle'] = {'distributor': distributor, 'expand': expand}
            app.run()

        def assert_button(distributor, expanded):
            mark = f'data-distributor="{distributor}" aria-expanded="{str(expanded).lower()}"'
            symbol = '−' if expanded else '+'
            self.assertRegex(summary_markup(app), re.escape(mark) + r'[^>]*>' + re.escape(symbol) + '</button>')

        assert_button('ЭТМ', True)
        toggle('ЭТМ', False)
        assert_button('ЭТМ', False)
        self.assertEqual([row['Наименование'] for row in summary_rows(app)[1]],
                         ['Другой', '└ Казань', 'ЭТМ', 'Русский Свет', '└ Москва', '└ Тверь', 'ИТОГО'])
        self.assertEqual([row for row in summary_rows(app)[1] if not row['Наименование'].startswith('└')], totals)

        # Изменение фильтра и возвращение дистрибьютора сохраняет его состояние.
        app.session_state['hide_etm'] = True
        app.run()
        app.session_state['hide_etm'] = False
        app.run()
        assert_button('ЭТМ', False)
        app.selectbox(key='dynamics_summary_dist_sort').select('Выполнение плана — накопительно').run()
        self.assertEqual([row['Наименование'] for row in summary_rows(app)[1]],
                         ['ЭТМ', 'Русский Свет', '└ Москва', '└ Тверь', 'Другой', '└ Казань', 'ИТОГО'])

        app.button(key='dynamics_summary_collapse_all').click().run()
        self.assertEqual([row['Наименование'] for row in summary_rows(app)[1]],
                         ['ЭТМ', 'Русский Свет', 'Другой', 'ИТОГО'])
        toggle('ЭТМ', True)
        assert_button('ЭТМ', True)
        self.assertEqual([row['Наименование'] for row in summary_rows(app)[1]],
                         ['ЭТМ', '└ Тверь', '└ Тула', '└ Рязань', 'Русский Свет', 'Другой', 'ИТОГО'])
        app.button(key='dynamics_summary_expand_all').click().run()
        self.assertEqual(len(summary_rows(app)[1]), len(original))

    def test_plan_sort_preserves_hierarchy_and_puts_missing_values_last(self):
        source = SOURCE.replace("100, 200, 200, 200)", "2000, 200, 200, 200)")
        app = AppTest.from_string(source, default_timeout=30).run()

        def names():
            return [row['Наименование'] for row in summary_rows(app)[1]]

        self.assertEqual(names(), ['Другой', '└ Казань', 'ЭТМ', '└ Тверь', '└ Тула',
                                   '└ Рязань', 'Русский Свет', '└ Москва', '└ Тверь', 'ИТОГО'])
        app.selectbox(key='dynamics_summary_dist_sort').select('Выполнение плана — накопительно')
        app.selectbox(key='dynamics_summary_city_sort').select('Выполнение плана — накопительно').run()
        self.assertEqual(names(), ['ЭТМ', '└ Тверь', '└ Тула', '└ Рязань', 'Русский Свет',
                                   '└ Тверь', '└ Москва', 'Другой', '└ Казань', 'ИТОГО'])
        app.selectbox(key='dynamics_summary_city_sort').select('Выполнение плана — последний месяц').run()
        self.assertEqual(names(), ['ЭТМ', '└ Тула', '└ Тверь', '└ Рязань', 'Русский Свет',
                                   '└ Тверь', '└ Москва', 'Другой', '└ Казань', 'ИТОГО'])
        app.selectbox(key='dynamics_summary_dist_direction').select('По возрастанию')
        app.selectbox(key='dynamics_summary_city_direction').select('По возрастанию').run()
        self.assertEqual(names(), ['Русский Свет', '└ Москва', '└ Тверь', 'ЭТМ', '└ Тверь',
                                   '└ Тула', '└ Рязань', 'Другой', '└ Казань', 'ИТОГО'])

    def test_dynamics_sort_uses_selected_period_independently_at_each_level(self):
        source = SOURCE.replace('_render_summary({', '''
for dist, city, first, last in [
    ('ЭТМ', 'Тверь', 2500, 3500), ('ЭТМ', 'Тула', 1500, 500),
    ('ЭТМ', 'Рязань', 100, 400), ('Русский Свет', 'Тверь', 1000, 100),
    ('Русский Свет', 'Москва', 100, 300), ('Другой', 'Казань', 9000, 3000),
]:
    for month, amount in enumerate((first, last), 1):
        sales.loc[(sales['Год'] == 2025) & (sales['Дистрибьютор'] == dist)
                  & (sales['Город'] == city) & (sales['Месяц'] == month), 'Сумма_без_НДС'] = amount
_render_summary({''')
        app = AppTest.from_string(source, default_timeout=30).run()
        app.selectbox(key='dynamics_summary_dist_sort').select('Динамика — накопительно')
        app.selectbox(key='dynamics_summary_city_sort').select('Динамика — последний месяц').run()
        self.assertEqual([row['Наименование'] for row in summary_rows(app)[1]],
                         ['ЭТМ', '└ Тула', '└ Тверь', '└ Рязань', 'Другой', '└ Казань',
                          'Русский Свет', '└ Тверь', '└ Москва', 'ИТОГО'])
        app.selectbox(key='dynamics_summary_dist_sort').select('Динамика — последний месяц')
        app.selectbox(key='dynamics_summary_city_sort').select('Динамика — накопительно')
        app.selectbox(key='dynamics_summary_city_direction').select('По возрастанию').run()
        self.assertEqual([row['Наименование'] for row in summary_rows(app)[1]],
                         ['Другой', '└ Казань', 'Русский Свет', '└ Тверь', '└ Москва',
                          'ЭТМ', '└ Рязань', '└ Тула', '└ Тверь', 'ИТОГО'])

    def test_execution_uses_source_amounts_and_weighted_totals(self):
        app = AppTest.from_string(SOURCE, default_timeout=30).run()
        _, rows = summary_rows(app)
        annual = 'Выполнение плана 2026, %'
        monthly = 'Выполнение плана Фев 2026, %'
        parent = None
        actual = {}
        for row in rows:
            name = row['Наименование']
            if name.startswith('└'):
                name = (parent, name[1:].strip())
            else:
                parent = name
            actual[name] = (row[annual], row[monthly])
        self.assertEqual(actual['ЭТМ'], ('157.5%', '188.3%'))
        self.assertEqual(actual[('ЭТМ', 'Тверь')], ('65.0%', '76.7%'))
        self.assertEqual(actual[('ЭТМ', 'Тула')], ('250.0%', '300.0%'))
        self.assertEqual(actual[('ЭТМ', 'Рязань')], ('—', '—'))
        self.assertEqual(actual['Русский Свет'], ('83.3%', '116.7%'))
        self.assertEqual(actual[('Русский Свет', 'Тверь')], ('100.0%', '150.0%'))
        self.assertEqual(actual['Другой'], ('—', '—'))
        self.assertEqual(actual['ИТОГО'], ('113.0%', '145.3%'))

    def test_column_groups_toggle_independently_and_restore(self):
        app = AppTest.from_string(SOURCE, default_timeout=30).run()
        original, _ = summary_rows(app)
        for key, prefix in [('shipments', 'Отгрузки '), ('shares', 'Доля '), ('execution', 'Выполнение плана ')]:
            app.checkbox(key=f'dynamics_summary_{key}').set_value(False).run()
            headings, _ = summary_rows(app)
            self.assertFalse(any(name.startswith(prefix) for name in headings))
        self.assertEqual(headings, ['Наименование', 'Изменение, руб.', 'Динамика, %',
                                   'Изменение мес., руб.', 'Динамика мес., %'])
        for key in ('shipments', 'shares', 'execution'):
            app.checkbox(key=f'dynamics_summary_{key}').set_value(True)
        app.run()
        self.assertEqual(summary_rows(app)[0], original)

    def test_missing_sources_or_months_are_not_zero_execution(self):
        app = AppTest.from_string(SOURCE, default_timeout=30)
        app.session_state['no_plan'] = True
        _, rows = summary_rows(app.run())
        for row in rows:
            self.assertEqual(row['Выполнение плана 2026, %'], '—')
            self.assertEqual(row['Выполнение плана Фев 2026, %'], '—')
        app.session_state['no_plan'] = False
        app.session_state['only_last_etm_month'] = True
        _, rows = summary_rows(app.run())
        etm = next(row for row in rows if row['Наименование'] == 'ЭТМ')
        self.assertEqual(etm['Выполнение плана 2026, %'], '—')
        self.assertEqual(etm['Выполнение плана Фев 2026, %'], '188.3%')

    def test_named_office_does_not_include_other_offices_in_same_city(self):
        source = SOURCE.replace("('ЭТМ', 'Тверь', (5000, 7000))",
                                "('ЭТМ', 'Тверь ОП1', (5000, 7000))")
        _, rows = summary_rows(AppTest.from_string(source, default_timeout=30).run())
        office = next(row for row in rows if row['Наименование'] == '└ Тверь ОП1')
        self.assertEqual(office['Выполнение плана 2026, %'], '75.0%')
        self.assertEqual(office['Выполнение плана Фев 2026, %'], '100.0%')
