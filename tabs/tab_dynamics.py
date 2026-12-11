import streamlit as st
import dashboard_ui as ui
import pandas as pd
import plotly.graph_objects as go
from io import BytesIO
from html import escape
from uuid import uuid4
import re

from tabs.tab_etm import CURR_YEAR as ETM_CURR_YEAR

# Вариант 3 «Индиго и медный» (см. CHART_PALETTES.md).
COLOR_BASE = "#94A3B8"
COLOR_CURR = "#4F46E5"
COLOR_PLAN = "#B45309"

MONTH_NAMES = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн",
               "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"]

_SUMMARY_TABLE = st.components.v2.component(
    "dks_dynamics_summary_table",
    html="""
    <div class="dks-summary-inline"><div class="dks-summary-table"></div></div>
    <dialog class="dks-summary-fullscreen" aria-label="Сводная таблица — полноэкранный режим">
        <div class="dks-summary-fullscreen-header">
            <strong>Сводная таблица</strong>
            <button type="button" class="dks-summary-view-button dks-summary-close">Закрыть (Esc)</button>
        </div>
        <div class="dks-summary-fullscreen-content"></div>
    </dialog>
    """,
    css="""
    .dks-summary-view-button {
        border: 1px solid var(--st-border-color, #94A3B8);
        border-radius: var(--st-button-radius, .5rem);
        padding: .45rem .8rem; font: inherit; color: var(--st-text-color);
        background: var(--st-background-color); cursor: pointer;
    }
    .dks-summary-view-button:hover { border-color: var(--st-primary-color); color: var(--st-primary-color); }
    .dks-summary-view-button:focus-visible { outline: 2px solid var(--st-primary-color); outline-offset: 2px; }
    .dks-summary-fullscreen {
        position: fixed; inset: 0; width: 100vw; height: 100dvh;
        max-width: none; max-height: none; margin: 0; border: 0;
        padding: 12px; box-sizing: border-box; overflow: hidden;
        background: var(--st-background-color); color: var(--st-text-color);
    }
    .dks-summary-fullscreen[open] { display: flex; flex-direction: column; gap: 10px; }
    .dks-summary-fullscreen-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex: 0 0 auto; }
    .dks-summary-fullscreen-content { flex: 1 1 auto; min-height: 0; min-width: 0; display: flex; }
    .dks-summary-fullscreen-content > .dks-summary-table { max-height: none; min-height: 0; min-width: 0; flex: 1 1 auto; }
    .dks-summary-fullscreen .dks-summary-table table { min-width: 100%; }
    .dks-summary-table { max-width: 100%; max-height: min(70vh, 760px); overflow: auto; }
    .dks-summary-table thead th { position: sticky; top: 0; z-index: 3; }
    .dks-summary-table th:first-child, .dks-summary-table td:first-child {
        position: sticky; left: 0; z-index: 2;
        box-shadow: 2px 0 0 var(--st-border-color, #94A3B8);
    }
    .dks-summary-table thead th:first-child { z-index: 4; }
    .dks-summary-toggle {
        display: inline-flex; align-items: center; justify-content: center;
        width: 22px; height: 22px; margin-right: 7px; padding: 0;
        vertical-align: middle; font: 600 16px/1 Arial, sans-serif;
        color: inherit; background: transparent; cursor: pointer;
        border: 1px solid currentColor; border-radius: 4px;
    }
    .dks-summary-toggle:hover { background: var(--st-secondary-background-color); }
    .dks-summary-toggle:focus-visible { outline: 2px solid var(--st-primary-color); outline-offset: 2px; }
    .dks-summary-toggle:disabled { cursor: wait; opacity: .65; }
    """,
    js="""
    export default function ({data, parentElement, setTriggerValue}) {
        const root = parentElement.querySelector('.dks-summary-table');
        const inline = parentElement.querySelector('.dks-summary-inline');
        const dialog = parentElement.querySelector('.dks-summary-fullscreen');
        const fullscreenContent = parentElement.querySelector('.dks-summary-fullscreen-content');
        const closeButton = parentElement.querySelector('.dks-summary-close');
        if (!root || !inline || !dialog || !fullscreenContent || !closeButton) return;

        function moveTable(target) {
            const left = root.scrollLeft;
            const top = root.scrollTop;
            target.append(root);
            root.scrollLeft = left;
            root.scrollTop = top;
        }
        function closeFullscreen() {
            if (root.parentElement !== inline) moveTable(inline);
            if (dialog.open) dialog.close();
        }
        function openFullscreen() {
            if (dialog.open) return;
            dialog.showModal();
            moveTable(fullscreenContent);
            closeButton.focus({preventScroll: true});
        }
        closeButton.onclick = closeFullscreen;
        dialog.oncancel = (event) => {
            event.preventDefault();
            closeFullscreen();
        };
        dialog.onclose = () => {
            if (root.parentElement !== inline) moveTable(inline);
        };

        const scrollLeft = root.scrollLeft;
        const scrollTop = root.scrollTop;
        root.innerHTML = data?.markup ?? '';
        root.scrollLeft = scrollLeft;
        root.scrollTop = scrollTop;
        for (const button of root.querySelectorAll('button.dks-summary-toggle')) {
            button.onclick = () => {
                button.disabled = true;
                setTriggerValue('toggle', {
                    distributor: button.dataset.distributor,
                    expand: button.getAttribute('aria-expanded') !== 'true',
                });
            };
        }
        if (data?.fullscreen_request && dialog.dataset.openRequest !== data.fullscreen_request) {
            dialog.dataset.openRequest = data.fullscreen_request;
            openFullscreen();
        }
    }
    """,
)


def fmt_rub(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def _common_months(df, y1, y2):
    m1 = set(df.loc[df["Год"] == y1, "Месяц"].dropna().astype(int))
    m2 = set(df.loc[df["Год"] == y2, "Месяц"].dropna().astype(int))
    if m1 and m2:
        return sorted(m1 & m2)
    return sorted(m1 | m2)


def _plan_total(plans, year_):
    if plans.empty:
        return 0.0
    p = plans[plans["Год"] == year_]
    return float(p["План_без_НДС"].fillna(0).sum())


def _plan_by_quarter(plans, year_):
    if plans.empty:
        return None
    p = (plans[plans["Год"] == year_]
         .groupby("Квартал", as_index=False)["План_без_НДС"].sum()
         .rename(columns={"План_без_НДС": "План"}))
    return p if not p.empty else None


def _normalized_name(value):
    return " ".join(str(value).casefold().split())


def _office_city(value):
    """Название города без суффикса офиса ЭТМ (например, Тверь ОП1)."""
    return re.sub(r"\s+оп\s*(?:№\s*)?\d*$", "", _normalized_name(value))


def _summary_plan_amounts(grouped, curr_year, months, etm, rs_plan, col_curr, col_m_curr):
    """Факт и план по строкам сводной; отсутствующий источник остаётся NaN.

    ЭТМ использует собственные суммы факта и плана, РС — факт из Аналайзера
    и месячный план филиалов, сохранённый в разделе «План».
    """
    result = pd.DataFrame(index=grouped.index, columns=[
        "fact", "plan", "month_fact", "month_plan",
    ], dtype=float)
    dist_names = grouped["Дистрибьютор"].map(_normalized_name)

    if rs_plan is not None and not rs_plan.empty:
        rs_indices = grouped.index[dist_names == "русский свет"]
        city_plan = rs_plan.reindex(
            index=grouped.loc[rs_indices, "Город"], columns=MONTH_NAMES, fill_value=0,
        ).apply(pd.to_numeric, errors="coerce").fillna(0)
        city_plan.index = rs_indices
        result.loc[rs_indices, "fact"] = grouped.loc[rs_indices, col_curr]
        result.loc[rs_indices, "plan"] = city_plan[[MONTH_NAMES[m - 1] for m in months]].sum(axis=1)
        result.loc[rs_indices, "month_fact"] = grouped.loc[rs_indices, col_m_curr]
        result.loc[rs_indices, "month_plan"] = city_plan[MONTH_NAMES[max(months) - 1]]

    if etm is None or etm.empty or curr_year != ETM_CURR_YEAR:
        return result

    # Тот же охват, что и у ЭТМ по умолчанию: Центр (ЦО), ОП, ПОК DKC.
    etm = etm.loc[
        (etm["Макрорегион ДКС"] == "Центр (ЦО)")
        & (etm["Тип подразделения"] == "ОП")
        & etm["ПОК"].astype(str).str.startswith("DKC (138+2572")
    ].copy()
    etm_cities = grouped.loc[dist_names == "этм", "Город"].map(_normalized_name)

    def match_office(office):
        exact = etm_cities[etm_cities == _normalized_name(office)]
        if len(exact) == 1:
            return exact.index[0]
        # Несколько ОП одного города суммируются. Не распределяем сумму,
        # если название офиса неоднозначно соответствует строкам Аналайзера.
        city = etm_cities[etm_cities == _office_city(office)]
        return city.index[0] if len(city) == 1 else None

    if etm.empty or etm_cities.empty:
        return result
    office_rows = {office: match_office(office) for office in etm["ОП"].unique()}
    etm["_summary_row"] = etm["ОП"].map(office_rows)
    for period, fact_field, plan_field in (
        (months, "fact", "plan"), ([max(months)], "month_fact", "month_plan"),
    ):
        actual_cols = [f"Факт_{m}_{curr_year}" for m in period]
        plan_cols = [f"План_{m}_{curr_year}" for m in period]
        if not set(actual_cols + plan_cols).issubset(etm.columns):
            continue
        totals = etm.groupby("_summary_row")[actual_cols + plan_cols].sum()
        result.loc[totals.index, fact_field] = totals[actual_cols].sum(axis=1)
        result.loc[totals.index, plan_field] = totals[plan_cols].sum(axis=1)
    return result


def _summary_plan_execution(amounts):
    """Отношение сумм, а не среднее процентов городов."""
    totals = amounts.sum(min_count=1)
    return tuple(
        totals[fact] / totals[plan] * 100 if totals[plan] > 0 else float("nan")
        for fact, plan in (("fact", "plan"), ("month_fact", "month_plan"))
    )


def _summary_sort_key(row, column, ascending):
    value = row[column]
    # Прочерки всегда внизу, независимо от направления сортировки.
    if pd.isna(value):
        return (1, 0)
    return (0, value if ascending else -value)


def _set_summary_expansion(distributors, expand):
    collapsed = set(st.session_state.get("dynamics_summary_collapsed", []))
    if expand:
        collapsed.difference_update(distributors)
    else:
        collapsed.update(distributors)
    st.session_state["dynamics_summary_collapsed"] = collapsed


def _apply_summary_toggle(action, distributors):
    if not isinstance(action, dict):
        return
    distributor = action.get("distributor")
    expand = action.get("expand")
    if isinstance(distributor, str) and distributor in distributors and isinstance(expand, bool):
        _set_summary_expansion([distributor], expand)


def _on_summary_toggle(distributors):
    action = st.session_state.get("dynamics_summary_table", {}).get("toggle")
    _apply_summary_toggle(action, distributors)


def _summary_name_cell(name, level, expanded, is_total):
    safe_name = escape(str(name), quote=True)
    if level == 1:
        return "    └ " + safe_name
    if is_total:
        return safe_name
    action = "Свернуть" if expanded else "Развернуть"
    label = f"{action} города: {safe_name}"
    return (
        f'<button type="button" class="dks-summary-toggle" data-distributor="{safe_name}" '
        f'aria-expanded="{str(expanded).lower()}" aria-label="{label}" title="{label}">'
        f'{"−" if expanded else "+"}</button>{safe_name}'
    )


def _render_city_cards(ctx):
    """Плитки по городам: продажи отчётного года, YoY, доля,
    динамика последнего месяца, топ дистрибьютор и материал."""
    base = ctx["base"]
    base_year = ctx["base_year"]
    curr_year = ctx["curr_year"]

    common_months = _common_months(base, base_year, curr_year)
    if not common_months:
        st.info("Нет общих месяцев для сравнения выбранных лет.")
        return

    period = base[
        base["Год"].isin([base_year, curr_year])
        & base["Месяц"].isin(common_months)
    ]
    if period.empty:
        st.info("По выбранным фильтрам нет данных за сопоставимые месяцы.")
        return

    last_month = max(common_months)
    total_curr = float(period.loc[period["Год"] == curr_year, "Сумма_без_НДС"].sum())

    by_city = (period.groupby(["Город", "Год"])["Сумма_без_НДС"]
               .sum().unstack("Год", fill_value=0))
    last_m = (period[period["Месяц"] == last_month]
              .groupby(["Город", "Год"])["Сумма_без_НДС"]
              .sum().unstack("Год", fill_value=0))
    for frame in (by_city, last_m):
        for year in (base_year, curr_year):
            if year not in frame.columns:
                frame[year] = 0.0

    # топ дистрибьютор отчётного года по каждому городу
    curr_df = period[period["Год"] == curr_year]

    top_dist = (curr_df.groupby(["Город", "Дистрибьютор"])["Сумма_без_НДС"].sum()
                .reset_index()
                .sort_values("Сумма_без_НДС", ascending=False)
                .drop_duplicates("Город")
                .set_index("Город")["Дистрибьютор"])

    cities = by_city.sort_values(curr_year, ascending=False).index
    cols_per_row = 3
    for row_start in range(0, len(cities), cols_per_row):
        cols = st.columns(cols_per_row)
        for col, city in zip(cols, cities[row_start:row_start + cols_per_row]):
            prev = float(by_city.loc[city, base_year])
            curr = float(by_city.loc[city, curr_year])
            yoy = (curr / prev - 1) * 100 if prev else None
            share = curr / total_curr * 100 if total_curr else 0.0

            lm_prev = float(last_m.loc[city, base_year]) if city in last_m.index else 0.0
            lm_curr = float(last_m.loc[city, curr_year]) if city in last_m.index else 0.0
            lm_yoy = (lm_curr / lm_prev - 1) * 100 if lm_prev else None

            badge = "🟢" if (yoy is not None and yoy >= 0) else "🔴"
            with col, st.container(border=True):
                ui.section(city, card=True)
                ui.metric(
                    f"Продажи {curr_year}, руб",
                    curr, kind="money", good=ui.positive(yoy),
                    detail=(f"{yoy:+.1f}% vs {base_year}" if yoy is not None
                           else "нет базы для YoY"),
                )
                st.markdown(f"Доля в продажах {curr_year}: **{share:.1f}%**")
                if lm_yoy is not None:
                    st.markdown(
                        f"{MONTH_NAMES[last_month - 1]} {curr_year}: "
                        f"{lm_yoy:+.1f}% к тому же месяцу {base_year}"
                    )
                if city in top_dist.index:
                    st.markdown(f"Топ дистрибьютор: **{top_dist[city]}**")


def _render_overview(ctx):
    base = ctx["base"]
    plans = ctx["plans"]
    base_year = ctx["base_year"]
    curr_year = ctx["curr_year"]

    # ---------- сопоставимые месяцы ----------
    common_months = _common_months(base, base_year, curr_year)
    base_df = base[(base["Год"] == base_year) & (base["Месяц"].isin(common_months))]
    curr_df = base[(base["Год"] == curr_year) & (base["Месяц"].isin(common_months))]

    sales_base = float(base_df["Сумма_без_НДС"].sum())
    sales_curr = float(curr_df["Сумма_без_НДС"].sum())
    plan_base = _plan_total(plans, base_year)
    plan_curr = _plan_total(plans, curr_year)

    yoy_pct = (sales_curr / sales_base * 100 - 100) if sales_base else None
    exec_curr = (sales_curr / plan_curr * 100) if plan_curr else None

    ui.note(
        f"Сравнение: {base_year} vs {curr_year} · "
        f"сопоставимые месяцы: {', '.join(map(str, common_months)) if common_months else '—'}"
    )

    # ---------- KPI ----------
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        ui.metric(f"Продажи {curr_year}", sales_curr, kind="money", good=ui.positive(yoy_pct),
                  detail=f"{ui.money(sales_curr - sales_base)} к {base_year}")
    with c2:
        ui.metric(f"Продажи {base_year}", sales_base, kind="money")
    with c3:
        ui.metric("YoY", yoy_pct, kind="percent", good=ui.positive(yoy_pct))
    with c4:
        ui.metric(f"Выполнение плана {curr_year}", exec_curr, kind="percent",
                  good=ui.meets_plan(sales_curr, plan_curr), detail=f"План: {ui.money(plan_curr)}")

    # ---------- план vs факт по кварталам ----------
    ui.section(f"План vs факт по кварталам — {curr_year}")

    fact_q = (curr_df.groupby("Квартал", as_index=False)["Сумма_без_НДС"].sum()
              .rename(columns={"Сумма_без_НДС": "Факт"}))
    plan_q = _plan_by_quarter(plans, curr_year)

    if plan_q is not None:
        q_tbl = fact_q.merge(plan_q, on="Квартал", how="outer").fillna(0).sort_values("Квартал")
    else:
        q_tbl = fact_q.copy()
        q_tbl["План"] = 0

    q_tbl["Выполнение, %"] = q_tbl.apply(
        lambda r: round(r["Факт"] / r["План"] * 100, 1) if r["План"] else None, axis=1)
    q_tbl["Отклонение, руб"] = q_tbl["Факт"] - q_tbl["План"]

    colQ1, colQ2 = st.columns(2)
    with colQ1:
        figq = go.Figure()
        figq.add_trace(go.Bar(x=[f"Q{int(q)}" for q in q_tbl["Квартал"]],
                              y=q_tbl["Факт"], name="Факт", marker_color=COLOR_CURR))
        figq.add_trace(go.Bar(x=[f"Q{int(q)}" for q in q_tbl["Квартал"]],
                              y=q_tbl["План"], name="План", marker_color=COLOR_PLAN))
        figq.update_layout(barmode="group", yaxis_title="Сумма без НДС, руб")
        ui.chart(figq, width="stretch")
    with colQ2:
        q_display = q_tbl.copy()
        q_display["Квартал"] = q_display["Квартал"].apply(lambda q: f"Q{int(q)}")
        st.dataframe(
            q_display.style
            .format({
                "Факт": "{:,.0f}",
                "План": "{:,.0f}",
                "Выполнение, %": "{:.1f}%",
                "Отклонение, руб": "{:+,.0f}",
            }, thousands=" ", na_rep="—"),
            width="stretch", hide_index=True,
        )

    # ---------- динамика по месяцам ----------
    ui.section(f"Динамика по месяцам: {base_year} vs {curr_year}")

    def monthly(df, year_):
        g = (df[df["Год"] == year_]
             .groupby("Месяц", as_index=False)["Сумма_без_НДС"].sum()
             .rename(columns={"Сумма_без_НДС": "Сумма"}))
        g["Год"] = year_
        return g

    m_base = monthly(base, base_year)
    m_curr = monthly(base, curr_year)

    fig = go.Figure()
    if not m_base.empty:
        fig.add_trace(go.Scatter(x=[MONTH_NAMES[int(m) - 1] for m in m_base["Месяц"]],
                                 y=m_base["Сумма"], mode="lines+markers",
                                 name=str(base_year), line=dict(color=COLOR_BASE, dash="dash")))
    if not m_curr.empty:
        fig.add_trace(go.Scatter(x=[MONTH_NAMES[int(m) - 1] for m in m_curr["Месяц"]],
                                 y=m_curr["Сумма"], mode="lines+markers",
                                 name=str(curr_year), line=dict(color=COLOR_CURR, dash="solid")))
    fig.update_layout(xaxis_title="Месяц", yaxis_title="Сумма без НДС, руб",
                      hovermode="x unified", legend_title="Год")
    ui.chart(fig, width="stretch")

    # ---------- YoY по месяцам ----------
    ui.section("YoY по месяцам")

    yoy_tbl = (
        m_base[["Месяц", "Сумма"]].rename(columns={"Сумма": f"{base_year}"})
        .merge(m_curr[["Месяц", "Сумма"]].rename(columns={"Сумма": f"{curr_year}"}),
               on="Месяц", how="outer")
        .sort_values("Месяц")
    )
    yoy_tbl["Месяц"] = yoy_tbl["Месяц"].map(lambda m: MONTH_NAMES[int(m) - 1])
    yoy_tbl["Δ абс., руб"] = yoy_tbl[f"{curr_year}"] - yoy_tbl[f"{base_year}"]
    yoy_tbl["Δ, %"] = yoy_tbl.apply(
        lambda r: round((r[f"{curr_year}"] / r[f"{base_year}"] - 1) * 100, 1)
        if r[f"{base_year}"] else None, axis=1)

    colA, colB = st.columns(2)
    with colA:
        st.dataframe(
            yoy_tbl.style
            .format({
                f"{base_year}": "{:,.0f}",
                f"{curr_year}": "{:,.0f}",
                "Δ абс., руб": "{:+,.0f}",
                "Δ, %": "{:+.1f}%",
            }, thousands=" ", na_rep="—"),
            width="stretch", hide_index=True,
        )
    with colB:
        yoy_plot = yoy_tbl.dropna(subset=["Δ, %"])
        if not yoy_plot.empty:
            colors = ["#2ca02c" if v >= 0 else "#d62728" for v in yoy_plot["Δ, %"]]
            fig2 = go.Figure(go.Bar(x=yoy_plot["Месяц"], y=yoy_plot["Δ, %"],
                                    marker_color=colors,
                                    text=[f"{v:+.1f}%" for v in yoy_plot["Δ, %"]],
                                    textposition="outside"))
            fig2.update_layout(yaxis_title="YoY, %", xaxis_title="Месяц")
            ui.chart(fig2, width="stretch")

    # ---------- продажи по городам ----------
    ui.section(f"Продажи по городам: {base_year} vs {curr_year}")

    city_base = (base[base["Год"] == base_year]
                 .groupby("Город", as_index=False)["Сумма_без_НДС"].sum()
                 .rename(columns={"Сумма_без_НДС": f"{base_year}"}))
    city_curr = (base[base["Год"] == curr_year]
                 .groupby("Город", as_index=False)["Сумма_без_НДС"].sum()
                 .rename(columns={"Сумма_без_НДС": f"{curr_year}"}))
    city_cmp = city_base.merge(city_curr, on="Город", how="outer").fillna(0)
    city_cmp["YoY, %"] = city_cmp.apply(
        lambda r: round((r[f"{curr_year}"] / r[f"{base_year}"] - 1) * 100, 1)
        if r[f"{base_year}"] else None, axis=1)
    city_cmp = city_cmp.sort_values(f"{curr_year}", ascending=False)

    fig3 = go.Figure()
    fig3.add_trace(go.Bar(x=city_cmp["Город"], y=city_cmp[f"{base_year}"],
                          name=str(base_year), marker_color=COLOR_BASE))
    fig3.add_trace(go.Bar(x=city_cmp["Город"], y=city_cmp[f"{curr_year}"],
                          name=str(curr_year), marker_color=COLOR_CURR))
    fig3.update_layout(barmode="group", yaxis_title="Сумма без НДС, руб")
    ui.chart(fig3, width="stretch")
    st.dataframe(
        city_cmp.style
        .format({
            f"{base_year}": "{:,.0f}",
            f"{curr_year}": "{:,.0f}",
            "YoY, %": "{:+.1f}%",
        }, thousands=" ", na_rep="—"),
        width="stretch", hide_index=True,
    )

    # ---------- структура по материалам ----------
    ui.section(f"Структура по материалам: {base_year} vs {curr_year}")

    mat_base = (base[base["Год"] == base_year]
                .groupby("Материал", as_index=False)["Сумма_без_НДС"].sum()
                .rename(columns={"Сумма_без_НДС": f"{base_year}"}))
    mat_curr = (base[base["Год"] == curr_year]
                .groupby("Материал", as_index=False)["Сумма_без_НДС"].sum()
                .rename(columns={"Сумма_без_НДС": f"{curr_year}"}))
    mat_cmp = mat_base.merge(mat_curr, on="Материал", how="outer").fillna(0)
    mat_cmp["YoY, %"] = mat_cmp.apply(
        lambda r: round((r[f"{curr_year}"] / r[f"{base_year}"] - 1) * 100, 1)
        if r[f"{base_year}"] else None, axis=1)

    # сортировка: от большего к меньшему по отчётному году
    mat_cmp = mat_cmp.sort_values(f"{curr_year}", ascending=False).reset_index(drop=True)

    colMat1, colMat2 = st.columns(2)
    with colMat1:
        # горизонтальный бар: чтобы сверху были бОльшие значения,
        # разворачиваем порядок категорий (Plotly рисует снизу вверх)
        mat_plot = mat_cmp.iloc[::-1]
        fig4 = go.Figure()
        fig4.add_trace(go.Bar(
            y=mat_plot["Материал"], x=mat_plot[f"{base_year}"],
            orientation="h", name=str(base_year), marker_color=COLOR_BASE,
        ))
        fig4.add_trace(go.Bar(
            y=mat_plot["Материал"], x=mat_plot[f"{curr_year}"],
            orientation="h", name=str(curr_year), marker_color=COLOR_CURR,
        ))
        fig4.update_layout(
            barmode="group",
            xaxis_title="Сумма без НДС, руб",
            yaxis_title="",
            height=600,
        )
        ui.chart(fig4, width="stretch")
    with colMat2:
        st.dataframe(
            mat_cmp.style
            .format({
                f"{base_year}": "{:,.0f}",
                f"{curr_year}": "{:,.0f}",
                "YoY, %": "{:+.1f}%",
            }, thousands=" ", na_rep="—"),
            width="stretch", hide_index=True, height=600,
        )



def _render_plans(ctx):
    plans = ctx["plans"]
    ui.section("✏️ Общий план по кварталам — редактирование")
    ui.note("Формат: Год | Квартал | План без НДС. План общий, "
               "не привязан к дистрибьюторам. "
               "Хранится в памяти сессии и не записывается на диск.")

    years_all = sorted(int(y) for y in ctx["sales"]["Год"].dropna().unique())

    edited = st.data_editor(
        plans,
        num_rows="dynamic",
        width="stretch",
        column_config={
            "Год": st.column_config.SelectboxColumn(
                "Год", options=years_all, required=True),
            "Квартал": st.column_config.SelectboxColumn(
                "Квартал", options=[1, 2, 3, 4], required=True),
            "План_без_НДС": st.column_config.NumberColumn(
                "План_без_НДС", min_value=0, step=1_000_000, format="%d"),
        },
        key="plans_editor",
    )

    col_a, col_b = st.columns([1, 1])
    if col_a.button("💾 Сохранить план", type="primary"):
        st.session_state["plans_df"] = edited
        st.success("План сохранён в рамках текущей сессии.")
        st.rerun()
    if col_b.button("↩️ Вернуть план по умолчанию"):
        st.session_state.pop("plans_df", None)
        st.rerun()


def _render_summary(ctx):
    """Иерархическая сводная: Дистрибьютор → Город, год + последний месяц."""
    base = ctx["base"]
    base_year = ctx["base_year"]
    curr_year = ctx["curr_year"]

    common_months = _common_months(base, base_year, curr_year)
    if not common_months:
        st.info("Нет общих месяцев для сравнения выбранных лет.")
        return

    period = base[
        base["Год"].isin([base_year, curr_year])
        & base["Месяц"].isin(common_months)
    ].copy()

    if period.empty:
        st.info("По выбранным фильтрам нет данных за сопоставимые месяцы.")
        return

    last_month = max(common_months)
    last_month_label = MONTH_NAMES[last_month - 1]

    # ---------- агрегация: год ----------
    grouped_year = (
        period.groupby(["Дистрибьютор", "Город", "Год"], dropna=False)["Сумма_без_НДС"]
        .sum()
        .unstack("Год", fill_value=0)
    )
    for year in (base_year, curr_year):
        if year not in grouped_year.columns:
            grouped_year[year] = 0.0
    grouped_year = grouped_year[[base_year, curr_year]].rename(columns={
        base_year: f"Отгрузки {base_year}",
        curr_year: f"Отгрузки {curr_year}",
    }).reset_index()

    # ---------- агрегация: последний месяц ----------
    period_last = period[period["Месяц"] == last_month].copy()
    grouped_month = (
        period_last.groupby(["Дистрибьютор", "Город", "Год"], dropna=False)["Сумма_без_НДС"]
        .sum()
        .unstack("Год", fill_value=0)
    )
    for year in (base_year, curr_year):
        if year not in grouped_month.columns:
            grouped_month[year] = 0.0
    grouped_month = grouped_month[[base_year, curr_year]].rename(columns={
        base_year: f"Отгрузки {last_month_label} {base_year}",
        curr_year: f"Отгрузки {last_month_label} {curr_year}",
    }).reset_index()

    grouped = grouped_year.merge(
        grouped_month, on=["Дистрибьютор", "Город"], how="outer"
    ).fillna(0)

    # имена колонок
    col_base = f"Отгрузки {base_year}"
    col_curr = f"Отгрузки {curr_year}"
    col_m_base = f"Отгрузки {last_month_label} {base_year}"
    col_m_curr = f"Отгрузки {last_month_label} {curr_year}"
    col_execution = f"Выполнение плана {curr_year}, %"
    col_m_execution = f"Выполнение плана {last_month_label} {curr_year}, %"

    toolbar = st.container(horizontal=True, vertical_alignment="center", gap="small")
    with toolbar:
        show_shipments = st.checkbox("Отгрузки", value=True, key="dynamics_summary_shipments")
        show_shares = st.checkbox("Доля", value=True, key="dynamics_summary_shares")
        show_execution = st.checkbox("Выполнение плана", value=True, key="dynamics_summary_execution")

    sort_columns = {
        "Отгрузки — накопительно": col_curr,
        "Динамика — накопительно": "Динамика, %",
        "Динамика — последний месяц": "Динамика мес., %",
        "Выполнение плана — накопительно": col_execution,
        "Выполнение плана — последний месяц": col_m_execution,
    }
    directions = ["По убыванию", "По возрастанию"]
    with toolbar:
        with st.popover("Сортировка", icon=":material/sort:"):
            with st.container(width=340):
                dist_sort = st.selectbox("Сортировка дистрибьюторов", list(sort_columns), key="dynamics_summary_dist_sort")
                dist_direction = st.selectbox("Порядок дистрибьюторов", directions, key="dynamics_summary_dist_direction")
                city_sort = st.selectbox("Сортировка городов", list(sort_columns), key="dynamics_summary_city_sort")
                city_direction = st.selectbox("Порядок городов", directions, key="dynamics_summary_city_direction")

    rs_plan = st.session_state.get("rs_plans_by_year", {}).get(curr_year)
    plan_amounts = _summary_plan_amounts(
        grouped, curr_year, common_months, ctx.get("etm_summary_source"),
        rs_plan, col_curr, col_m_curr,
    )

    grouped["Изменение, руб."] = grouped[col_curr] - grouped[col_base]
    grouped["Динамика, %"] = grouped.apply(
        lambda r: (
            (r[col_curr] / r[col_base] - 1) * 100
            if r[col_base] else (100.0 if r[col_curr] > 0 else 0.0)
        ),
        axis=1,
    )
    grouped["Изменение мес., руб."] = grouped[col_m_curr] - grouped[col_m_base]
    grouped["Динамика мес., %"] = grouped.apply(
        lambda r: (
            (r[col_m_curr] / r[col_m_base] - 1) * 100
            if r[col_m_base] else (100.0 if r[col_m_curr] > 0 else 0.0)
        ),
        axis=1,
    )

    # ---------- сборка иерархии: дистрибьютор → город ----------
    distributor_blocks = []
    total_base = float(grouped[col_base].sum())
    total_curr = float(grouped[col_curr].sum())
    total_m_base = float(grouped[col_m_base].sum())
    total_m_curr = float(grouped[col_m_curr].sum())

    dist_order = (
        grouped.groupby("Дистрибьютор", dropna=False)[col_curr]
        .sum()
        .sort_values(ascending=False)
        .index
    )

    for dist in dist_order:
        dist_rows = grouped[grouped["Дистрибьютор"] == dist]
        d_base = float(dist_rows[col_base].sum())
        d_curr = float(dist_rows[col_curr].sum())
        d_m_base = float(dist_rows[col_m_base].sum())
        d_m_curr = float(dist_rows[col_m_curr].sum())
        d_change = d_curr - d_base
        d_dyn = (d_curr / d_base - 1) * 100 if d_base else (100.0 if d_curr > 0 else 0.0)
        d_m_change = d_m_curr - d_m_base
        d_m_dyn = (d_m_curr / d_m_base - 1) * 100 if d_m_base else (100.0 if d_m_curr > 0 else 0.0)
        d_execution, d_m_execution = _summary_plan_execution(plan_amounts.loc[dist_rows.index])

        distributor_row = {
            "Уровень": 0,
            "Наименование": str(dist),
            col_base: d_base,
            col_curr: d_curr,
            f"Доля {base_year}, %": (d_base / total_base * 100) if total_base else 0.0,
            f"Доля {curr_year}, %": (d_curr / total_curr * 100) if total_curr else 0.0,
            "Изменение, руб.": d_change,
            "Динамика, %": d_dyn,
            col_execution: d_execution,
            col_m_base: d_m_base,
            col_m_curr: d_m_curr,
            f"Доля {last_month_label} {base_year}, %": (d_m_base / total_m_base * 100) if total_m_base else 0.0,
            f"Доля {last_month_label} {curr_year}, %": (d_m_curr / total_m_curr * 100) if total_m_curr else 0.0,
            "Изменение мес., руб.": d_m_change,
            "Динамика мес., %": d_m_dyn,
            col_m_execution: d_m_execution,
        }

        city_rows = dist_rows.sort_values(col_curr, ascending=False)
        city_data = []
        for idx, r in city_rows.iterrows():
            execution, m_execution = _summary_plan_execution(plan_amounts.loc[[idx]])
            city_data.append({
                "Уровень": 1,
                "Наименование": str(r["Город"]),
                col_base: float(r[col_base]),
                col_curr: float(r[col_curr]),
                f"Доля {base_year}, %": (r[col_base] / total_base * 100) if total_base else 0.0,
                f"Доля {curr_year}, %": (r[col_curr] / total_curr * 100) if total_curr else 0.0,
                "Изменение, руб.": float(r["Изменение, руб."]),
                "Динамика, %": float(r["Динамика, %"]),
                col_execution: execution,
                col_m_base: float(r[col_m_base]),
                col_m_curr: float(r[col_m_curr]),
                f"Доля {last_month_label} {base_year}, %": (r[col_m_base] / total_m_base * 100) if total_m_base else 0.0,
                f"Доля {last_month_label} {curr_year}, %": (r[col_m_curr] / total_m_curr * 100) if total_m_curr else 0.0,
                "Изменение мес., руб.": float(r["Изменение мес., руб."]),
                "Динамика мес., %": float(r["Динамика мес., %"]),
                col_m_execution: m_execution,
            })
        distributor_blocks.append((distributor_row, city_data))

    # Сортируем блоки дистрибьюторов и города внутри каждого блока отдельно.
    distributor_blocks.sort(key=lambda block: _summary_sort_key(
        block[0], sort_columns[dist_sort], dist_direction == "По возрастанию",
    ))
    distributor_names = sorted({block[0]["Наименование"] for block in distributor_blocks})
    collapsed = st.session_state.get("dynamics_summary_collapsed", set())
    expanded = set(distributor_names) - collapsed
    with toolbar:
        st.button("Свернуть все", key="dynamics_summary_collapse_all", disabled=not expanded,
                  on_click=_set_summary_expansion, args=(distributor_names, False))
        st.button("Развернуть все", key="dynamics_summary_expand_all", disabled=len(expanded) == len(distributor_names),
                  on_click=_set_summary_expansion, args=(distributor_names, True))
        fullscreen_request = uuid4().hex if st.button(
            "На весь экран", key="dynamics_summary_fullscreen", icon=":material/fullscreen:",
        ) else None

    rows = []
    display_mask = []
    for distributor_row, city_data in distributor_blocks:
        rows.append(distributor_row)
        rows.extend(sorted(city_data, key=lambda row: _summary_sort_key(
            row, sort_columns[city_sort], city_direction == "По возрастанию",
        )))
        display_mask.extend([True] + [distributor_row["Наименование"] in expanded] * len(city_data))

    total_change = total_curr - total_base
    total_dyn = (total_curr / total_base - 1) * 100 if total_base else (100.0 if total_curr > 0 else 0.0)
    total_m_change = total_m_curr - total_m_base
    total_m_dyn = (total_m_curr / total_m_base - 1) * 100 if total_m_base else (100.0 if total_m_curr > 0 else 0.0)
    total_execution, total_m_execution = _summary_plan_execution(plan_amounts)

    rows.append({
        "Уровень": 0,
        "Наименование": "ИТОГО",
        col_base: total_base,
        col_curr: total_curr,
        f"Доля {base_year}, %": 100.0 if total_base else 0.0,
        f"Доля {curr_year}, %": 100.0 if total_curr else 0.0,
        "Изменение, руб.": total_change,
        "Динамика, %": total_dyn,
        col_execution: total_execution,
        col_m_base: total_m_base,
        col_m_curr: total_m_curr,
        f"Доля {last_month_label} {base_year}, %": 100.0 if total_m_base else 0.0,
        f"Доля {last_month_label} {curr_year}, %": 100.0 if total_m_curr else 0.0,
        "Изменение мес., руб.": total_m_change,
        "Динамика мес., %": total_m_dyn,
        col_m_execution: total_m_execution,
    })

    summary = pd.DataFrame(rows)
    # Сворачивание влияет только на отображение, Excel содержит все города.
    summary_view = summary.loc[display_mask + [True]]
    hidden_columns = set()
    if not show_shipments:
        hidden_columns.update([col_base, col_curr, col_m_base, col_m_curr])
    if not show_shares:
        hidden_columns.update(col for col in summary.columns if col.startswith("Доля "))
    if not show_execution:
        hidden_columns.update([col_execution, col_m_execution])
    visible_columns = [col for col in summary.columns if col != "Уровень" and col not in hidden_columns]

    months_label = ", ".join(MONTH_NAMES[m - 1] for m in common_months)
    ui.note(
        f"Иерархия: Дистрибьютор → Город. Год: {base_year} vs {curr_year} · "
        f"сопоставимые месяцы: {months_label}. "
        f"Последний месяц сравнения: {last_month_label}. "
        "Доля рассчитана от общего объёма отгрузок в каждом периоде."
    )
    if show_execution:
        ui.note(
            "Выполнение плана: факт / план за сопоставимые месяцы или последний месяц. "
            "ЭТМ — факт и план из файла ЭТМ (Центр, ОП, ПОК DKC); Русский Свет — отгрузки "
            "и месячный план из вкладки «План». ИТОГО по выполнению включает только эти источники. "
            "При отсутствии данных или положительного плана — прочерк."
        )

    # ---------- отображение: отступы для городов ----------
    summary_display = summary_view[visible_columns].copy()
    summary_display["Наименование"] = [
        _summary_name_cell(name, lvl, name in expanded, idx == summary.index[-1])
        for idx, name, lvl in zip(summary_view.index, summary_view["Наименование"], summary_view["Уровень"])
    ]

    # ---------- стилизация ----------
    dark = st.context.theme.type == "dark"
    COLOR_TEXT = "#FAFAFA" if dark else "#1a1a1a"
    COLOR_TEXT_MUTED = "#CBD5E1" if dark else "#444444"
    COLOR_BG_DIST = "#243247" if dark else "#e8eef5"
    COLOR_BG_TOTAL = "#30415B" if dark else "#d4dde8"
    COLOR_BG_ROW = "#0E1117" if dark else "#ffffff"
    COLOR_UP = "#6BD4A5" if dark else "#087F5B"
    COLOR_DOWN = "#FF858D" if dark else "#A92735"

    # Правая (месячная) часть: та же иерархия строк, что и слева,
    # но в чуть более холодном голубом оттенке.
    COLOR_MONTH_HEADER = "#2e6b8f"
    COLOR_BG_DIST_M = "#263B50" if dark else "#dce9f4"
    COLOR_BG_TOTAL_M = "#344C63" if dark else "#c9dcea"
    COLOR_BG_ROW_M = "#172332" if dark else "#f3f8fb"

    month_cols = {
        col_m_base, col_m_curr,
        f"Доля {last_month_label} {base_year}, %",
        f"Доля {last_month_label} {curr_year}, %",
        "Изменение мес., руб.", "Динамика мес., %", col_m_execution,
    }

    def _style_row(row):
        idx = row.name
        level = summary.iloc[idx]["Уровень"]
        name = summary.iloc[idx]["Наименование"]

        row_styles = []
        for col in row.index:
            is_month = col in month_cols
            if name == "ИТОГО":
                bg = COLOR_BG_TOTAL_M if is_month else COLOR_BG_TOTAL
                fg = COLOR_TEXT
                weight = "700"
                extra = "border-top: 2px solid #1f4e79;"
            elif level == 0:
                bg = COLOR_BG_DIST_M if is_month else COLOR_BG_DIST
                fg = COLOR_TEXT
                weight = "600"
                extra = ""
            else:
                bg = COLOR_BG_ROW_M if is_month else COLOR_BG_ROW
                fg = COLOR_TEXT_MUTED
                weight = "400"
                extra = ""

            row_styles.append(
                f"background-color: {bg}; color: {fg}; font-weight: {weight}; {extra}"
            )
        return row_styles

    def _color_dynamic(value):
        if pd.isna(value):
            return ""
        if value > 0:
            return f"color: {COLOR_UP}; font-weight: 600;"
        if value < 0:
            return f"color: {COLOR_DOWN}; font-weight: 600;"
        return ""

    def _color_execution(value):
        if pd.isna(value):
            return ""
        color = COLOR_UP if value >= 100 else COLOR_DOWN
        return f"color: {color}; font-weight: 600;"

    styled = (
        summary_display
        .style
        .hide(axis="index")
        .apply(_style_row, axis=1)
        .map(_color_dynamic, subset=["Динамика, %"])
        .map(_color_dynamic, subset=["Динамика мес., %"])
        .format({
            col_base: "{:,.0f}",
            col_curr: "{:,.0f}",
            f"Доля {base_year}, %": "{:.0f}%",
            f"Доля {curr_year}, %": "{:.0f}%",
            "Изменение, руб.": "{:+,.0f}",
            "Динамика, %": "{:+.0f}%",
            col_execution: "{:.1f}%",
            col_m_base: "{:,.0f}",
            col_m_curr: "{:,.0f}",
            f"Доля {last_month_label} {base_year}, %": "{:.0f}%",
            f"Доля {last_month_label} {curr_year}, %": "{:.0f}%",
            "Изменение мес., руб.": "{:+,.0f}",
            "Динамика мес., %": "{:+.0f}%",
            col_m_execution: "{:.1f}%",
        }, thousands=" ", na_rep="—", escape=None)
        .set_table_styles([
            {"selector": "thead th",
             "props": [("background-color", "#1f4e79"),
                       ("color", "#ffffff"),
                       ("font-weight", "600"),
                       ("text-align", "center"),
                       ("vertical-align", "middle"),
                       ("padding", "8px"),
                       ("border-bottom", "2px solid #143a5c")]},
            *[
                {"selector": f"thead th:nth-child({i + 1})",
                 "props": [("background-color", COLOR_MONTH_HEADER)]}
                for i, col in enumerate(summary_display.columns)
                if col in month_cols
            ],
            {"selector": "tbody td",
             "props": [("padding", "6px 10px"),
                       ("border-bottom", "1px solid #e0e0e0"),
                       ("font-size", "13px")]},
            {"selector": "tbody td:not(:first-child)",
             "props": [("text-align", "right")]},
            {"selector": "tbody td:first-child",
             "props": [("text-align", "left")]},
            {"selector": "table",
             "props": [("width", "100%"),
                       ("border-collapse", "collapse"),
                       ("font-family", "Arial, sans-serif")]},
        ])
    )
    if show_execution:
        styled = styled.map(_color_execution, subset=[col_execution, col_m_execution])

    _SUMMARY_TABLE(
        data={"markup": f'<div style="color:{COLOR_TEXT};">{styled.to_html()}</div>',
              "fullscreen_request": fullscreen_request},
        key="dynamics_summary_table",
        on_toggle_change=lambda: _on_summary_toggle(distributor_names),
    )

    # ---------- экспорт в Excel ----------
    excel_buffer = BytesIO()
    export = summary[visible_columns].copy()
    export["Наименование"] = [
        ("    " + str(name)) if lvl == 1 else str(name)
        for name, lvl in zip(summary["Наименование"], summary["Уровень"])
    ]
    export.to_excel(excel_buffer, index=False, engine="openpyxl")
    with toolbar:
        st.download_button(
            "Скачать Excel",
            data=excel_buffer.getvalue(),
            file_name=f"Сводная_иерархия_{base_year}_{curr_year}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="download_dynamics_pivot",
            icon=":material/download:",
        )


@ui.report
def render(ctx):
    st.title("Динамика продаж")
    overview_tab, summary_tab, cities_tab, plans_tab, sources_tab = st.tabs(
        ["Обзор", "Сводная таблица", "🏙 Города", "Планы", "Исходные данные"]
    )
    with overview_tab:
        _render_overview(ctx)
    with summary_tab:
        if ctx["base"].empty:
            st.info("По выбранным фильтрам продаж нет данных.")
        else:
            _render_summary(ctx)
    with cities_tab:
        if ctx["base"].empty:
            st.info("По выбранным фильтрам продаж нет данных.")
        else:
            _render_city_cards(ctx)
    with plans_tab:
        _render_plans(ctx)

    with sources_tab:
        ui.render_notes()
