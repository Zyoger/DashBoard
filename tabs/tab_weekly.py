"""Еженедельная отчетность: независимые фильтры, согласованный интерфейс."""
from itertools import count
from html import escape
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import dashboard_ui as ui
from weekly_analytics import parse_weekly, potential_snapshot, office_summary, report_summary, MONTHS, OFFER_WEIGHT

WEIGHTED_OFFER_LABEL = f"{OFFER_WEIGHT:.0%} предложения без выкупа"
FACT, POT, PLAN = "#4F46E5", "#0D9488", "#B45309"

@st.cache_data(show_spinner="Читаю еженедельную отчетность…")
def _read_weekly(payload):
    """Схема 2: включает отдельные месячные итоги «Регион ЦО»."""
    parsed = parse_weekly(payload)
    return parsed


def reset_filters():
    for key in list(st.session_state):
        if key.startswith("weekly_filter_"):
            st.session_state.pop(key, None)


def clear_source():
    reset_filters()
    st.session_state["weekly_bytes"] = None
    st.session_state.pop("weekly_file_uploader", None)
    st.session_state.pop("weekly_filename", None)


def _reset_offices():
    st.session_state.pop("weekly_filter_offices", None)


def _multi(label, options, key, **kwargs):
    options = list(options)
    if key not in st.session_state:
        st.session_state[key] = options
    else:
        st.session_state[key] = [v for v in st.session_state[key] if v in options]
    return st.multiselect(label, options, key=key, **kwargs)


def sidebar_filters(payload, filename):
    if payload is None:
        return None
    try:
        data = _read_weekly(payload)
    except Exception as exc:
        st.error(f"Не удалось прочитать еженедельную отчетность: {exc}")
        return {"error": str(exc)}
    source = data["offices"]
    quarters = sorted(source.quarter.unique().tolist())
    key = "weekly_filter_quarter"
    if st.session_state.get(key) not in quarters:
        st.session_state[key] = quarters[-1]
    quarter = st.selectbox("Квартал", quarters, key=key, format_func=lambda q: f"{q} квартал")
    available = sorted(source.loc[source.quarter == quarter, "month"].unique())
    months = _multi("Месяцы", available, f"weekly_filter_months_{quarter}", format_func=lambda m: MONTHS[m-1])
    networks = _multi("Дистрибьюторы", sorted(source.network.unique()), "weekly_filter_networks", on_change=_reset_offices)
    options = sorted(source.loc[(source.quarter == quarter) & source.network.isin(networks), "office"].unique())
    offices = _multi("Офисы и партнеры", options, "weekly_filter_offices")
    st.button("Сбросить фильтры отчетности", key="weekly_reset", on_click=reset_filters)
    return {"data": data, "quarter": quarter, "months": months, "offices": offices,
            "networks": networks, "filename": filename}


@ui.report
def render(ctx):
    st.title("Еженедельная отчетность")
    if not ctx:
        st.info("Загрузите файл еженедельной отчетности (.xlsx) в боковой панели.")
        return
    if ctx.get("error"):
        st.error(f"Не удалось подготовить отчет: {ctx['error']}")
        return
    data = ctx["data"]
    source, region_source, network_source = data["offices"], data["regions"], data["networks"]
    quarter, months = ctx["quarter"], ctx["months"]
    offices, networks = ctx["offices"], ctx["networks"]
    office_regions = source.loc[source.quarter == quarter].drop_duplicates("office").set_index("office").region.to_dict()
    metric_ids = count()
    frame = source.loc[(source.quarter == quarter) & source.month.isin(months) & source.office.isin(offices) & source.network.isin(networks)].copy()
    if frame.empty:
        st.info("По выбранным фильтрам нет данных. Выберите месяцы и офисы для просмотра.")
        return
    potential_month = potential_snapshot(source, quarter, months)
    table = office_summary(frame, potential_month)
    totals, monthly_total = report_summary(data, quarter, months, potential_month)
    plan, actual, potential = (totals[c] for c in ["plan", "actual", "potential"])
    money = lambda n: f"{n / 1e6:,.1f} млн".replace(",", " ") if pd.notna(n) else "—"
    overview, details, raw = st.tabs(["Обзор", "По офисам", "Исходные данные"])

    def meets_plan(value, target):
        return None if pd.isna(value) or pd.isna(target) or target <= 0 else value >= target

    st.html("""<style>
        .weekly-status { display: grid; row-gap: 3px; padding-block-end: 6px; }
        .weekly-status-label { font-size: 1rem; line-height: 1.3; }
        .weekly-status-value { font-size: 2rem; font-weight: 600; line-height: 1.15;
                               font-variant-numeric: tabular-nums; }
    </style>""")

    def status_metric(label, value, good=None):
        state = "" if good is None else " dashboard-kpi-good" if good else " dashboard-kpi-bad"
        st.html(f'<div class="weekly-status" role="group" aria-label="{escape(label)}">'
                f'<span class="weekly-status-label">{escape(label)}</span>'
                f'<span class="weekly-status-value{state}">{escape(value)}</span></div>')

    def office_chart(data, key, *, height=None, axis_max=None):
        fig = go.Figure()
        for values, name, color in [(data.actual, "Факт", FACT), (data.potential * OFFER_WEIGHT, WEIGHTED_OFFER_LABEL, POT)]:
            fig.add_bar(y=data.index, x=values, name=name, orientation="h", marker_color=color,
                        hovertemplate="%{y}<br>%{x:,.0f} руб.<extra>%{fullData.name}</extra>")
        fig.add_scatter(y=data.index, x=data.plan, name="План", mode="markers",
                        marker=dict(symbol="line-ns", size=22, color=PLAN, line=dict(color=PLAN, width=3)),
                        hovertemplate="%{y}<br>План: %{x:,.0f} руб.<extra></extra>")
        fig.update_layout(barmode="stack", height=height or max(450,len(data)*33+120),
                           yaxis=dict(autorange="reversed", title=""), xaxis_title="Сумма, руб.",
                           legend=dict(orientation="h", y=1.08), margin=dict(l=5,r=15,t=65,b=30))
        if axis_max is not None:
            fig.update_xaxes(range=[0, axis_max])
        ui.chart(fig, width="stretch", key=key, config={"scrollZoom":False}, alt="Факт и 30% предложения без выкупа по офисам с индивидуальными отметками плана")

    def office_table(data):
        display = data.rename(columns={"plan":"План", "actual":"Факт", "potential":"Потенциал", "execution":"Выполнение, %", "expected":"Ожидаемый итог", "expected_execution":"Ожидаемое выполнение, %", "gap":"До плана по факту", "remaining":"Остаток с потенциалом"})
        display.index.name = "Офис"
        st.dataframe(display, width="stretch", column_config={c:st.column_config.NumberColumn(format="%.1f" if "%" in c else "%.0f") for c in display.columns}, alt="План, факт, актуальный потенциал и ожидаемое выполнение по офисам")

    def region_comparison():
        period = region_source.loc[(region_source.quarter == quarter) & region_source.month.isin(months)]
        summary = period.groupby("region")[["plan", "actual"]].sum(min_count=1).reindex(["Север", "Юг"])
        summary["potential"] = (period.loc[period.month == potential_month].set_index("region").potential
                                 if potential_month is not None else float("nan"))
        summary["execution"] = summary.actual.div(summary.plan.where(summary.plan != 0)).mul(100)
        summary["expected_execution"] = (summary.actual + OFFER_WEIGHT * summary.potential).div(summary.plan.where(summary.plan != 0)).mul(100)
        chart_max = max(summary.plan.max(), (summary.actual + OFFER_WEIGHT * summary.potential.fillna(0)).max(), 1) * 1.15
        st.subheader("Север и Юг — региональные итоги", divider="blue")
        for column, (region, row) in zip(st.columns(2), summary.iterrows()):
            with column, st.container(border=True):
                st.subheader(f":blue[{region}]", divider="gray")
                values_column, chart_column = st.columns([1, 1.3])
                with values_column:
                    rate = row.execution
                    status_metric("Выполнение плана", f"{rate:.1f}%" if pd.notna(rate) else "—", meets_plan(row.actual, row.plan))
                    status_metric("План", money(row.plan))
                    status_metric("Актуальный потенциал", money(row.potential) if pd.notna(row.potential) else "—")
                    expected = row.expected_execution
                    status_metric("Ожидаемое выполнение", f"{expected:.1f}%" if pd.notna(expected) else "—", meets_plan(expected, 100))
                    status_metric("Факт", money(row.actual), meets_plan(row.actual, row.plan))
                fig = go.Figure()
                for value, title, color in [(row.actual, "Факт", FACT), (row.potential * OFFER_WEIGHT, WEIGHTED_OFFER_LABEL, POT)]:
                    fig.add_bar(x=[region], y=[value], name=title, marker_color=color,
                                width=0.5,
                                hovertemplate="%{x}<br>%{y:,.0f} руб.<extra>%{fullData.name}</extra>")
                fig.add_scatter(x=[region], y=[row.plan], name="План", mode="markers",
                                marker=dict(symbol="line-ew", size=50, color=PLAN, line=dict(color=PLAN, width=3)),
                                hovertemplate="%{x}<br>План: %{y:,.0f} руб.<extra></extra>")
                fig.update_layout(barmode="stack", yaxis_title="Сумма, руб.",
                                   yaxis_range=[0, chart_max],
                                   legend=dict(orientation="h", y=1.05, font=dict(size=11)),
                                   margin=dict(l=5, r=5, t=55, b=30))
                with chart_column:
                    ui.chart(fig, width="stretch", height="stretch", key=f"region_comparison_{region}", config={"scrollZoom":False},
                                    alt=f"{region}: факт и 30% предложения без выкупа с отметкой плана; общая шкала двух регионов")

    def network_comparison():
        period = network_source.loc[(network_source.quarter == quarter) & network_source.month.isin(months)]
        summary = period.groupby(["network", "region"])[["plan", "actual"]].sum(min_count=1)
        summary["potential"] = (period.loc[period.month == potential_month].set_index(["network", "region"]).potential
                                 if potential_month is not None else float("nan"))
        summary["execution"] = summary.actual.div(summary.plan.where(summary.plan != 0)).mul(100)
        summary["expected_execution"] = (summary.actual + OFFER_WEIGHT * summary.potential).div(summary.plan.where(summary.plan != 0)).mul(100)
        parts = summary.loc[summary.index.get_level_values("region") != "Всего"]
        chart_max = max(parts.plan.max(), (parts.actual + OFFER_WEIGHT * parts.potential.fillna(0)).max(), 1) * 1.15
        st.subheader("Русский Свет и ЭТМ — итоги и регионы", divider="blue")
        for column, network in zip(st.columns(2), ["Русский Свет", "ЭТМ"]):
            data = summary.loc[network]
            total = data.loc["Всего"]
            with column, st.container(border=True):
                st.subheader(f":blue[{network}]", divider="gray")
                status_metric("Факт по сети", money(total.actual), meets_plan(total.actual, total.plan))
                for col, field, title in zip(st.columns(2), ["plan", "potential"], ["План по сети", "Актуальный потенциал"]):
                    with col:
                        status_metric(title, money(total[field]) if pd.notna(total[field]) else "—")
                for col, field, title in zip(st.columns(2), ["execution", "expected_execution"],
                        ["Выполнение плана", "Ожидаемое выполнение"]):
                    with col:
                        rate = total[field]
                        status_metric(title, f"{rate:.1f}%" if pd.notna(rate) else "—", meets_plan(rate, 100) if total.plan > 0 else None)
                regions = data.reindex(["Юг", "Север"])
                fig = go.Figure()
                for value, title, color in [(regions.actual, "Факт", FACT), (regions.potential * OFFER_WEIGHT, WEIGHTED_OFFER_LABEL, POT)]:
                    fig.add_bar(x=regions.index, y=value, name=title, marker_color=color,
                                hovertemplate="%{x}<br>%{y:,.0f} руб.<extra>%{fullData.name}</extra>")
                fig.add_scatter(x=regions.index, y=regions.plan, name="План", mode="markers",
                                marker=dict(symbol="line-ew", size=35, color=PLAN, line=dict(color=PLAN, width=3)),
                                hovertemplate="%{x}<br>План: %{y:,.0f} руб.<extra></extra>")
                fig.update_layout(barmode="stack", height=370, yaxis_title="Сумма, руб.",
                                   yaxis_range=[0, chart_max], legend=dict(orientation="h", y=1.1),
                                   margin=dict(l=5, r=5, t=55, b=30))
                ui.chart(fig, width="stretch", key=f"network_comparison_{network}", config={"scrollZoom":False},
                                alt=f"{network}: план, факт и 30% предложения без выкупа Юга и Севера")
                display = regions.rename(columns={"plan":"План", "actual":"Факт", "potential":"Потенциал",
                             "execution":"Выполнение, %", "expected_execution":"Ожидаемое выполнение, %"})
                display.index.name = "Регион"
                dark = st.context.theme.type == "dark"
                def rate_color(value):
                    if pd.isna(value):
                        return ""
                    # Таблица рисуется на canvas и принимает конкретный цвет, а не CSS light-dark().
                    color = ("#6bd4a5" if dark else "#087f5b") if value >= 100 else ("#ff858d" if dark else "#a92735")
                    return f"color: {color}"
                styled = display.style.map(rate_color, subset=["Выполнение, %", "Ожидаемое выполнение, %"])
                st.dataframe(styled, width="stretch", column_config={c:st.column_config.NumberColumn(format="%.1f" if "%" in c else "%.0f") for c in display.columns},
                             alt=f"{network}: показатели Севера и Юга")

    with overview:
        st.subheader("Регион ЦО — итоги за выбранный период", divider="blue")
        for col, label, value, kind, good in zip(st.columns(3), ["План", "Факт", "Выполнение плана"], [plan, actual, totals.execution], ["money", "money", "percent"], [None, meets_plan(actual,plan), meets_plan(actual,plan)]):
            with col:
                ui.metric(label, value, kind=kind, good=good)
        for col, label, value, kind, good in zip(st.columns(3), ["Предложение без выкупа", "Ожидаемое выполнение", "Остаток с учетом потенциала"], [potential, totals.expected_execution, totals.remaining], ["money", "percent", "money"], [None, meets_plan(totals.expected_execution, 100), meets_plan(totals.expected, plan)]):
            with col:
                ui.metric(label, value, kind=kind, good=good)
        region_comparison()
        network_comparison()
        st.subheader("Факт, 30% предложения без выкупа и план по офисам", divider="blue")
        all_offices = st.checkbox("Показать все офисы", value=False)
        office_chart(table if all_offices else table.head(15), "overview_offices")
        st.subheader("Динамика региона ЦО по месяцам", divider="blue")
        monthly = monthly_total
        fig=go.Figure()
        for values, name, color in [(monthly.actual, "Факт", FACT), (monthly.potential * OFFER_WEIGHT, WEIGHTED_OFFER_LABEL, POT)]:
            fig.add_bar(x=[MONTHS[m-1] for m in monthly.index], y=values, name=name, marker_color=color)
        fig.add_scatter(x=[MONTHS[m-1] for m in monthly.index], y=monthly.plan, mode="lines+markers", name="План", line=dict(color=PLAN,dash="dot"))
        fig.update_layout(barmode="stack", yaxis_title="Сумма, руб.", legend=dict(orientation="h"), height=380)
        ui.chart(fig, width="stretch", config={"scrollZoom":False}, alt="Помесячные факт, 30% предложения без выкупа и план региона ЦО из итоговых строк Excel")
        with st.expander("Сводная таблица офисов", expanded=False):
            office_table(table)
    with details:
        st.subheader("Контроль выполнения по офисам", divider="blue")
        sort=st.selectbox("Сортировать по", ["plan","actual"], format_func=lambda c:{"plan":"План","actual":"Факт"}[c])
        ordered=table.sort_values(sort,ascending=False)
        areas = {region: ordered.loc[ordered.index.map(office_regions.get) == region]
                 for region in ["Юг", "Север"]}
        chart_height = max(450, max(len(data) for data in areas.values()) * 33 + 120)
        axis_max = max(ordered.plan.max(), (ordered.actual + OFFER_WEIGHT * ordered.potential.fillna(0)).max(), 1) * 1.1
        for column, region in zip(st.columns(2), ["Юг", "Север"]):
            with column:
                st.subheader(f":blue[{region}]", divider="gray")
                if areas[region].empty:
                    st.info("По выбранным фильтрам офисов нет.")
                else:
                    office_chart(areas[region], f"all_offices_{region}", height=chart_height, axis_max=axis_max)
        office_table(ordered)
    with raw:
        st.subheader("Пояснения к отчету")
        st.caption("Верхние общие показатели и месячная динамика берутся из строк «Регион ЦО» исходного Excel. План и факт — сумма этих месячных итогов за выбранный период; потенциал — только актуальный месяц. Они учитывают квартал и месяцы, а не фильтры офисов и дистрибьюторов. Детализация офисов использует их собственные исходные суммы на другой базе и не служит итогом региона.")
        st.caption("Итоги Русского Света и ЭТМ взяты из готовых строк сетей и их регионов квартальных листов Excel. Общая сумма сети не складывается повторно с Севером и Югом. Факт и план — за выбранные месяцы, потенциал — за один актуальный месяц. Блоки сетей учитывают период; фильтры офисов и дистрибьюторов применяются к детализации по офисам. Графики сетей используют одну шкалу.")
        st.caption("В разделе «По офисам» Юг показан слева, Север — справа. Принадлежность офисов определяется отдельно для каждого квартала по формулам региональных итогов Excel. Графики имеют одинаковую шкалу и высоту, учитывают фильтры офисов и выбранную сортировку.")
        st.caption("Цвета показателей: зеленый — факт или ожидаемый итог достиг плана (выполнение от 100%), красный — ниже плана. Остаток с учетом потенциала зеленый при закрытии плана, красный при отставании. План и потенциал сами по себе нейтральны; при отсутствии данных или нулевом плане цветовая оценка не ставится.")
        st.caption("Север и Юг: готовые региональные итоги из строк «Север» и «Юг» квартальных листов Excel. Они учитывают выбранные квартал и месяцы; фильтры дистрибьюторов и офисов относятся к детализации и не изменяют региональные итоги. Коэффициенты исходных формул сохранены; региональные суммы могут отличаться от сумм по офисам. Потенциал взят только за общий актуальный месяц.")
        st.caption("Еженедельная отчетность · отдельный источник")
        st.caption("Данные не связаны с другими разделами Dashboard DKS.")
        st.caption(f"Источник: {ctx['filename']} · Год: {data['year'] or 'не указан в книге'}")
        st.caption(f"{quarter} квартал · {', '.join(MONTHS[m-1].lower() for m in sorted(months))} · {len(table)} офисов в детализации. Общие показатели — итог региона ЦО из Excel.")
        missing_actual = int(frame.actual.isna().sum())
        missing_potential = int(table.potential.isna().sum())
        if missing_actual or missing_potential:
            st.info(f"Не заполнен факт: {missing_actual} из {len(frame)} строк «офис × месяц»; актуальный потенциал отсутствует у {missing_potential} из {len(table)} офисов. Итоги включают только заполненные суммы. План учитывает все выбранные месяцы.")
        if potential_month is not None:
            st.caption(f"Актуальный потенциал: {MONTHS[potential_month-1].lower()}. Потенциалы разных месяцев не складываются; предыдущие значения не подставляются вместо пропусков. Факт и план — за весь выбранный период.")
        else:
            st.caption("За выбранный период нет заполненного снимка потенциала.")
        st.caption("Потенциал очищен от фактических отгрузок. Ожидаемый итог включает факт и 30% предложения без выкупа. Эта же доля показана на графиках. Остаток равен разнице между планом и ожидаемым итогом. При достижении плана остаток равен нулю. Суммы отображаются в рублях.")
        st.caption("В обзоре по умолчанию показаны ТОП-15 офисов по плану; переключатель позволяет показать все выбранные офисы. Общие карточки региона рассчитаны независимо от этого списка.")
        st.caption("На месячном графике показаны исторические снимки потенциала каждого месяца. В показатели выше и таблицы входит только последний актуальный снимок выбранного периода.")
        st.subheader("Данные выбранного периода")
        st.caption("Только месячные строки офисов и партнеров. Квартальные итоги и сводные строки не складываются с деталями.")
        display=frame.copy()
        display["month"]=display.month.map(lambda m:MONTHS[m-1])
        st.dataframe(display.rename(columns={"office":"Офис","network":"Дистрибьютор","quarter":"Квартал","month":"Месяц","plan":"План","actual":"Факт","potential":"Потенциал"}),hide_index=True,width="stretch",alt="Исходные месячные данные выбранного периода")
        st.subheader("Региональные данные из отчета")
        regional = region_source.loc[(region_source.quarter == quarter) & region_source.month.isin(months)].copy()
        regional["month"] = regional.month.map(lambda m: MONTHS[m-1])
        st.dataframe(regional.rename(columns={"region":"Регион","quarter":"Квартал","month":"Месяц","plan":"План","actual":"Факт","potential":"Потенциал"}), width="stretch", hide_index=True,
                     alt="Исходные региональные итоги Север и Юг из квартальных листов")
        st.subheader("Итоги региона ЦО из отчета")
        total_rows = monthly_total.reset_index().copy()
        total_rows["month"] = total_rows.month.map(lambda m: MONTHS[m-1])
        st.dataframe(total_rows.rename(columns={"month":"Месяц", "plan":"План", "actual":"Факт", "potential":"Потенциал"}),
                     width="stretch", hide_index=True, alt="Исходные месячные итоги региона ЦО, используемые в общих показателях")
