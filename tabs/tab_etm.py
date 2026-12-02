import re
from io import BytesIO

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import dashboard_ui as ui
from numeric_validation import numeric_values


# Годы анализа: базовый (факт прошлого года) и отчётный (план + факт).
BASE_YEAR = 2025
CURR_YEAR = 2026

# Подписи колонок и метрик, собранные из годов, — при смене года
# достаточно поправить BASE_YEAR/CURR_YEAR выше.
LBL_FACT_BASE = f"Факт {BASE_YEAR}"
LBL_FACT_CURR = f"Факт {CURR_YEAR}"
LBL_PLAN_CURR = f"План {CURR_YEAR}"
LBL_YOY = f"Изменение к {BASE_YEAR}, %"
LBL_CUM_FACT_BASE = f"Накопительный факт {BASE_YEAR}"
LBL_CUM_FACT_CURR = f"Накопительный факт {CURR_YEAR}"
LBL_CUM_PLAN_CURR = f"Накопительный план {CURR_YEAR}"

YEAR_SERIES_STYLES = {
    LBL_FACT_BASE: ("#94A3B8", "dash"),
    LBL_FACT_CURR: ("#4F46E5", "solid"),
    LBL_PLAN_CURR: ("#B45309", "dot"),
    LBL_CUM_FACT_BASE: ("#94A3B8", "dash"),
    LBL_CUM_FACT_CURR: ("#4F46E5", "solid"),
    LBL_CUM_PLAN_CURR: ("#B45309", "dot"),
    str(BASE_YEAR): ("#94A3B8", "dash"),
    str(CURR_YEAR): ("#4F46E5", "solid"),
}


def _apply_year_palette(figure):
    """Единые цвета факта и плана, независимо от порядка серий."""
    for trace in figure.data:
        style = YEAR_SERIES_STYLES.get(trace.name)
        if style is None:
            continue
        color, dash = style
        trace.update(marker_color=color)
        if trace.type == "scatter":
            trace.update(line=dict(color=color, dash=dash))
    return figure


DIM_NAMES = ["ПОК", "РК", "ДП", "Макрорегион ДКС", "ОП", "37 кл"]
DIMENSION_NAMES = ("Специализация", "Товарная категория")

MONTHS = [
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
]

_MONTH_NUM = {name.casefold(): i + 1 for i, name in enumerate(MONTHS)}
_MONTH_ABBR = {
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "июн": 6,
    "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12,
}


def _find_header_row(raw: pd.DataFrame, max_rows: int = 10) -> int:
    """Строка заголовков — та, где первая колонка равна «ПОК»."""
    for row_idx in range(min(max_rows, raw.shape[0])):
        if str(raw.iat[row_idx, 0]).strip().casefold() == "пок":
            return row_idx
    raise ValueError("Не найдена строка заголовков (колонка «ПОК»).")


def _month_columns(header: pd.Series, year: int, kind: str) -> dict[int, int]:
    """Находит колонки месяцев по тексту заголовков.

    kind="fact": заголовки вида «Январь 2026» (полное название + год).
    kind="plan": заголовки вида «ГО план янв26» (сокращение + две цифры года).
    Квартальные («1 кв.2026») и итоговые («ГО план 2026») колонки
    этим шаблонам не соответствуют и пропускаются.

    Возвращает {номер_месяца: индекс_колонки}.
    """
    result: dict[int, int] = {}
    for idx, value in header.items():
        if not isinstance(value, str):
            continue
        text = value.strip().casefold()
        if kind == "plan":
            match = re.fullmatch(
                r"го\s+план\s+([а-яё]{3})\s*" + str(year)[-2:], text
            )
            if match and match.group(1) in _MONTH_ABBR:
                result[_MONTH_ABBR[match.group(1)]] = idx
        else:
            match = re.fullmatch(r"([а-яё]+)\s+" + str(year), text)
            if match and match.group(1) in _MONTH_NUM:
                result[_MONTH_NUM[match.group(1)]] = idx
    return result

NORTH_CITIES = ("Ярославль", "Тверь", "Владимир", "Кострома", "Иваново")


def _city_zone(op_name) -> str:
    value = str(op_name).strip().casefold()
    return "Север" if any(city.casefold() in value for city in NORTH_CITIES) else "Юг"


@st.cache_data(show_spinner="Читаю выгрузку ЭТМ…")
def _read_etm(
    file_bytes: bytes,
    sheet_name: str,
    engine: str = "openpyxl",
    expected_dimension: str | None = None,
) -> tuple[pd.DataFrame, list[int]]:
    """Читает лист выгрузки ЭТМ.

    Колонки находятся по тексту заголовков, а не по фиксированным позициям,
    поэтому добавление новых месяцев (например, ноября и декабря факта)
    и сдвиги колонок в выгрузке не ломают парсер.

    Возвращает (данные, отсортированный список месяцев с фактом отчётного года).
    """
    raw = pd.read_excel(
        BytesIO(file_bytes),
        sheet_name=sheet_name,
        header=None,
        engine=engine,
    )

    header_row = _find_header_row(raw)
    header = raw.iloc[header_row]

    # Колонки измерений — по именам заголовков.
    dim_cols: dict[str, int] = {}
    dimension_col = None
    target_dimension = expected_dimension if expected_dimension in DIMENSION_NAMES else None
    for idx, value in header.items():
        name = str(value).strip()
        if name in DIM_NAMES and name not in dim_cols:
            dim_cols[name] = idx
        # Если лист содержит обе колонки-разреза, используем ту,
        # которая соответствует выбранному листу, а не первую попавшуюся.
        if target_dimension and name == target_dimension:
            dimension_col = idx
        elif not target_dimension and name in DIMENSION_NAMES and dimension_col is None:
            dimension_col = idx
    missing = [name for name in DIM_NAMES if name not in dim_cols]
    if missing:
        raise ValueError(
            f"Лист «{sheet_name}»: не найдены колонки измерений: {missing}"
        )
    if dimension_col is None:
        wanted = target_dimension or "«Специализация» или «Товарная категория»"
        raise ValueError(
            f"Лист «{sheet_name}»: не найдена ожидаемая колонка разреза {wanted}"
        )
    dimension_name = str(header.iloc[dimension_col]).strip()

    # Колонки месяцев — по шаблонам заголовков.
    fact_base = _month_columns(header, BASE_YEAR, "fact")
    plan_curr = _month_columns(header, CURR_YEAR, "plan")
    fact_curr = _month_columns(header, CURR_YEAR, "fact")
    if not fact_base:
        raise ValueError(
            f"Лист «{sheet_name}»: не найдены колонки факта {BASE_YEAR} "
            f"(«Январь {BASE_YEAR}» и т.д.)"
        )
    if not plan_curr:
        raise ValueError(
            f"Лист «{sheet_name}»: не найдены колонки плана {CURR_YEAR} "
            f"(«ГО план янв{str(CURR_YEAR)[-2:]}» и т.д.)"
        )
    if not fact_curr:
        raise ValueError(
            f"Лист «{sheet_name}»: не найдены колонки факта {CURR_YEAR} "
            f"(«Январь {CURR_YEAR}» и т.д.)"
        )

    body = raw.iloc[header_row + 1:].reset_index(drop=True)
    data = pd.DataFrame({name: body.iloc[:, idx] for name, idx in dim_cols.items()})
    data[dimension_name] = body.iloc[:, dimension_col]
    data["География"] = data["ОП"].map(_city_zone)

    for month, idx in fact_base.items():
        data[f"Факт_{month}_{BASE_YEAR}"] = body.iloc[:, idx]
    for month, idx in plan_curr.items():
        data[f"План_{month}_{CURR_YEAR}"] = body.iloc[:, idx]
    for month, idx in fact_curr.items():
        data[f"Факт_{month}_{CURR_YEAR}"] = body.iloc[:, idx]

    # Исключаем строки итогов, чтобы не задваивать суммы при группировках.
    text_cols = DIM_NAMES + [dimension_name]
    summary_mask = data[text_cols].astype(str).apply(
        lambda col: col.str.contains(r"итог|всего", case=False, na=False)
    ).any(axis=1)
    data = data.loc[~summary_mask].copy()
    data = data[data[dimension_name].notna()]
    data[dimension_name] = data[dimension_name].astype(str).str.strip()
    data = data[data[dimension_name] != ""]

    # Для разреза «Товарная категория» полностью исключаем эти группы:
    # они не попадут ни в фильтр категорий, ни в расчёты и сводные показатели.
    if dimension_name == "Товарная категория":
        excluded_categories = ("13К", "13О", "1Yh")
        category_codes = data[dimension_name].str.extract(r"^\s*([^\s\-–—]+)", expand=False).str.casefold()
        excluded_codes = {code.casefold() for code in excluded_categories}
        data = data.loc[~category_codes.isin(excluded_codes)].copy()

    for prefix, columns, year in (("Факт", fact_base, BASE_YEAR),
                                  ("План", plan_curr, CURR_YEAR),
                                  ("Факт", fact_curr, CURR_YEAR)):
        for month, idx in columns.items():
            field = f"{prefix}_{month}_{year}"
            data[field] = numeric_values(data[field], str(header.iloc[idx]), header_row + 2).fillna(0)

    for field in text_cols:
        data[field] = data[field].fillna("(пусто)").astype(str).str.strip()

    # В поле «ОП» могут находиться как офисы продаж (например, «Владимир ОП1»),
    # так и выставочно-торговые центры (например, «Владимир ВТЦ»).
    data["Тип подразделения"] = data["ОП"].str.contains(r"ВТЦ", case=False, na=False).map(
        {True: "ВТЦ", False: "ОП"}
    )
    return data.reset_index(drop=True), sorted(fact_curr)


def _fmt(value) -> str:
    return f"{value:,.0f}".replace(",", " ")


def _display_df(frame: pd.DataFrame) -> pd.DataFrame:
    """Подготовка таблицы для интерфейса: целые числа и пробелы между разрядами."""
    result = frame.copy()
    for column in result.columns:
        if pd.api.types.is_numeric_dtype(result[column]):
            is_percent = "%" in str(column)
            def format_number(value):
                if pd.isna(value):
                    return "—"
                formatted = f"{float(value):,.0f}".replace(",", " ")
                return f"{formatted}%" if is_percent else formatted
            result[column] = result[column].map(format_number)
    return result


def _pct(numerator, denominator):
    return numerator / denominator * 100 if denominator else None


def _status(execution, yoy):
    if execution is not None and execution < 80:
        return "Критично"
    if execution is not None and execution < 100:
        return "Внимание"
    if yoy is not None and yoy < 0:
        return "Есть снижение"
    if execution is not None and execution >= 100:
        return "План выполнен"
    return "Нет данных"


def _aggregate(frame, group_fields, actual_cols, plan_cols, fact_base_cols):
    grouped = frame.groupby(group_fields, dropna=False)[actual_cols + plan_cols + fact_base_cols].sum().reset_index()
    grouped[LBL_FACT_CURR] = grouped[actual_cols].sum(axis=1)
    grouped[LBL_PLAN_CURR] = grouped[plan_cols].sum(axis=1)
    grouped[LBL_FACT_BASE] = grouped[fact_base_cols].sum(axis=1)
    grouped["Выполнение, %"] = grouped.apply(
        lambda row: _pct(row[LBL_FACT_CURR], row[LBL_PLAN_CURR]), axis=1
    )
    grouped["Отклонение от плана"] = grouped[LBL_FACT_CURR] - grouped[LBL_PLAN_CURR]
    grouped[LBL_YOY] = grouped.apply(
        lambda row: _pct(row[LBL_FACT_CURR] - row[LBL_FACT_BASE], row[LBL_FACT_BASE]), axis=1
    )
    for column in ("Выполнение, %", LBL_YOY):
        grouped[column] = pd.to_numeric(grouped[column], errors="coerce")
    return grouped


def _contribution(frame, dimension, base_total):
    result = frame.groupby(dimension, dropna=False)[[LBL_FACT_BASE, LBL_FACT_CURR]].sum().reset_index()
    result["Изменение продаж"] = result[LBL_FACT_CURR] - result[LBL_FACT_BASE]
    result["Вклад в общий YoY, п.п."] = result["Изменение продаж"].map(
        lambda value: _pct(value, base_total)
    )
    return result.sort_values("Изменение продаж")


def _render_contribution(frame, dimension, base_total, key):
    contribution = _contribution(frame, dimension, base_total)
    height = max(360, 28 * len(contribution) + 100)
    fig = go.Figure(go.Bar(
        x=contribution["Изменение продаж"], y=contribution[dimension],
        orientation="h",
        marker_color=["#2ca02c" if value >= 0 else "#d62728"
                      for value in contribution["Изменение продаж"]],
        hovertemplate="%{y}<br>Изменение: %{x:,.0f}<extra></extra>",
    ))
    fig.add_vline(x=0, line_color="gray")
    fig.update_layout(
        xaxis_title=f"Факт {CURR_YEAR} − факт {BASE_YEAR}", yaxis_title="",
        height=height,
    )
    chart_column, table_column = st.columns(2)
    with chart_column:
        ui.chart(fig, width="stretch", height=height, key=key,
                        alt=f"Вклад {dimension} в изменение продаж за выбранный период")
        if not base_total:
            ui.note("Вклад в общий YoY не рассчитан: суммарный факт базового года равен нулю.")
    with table_column:
        st.dataframe(contribution, hide_index=True, width="stretch", height=height, column_config={
            column: st.column_config.NumberColumn(format="%.0f")
            for column in contribution.select_dtypes(include="number").columns
        })


def _op_monthly_execution(frame, months):
    actual = frame.groupby("ОП")[[f"Факт_{m}_{CURR_YEAR}" for m in months]].sum()
    plan = frame.groupby("ОП")[[f"План_{m}_{CURR_YEAR}" for m in months]].sum()
    actual.columns = plan.columns = [MONTHS[m - 1] for m in months]
    return actual.div(plan.where(plan != 0)).mul(100).sort_index()


def _cumulative_dimension_execution(frame, dimension, months):
    """Выполнение — отношение накопленных сумм, а не среднее процентов."""
    records = []
    for name, group in frame.groupby(dimension, dropna=False, sort=True):
        actual = plan = 0.0
        for month in sorted(months):
            actual += float(group[f"Факт_{month}_{CURR_YEAR}"].sum())
            plan += float(group[f"План_{month}_{CURR_YEAR}"].sum())
            records.append({dimension: str(name), "Месяц": MONTHS[month - 1],
                            LBL_CUM_FACT_CURR: actual, LBL_CUM_PLAN_CURR: plan,
                            "Выполнение, %": _pct(actual, plan)})
    return pd.DataFrame(records, columns=[dimension, "Месяц", LBL_CUM_FACT_CURR,
                                         LBL_CUM_PLAN_CURR, "Выполнение, %"])


def _render_cumulative_dimensions(context):
    sources = context.get("overview_dimensions", {})
    errors = context.get("overview_dimension_errors", {})
    ui.note(
        "Столбцы — накопленный факт, медные горизонтальные отметки — собственный план "
        "каждой категории или специализации за весь выбранный период. "
        "Процент выполнения показан в подсказке. Оба графика учитывают общие "
        "фильтры ЭТМ; фильтр категории или специализации применяется к своему разрезу. "
        "При нулевом накопленном плане процент не рассчитывается."
    )
    for dimension, title, key in (
        ("Товарная категория", "Выполнение с накопительным итогом по товарным категориям", "etm_cumulative_categories"),
        ("Специализация", "Выполнение с накопительным итогом по специализациям", "etm_cumulative_specializations"),
    ):
        ui.section(title)
        if dimension in errors:
            st.warning(f"Не удалось подготовить график «{dimension}»: {errors[dimension]}")
            continue
        if dimension not in sources:
            st.info(f"Нет данных для разреза «{dimension}».")
            continue
        rows, available = sources[dimension]
        if dimension == "Специализация":
            names = (rows[dimension].astype("string").fillna("").str.casefold()
                     .str.replace(r"[\s\u200b\ufeff]+", " ", regex=True).str.strip()
                     .str.strip("()[]<> "))
            rows = rows.loc[~names.isin([
                "", "пусто", "пустая", "не указано", "не указан", "не задано",
                "без специализации", "нет специализации", "nan", "none", "null", "na", "n/a",
                "-", "—", "–",
            ])]
        months = sorted(m for m in available if context["period_start"] <= m <= context["period_end"])
        if rows.empty or not months:
            st.info("По выбранным фильтрам и периоду данных нет.")
            continue
        data = (_cumulative_dimension_execution(rows, dimension, months)
                .groupby(dimension, sort=False).tail(1))
        if dimension == "Специализация":
            data = data.loc[
                data["Выполнение, %"].notna()
                & ((data[LBL_CUM_FACT_CURR] != 0) | (data[LBL_CUM_PLAN_CURR] != 0))
            ]
        data = data.sort_values(LBL_CUM_FACT_CURR, ascending=False, na_position="last", kind="stable")
        if data.empty:
            st.info("По выбранным фильтрам и периоду нет данных для графика.")
            continue
        fig = go.Figure()
        data["Выполнение для подсказки"] = data["Выполнение, %"].map(
            lambda value: f"{value:.1f}%" if pd.notna(value) else "не рассчитано"
        )
        details = data[[LBL_CUM_FACT_CURR, LBL_CUM_PLAN_CURR, "Выполнение для подсказки"]]
        hover = ("%{x}<br>Накопленный факт: %{customdata[0]:,.0f}"
                 "<br>Накопленный план: %{customdata[1]:,.0f}"
                 "<br>Выполнение: %{customdata[2]}<extra>%{fullData.name}</extra>")
        fig.add_bar(
            x=data[dimension], y=data[LBL_CUM_FACT_CURR], marker_color="#4F46E5",
            name=LBL_CUM_FACT_CURR, customdata=details, hovertemplate=hover,
        )
        fig.add_scatter(
            x=data[dimension], y=data[LBL_CUM_PLAN_CURR], mode="markers",
            name=LBL_CUM_PLAN_CURR, customdata=details, hovertemplate=hover,
            marker=dict(symbol="line-ew", size=30, color="#B45309",
                        line=dict(color="#B45309", width=3)),
        )
        fig.update_layout(xaxis_title=dimension, yaxis_title="Накопленное значение из выгрузки",
                          legend=dict(orientation="h", y=1.12), height=520)
        fig.update_xaxes(type="category", categoryorder="array",
                         categoryarray=data[dimension].tolist(), tickangle=-45, automargin=True)
        ui.chart(fig, width="stretch", key=key, alt=title, config={"scrollZoom": False})


def _excel_report(summary, by_op, by_dimension, monthly, source_rows):
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        summary.to_excel(writer, sheet_name="Обзор", index=False)
        by_op.to_excel(writer, sheet_name="По ОП", index=False)
        by_dimension.to_excel(writer, sheet_name="Категории и специализации", index=False)
        monthly.to_excel(writer, sheet_name="По месяцам", index=False)
        source_rows.to_excel(writer, sheet_name="Исходные строки", index=False)
    output.seek(0)
    return output.getvalue()


@ui.report
def render(ctx):
    st.title("ЭТМ — аналитика продаж")
#    ui.note(
#        "Обзор выполнения плана, динамики и структуры. Источники: «%ВП ГО DKC по спец» и «%ВП ГО DKC по ТГ». "
#        "Загрузка файла и все фильтры находятся в общей боковой панели приложения."
#    )

    etm_context = ctx.get("etm")
    if not etm_context:
        error = ctx.get("etm_error")
        if error:
            st.error(f"Не удалось подготовить данные ЭТМ: {error}")
        else:
            st.info("Загрузите Excel-файл ЭТМ и выберите фильтры в боковой панели.")
        return

    kind = etm_context["kind"]
    dimension = etm_context["dimension"]
    filtered = etm_context["filtered"].copy()
    period_start = etm_context["period_start"]
    period_end = etm_context["period_end"]

    if filtered.empty:
        st.warning("По выбранным фильтрам нет данных. Измените параметры фильтрации.")
        return

    available_months = etm_context["fact_months"]
    months = [month for month in available_months if period_start <= month <= period_end]
    actual_cols = [f"Факт_{month}_{CURR_YEAR}" for month in months]
    plan_cols = [f"План_{month}_{CURR_YEAR}" for month in months]
    fact_base_cols = [f"Факт_{month}_{BASE_YEAR}" for month in months]

    fact_curr_total = float(filtered[actual_cols].sum().sum())
    plan_curr_total = float(filtered[plan_cols].sum().sum())
    fact_base_total = float(filtered[fact_base_cols].sum().sum())
    execution = _pct(fact_curr_total, plan_curr_total)
    yoy = _pct(fact_curr_total - fact_base_total, fact_base_total)
    gap = fact_curr_total - plan_curr_total

#    ui.note(
#        f"Период анализа: {MONTHS[period_start - 1].lower()} — {MONTHS[period_end - 1].lower()} {CURR_YEAR} года; "
#        f"сравнение YoY — с теми же месяцами {BASE_YEAR} года."
#    )

    overview_tab, dynamics_tab, op_tab, sources_tab = st.tabs(
        ["📊 Обзор", "📈 Динамика", "🏙 По ОП", "Исходные данные"]
    )

    # Данные для всех разделов
    by_op = _aggregate(filtered, ["География", "ОП"], actual_cols, plan_cols, fact_base_cols)
    by_op["Статус"] = by_op.apply(
        lambda row: _status(row["Выполнение, %"], row[LBL_YOY]), axis=1
    )
    by_op = by_op.sort_values(["Выполнение, %", LBL_FACT_CURR], ascending=[True, False], na_position="last")

    by_dimension = _aggregate(filtered, [dimension], actual_cols, plan_cols, fact_base_cols)
    by_dimension["Доля в продажах, %"] = by_dimension[LBL_FACT_CURR].apply(
        lambda value: _pct(value, fact_curr_total)
    )
    by_dimension["Статус"] = by_dimension.apply(
        lambda row: _status(row["Выполнение, %"], row[LBL_YOY]), axis=1
    )
    by_dimension = by_dimension.sort_values(LBL_FACT_CURR, ascending=False)

    by_geo = _aggregate(filtered, ["География"], actual_cols, plan_cols, fact_base_cols)

    monthly_rows = []
    for month in months:
        a_curr = float(filtered[f"Факт_{month}_{CURR_YEAR}"].sum())
        p_curr = float(filtered[f"План_{month}_{CURR_YEAR}"].sum())
        a_base = float(filtered[f"Факт_{month}_{BASE_YEAR}"].sum())
        monthly_rows.append({
            "Месяц": MONTHS[month - 1],
            LBL_FACT_BASE: a_base,
            LBL_FACT_CURR: a_curr,
            LBL_PLAN_CURR: p_curr,
            "Выполнение, %": _pct(a_curr, p_curr),
            "Отклонение от плана": a_curr - p_curr,
        })
    monthly = pd.DataFrame(monthly_rows)
    monthly[LBL_CUM_FACT_BASE] = monthly[LBL_FACT_BASE].cumsum()
    monthly[LBL_CUM_FACT_CURR] = monthly[LBL_FACT_CURR].cumsum()
    monthly[LBL_CUM_PLAN_CURR] = monthly[LBL_PLAN_CURR].cumsum()

    with overview_tab:
        ui.section("Ключевые показатели")
        k1, k2, k3, k4, k5 = st.columns(5)
        with k1:
            ui.metric(LBL_FACT_CURR, fact_curr_total, kind="money", good=ui.meets_plan(fact_curr_total, plan_curr_total),
                      detail=f"{yoy:+.1f}% к {BASE_YEAR}" if yoy is not None else "нет базы для YoY")
        with k2:
            ui.metric(LBL_PLAN_CURR, plan_curr_total, kind="money")
        with k3:
            ui.metric("Выполнение плана", execution, kind="percent", good=ui.meets_plan(fact_curr_total, plan_curr_total))
        with k4:
            ui.metric("Отклонение от плана", gap, kind="money", good=ui.meets_plan(fact_curr_total, plan_curr_total))
        with k5:
            ui.metric(LBL_FACT_BASE, fact_base_total, kind="money")

        ui.section("Динамика по месяцам")
        month_names = [MONTHS[m - 1] for m in months]
        dyn_fig = go.Figure()
        dyn_fig.add_trace(go.Scatter(
            x=month_names, y=monthly[LBL_FACT_BASE],
            mode="lines+markers", name=LBL_FACT_BASE,
            line=dict(dash="dash"),
        ))
        dyn_fig.add_trace(go.Scatter(
            x=month_names, y=monthly[LBL_FACT_CURR],
            mode="lines+markers", name=LBL_FACT_CURR,
        ))
        dyn_fig.add_trace(go.Scatter(
            x=month_names, y=monthly[LBL_PLAN_CURR],
            mode="lines+markers", name=LBL_PLAN_CURR,
            line=dict(dash="dot"),
        ))
        dyn_fig.update_layout(hovermode="x unified",
                              yaxis_title="Значение из выгрузки",
                              xaxis_title="Месяц")
        ui.chart(_apply_year_palette(dyn_fig), width="stretch")

        ui.section(f"Вклад в изменение продаж: {BASE_YEAR} → {CURR_YEAR}")
        ui.note(
            "Изменение — разница факта за выбранный период и тех же месяцев прошлого года. "
            "Вклад в общий YoY — эта разница, делённая на общий факт базового года, в процентных пунктах."
        )
        st.markdown("### По ОП")
        _render_contribution(by_op, "ОП", fact_base_total, "etm_contribution_op")
        st.markdown(f"### {dimension}")
        _render_contribution(by_dimension, dimension, fact_base_total, "etm_contribution_dimension")

        _render_cumulative_dimensions(etm_context)

        ui.section("Сравнение Севера и Юга")
        if not by_geo.empty:
            geo_show = by_geo[["География", LBL_FACT_CURR, LBL_PLAN_CURR, "Выполнение, %", LBL_FACT_BASE, LBL_YOY]].copy()
            geo_table = geo_show.copy()
            geo_show["Выполнение, %"] = geo_show["Выполнение, %"].round(1)
            geo_show[LBL_YOY] = geo_show[LBL_YOY].round(1)
            left, right = st.columns([1.15, 1])
            with left:
                st.dataframe(_display_df(geo_table), width="stretch", hide_index=True)
            with right:
                geo_fig = px.bar(
                    geo_show, x="География", y="Выполнение, %", color="География",
                    text="Выполнение, %", title="Выполнение плана по географии",
                )
                geo_fig.add_hline(y=100, line_dash="dash", line_color="gray", annotation_text="100%")
                geo_fig.update_layout(showlegend=False, yaxis_title="Выполнение плана, %", xaxis_title="")
                ui.chart(geo_fig, width="stretch")
        else:
            st.info("Для сравнения выберите Север и Юг в фильтре «География».")

        best_op = by_op[by_op["Выполнение, %"].notna()].sort_values("Выполнение, %", ascending=False)
        weak_op = by_op[by_op["Выполнение, %"].notna()].sort_values("Выполнение, %", ascending=True)
        best_name = f"{best_op.iloc[0]['ОП']} · {best_op.iloc[0]['Выполнение, %']:.1f}%" if not best_op.empty else "—"
        weak_name = f"{weak_op.iloc[0]['ОП']} · {weak_op.iloc[0]['Выполнение, %']:.1f}%" if not weak_op.empty else "—"
        extra1, extra2 = st.columns(2)
        with extra1:
            ui.metric("Лучший ОП по выполнению", best_name)
        with extra2:
            ui.metric("ОП с наибольшим отставанием", weak_name)

        ui.section("Рейтинг ОП — зоны внимания вверху")
        op_show = by_op[["География", "ОП", LBL_FACT_CURR, LBL_PLAN_CURR, "Выполнение, %", LBL_YOY, "Отклонение от плана", "Статус"]].copy()
        st.dataframe(_display_df(op_show.head(30)), width="stretch", hide_index=True)

        summary = pd.DataFrame([
            {"Показатель": LBL_FACT_CURR, "Значение": fact_curr_total},
            {"Показатель": LBL_PLAN_CURR, "Значение": plan_curr_total},
            {"Показатель": "Выполнение плана, %", "Значение": execution},
            {"Показатель": LBL_FACT_BASE, "Значение": fact_base_total},
            {"Показатель": LBL_YOY, "Значение": yoy},
            {"Показатель": "Отклонение от плана", "Значение": gap},
        ])
        report = _excel_report(summary, by_op, by_dimension, monthly, filtered)
        st.download_button(
            "📥 Скачать отчёт Excel",
            data=report,
            file_name=f"ETM_аналитика_{kind}_{period_start:02d}-{period_end:02d}_{CURR_YEAR}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
        )

    with dynamics_tab:
        ui.section(f"Факт {BASE_YEAR} и {CURR_YEAR} и план {CURR_YEAR} по месяцам")
        trend_fig = go.Figure()
        trend_fig.add_trace(go.Scatter(x=monthly["Месяц"], y=monthly[LBL_FACT_BASE], mode="lines+markers", name=LBL_FACT_BASE))
        trend_fig.add_trace(go.Scatter(x=monthly["Месяц"], y=monthly[LBL_FACT_CURR], mode="lines+markers", name=LBL_FACT_CURR))
        trend_fig.add_trace(go.Scatter(
            x=monthly["Месяц"], y=monthly[LBL_PLAN_CURR],
            mode="lines+markers", name=LBL_PLAN_CURR,
            line=dict(dash="dot"),
        ))
        trend_fig.update_layout(hovermode="x unified", yaxis_title="Значение из выгрузки", xaxis_title="Месяц")
        ui.chart(_apply_year_palette(trend_fig), width="stretch")

        ui.section("Накопительный итог за выбранный период")
        cumulative_fig = go.Figure()
        cumulative_fig.add_trace(go.Scatter(x=monthly["Месяц"], y=monthly[LBL_CUM_FACT_BASE], mode="lines+markers", name=LBL_CUM_FACT_BASE))
        cumulative_fig.add_trace(go.Scatter(x=monthly["Месяц"], y=monthly[LBL_CUM_FACT_CURR], mode="lines+markers", name=LBL_CUM_FACT_CURR))
        cumulative_fig.add_trace(go.Scatter(x=monthly["Месяц"], y=monthly[LBL_CUM_PLAN_CURR], mode="lines+markers", name=LBL_CUM_PLAN_CURR, line=dict(dash="dash")))
        cumulative_fig.update_layout(hovermode="x unified", yaxis_title="Накопительное значение", xaxis_title="Месяц")
        ui.chart(_apply_year_palette(cumulative_fig), width="stretch")

        ui.section(f"Факт и план {CURR_YEAR} по месяцам")
        plan_fig = go.Figure()
        plan_fig.add_trace(go.Bar(x=monthly["Месяц"], y=monthly[LBL_FACT_CURR], name=LBL_FACT_CURR))
        plan_fig.add_trace(go.Bar(x=monthly["Месяц"], y=monthly[LBL_PLAN_CURR], name=LBL_PLAN_CURR))
        plan_fig.update_layout(barmode="group", yaxis_title="Значение из выгрузки", xaxis_title="Месяц")
        ui.chart(_apply_year_palette(plan_fig), width="stretch")
        st.dataframe(_display_df(monthly), width="stretch", hide_index=True)

        ui.section("Выполнение плана по месяцам, %")
        execution_fig = go.Figure(go.Bar(
            x=monthly["Месяц"], y=monthly["Выполнение, %"],
            text=monthly["Выполнение, %"], texttemplate="%{text:.1f}%",
            hovertemplate="%{x}<br>Выполнение: %{y:.1f}%<extra></extra>",
        ))
        execution_fig.add_hline(y=100, line_dash="dash", annotation_text="План 100%")
        execution_fig.update_layout(yaxis_title="Выполнение плана, %", xaxis_title="Месяц")
        ui.chart(execution_fig, width="stretch", key="etm_monthly_execution",
                        alt="Выполнение плана по месяцам относительно уровня 100 процентов")

        ui.section("Выполнение плана: ОП × месяц")
        heatmap = _op_monthly_execution(filtered, months)
        heat_fig = go.Figure(go.Heatmap(
            z=heatmap.to_numpy(dtype=float, na_value=float("nan")),
            x=heatmap.columns.tolist(), y=heatmap.index.tolist(),
            zmin=0, zmax=200, zmid=100,
            colorscale=[[0, "#d73027"], [0.5, "#ffffbf"], [1, "#1a9850"]],
            colorbar=dict(title="Выполнение, %"),
            texttemplate="%{z:.1f}%", hoverongaps=False,
            hovertemplate="%{y}<br>%{x}<br>Выполнение: %{z:.1f}%<extra></extra>",
        ))
        heat_fig.update_layout(height=max(320, 32 * len(heatmap) + 140),
                               xaxis_title="Месяц", yaxis_title="ОП",
                               yaxis_autorange="reversed", plot_bgcolor="#eeeeee")
        ui.chart(heat_fig, width="stretch", key="etm_op_heatmap",
                        alt="Выполнение месячного плана по каждому офису продаж")
        ui.note("При нулевом плане процент не рассчитывается. Цветовая шкала: 0–200%; значения выше 200% показаны насыщенным зелёным.")

    with op_tab:
        ops = by_op.sort_values(LBL_FACT_CURR, ascending=False)["ОП"].tolist()
        MAX_OP_CHARTS = 12
        if len(ops) > MAX_OP_CHARTS:
            ui.note(f"Показаны {MAX_OP_CHARTS} крупнейших ОП из {len(ops)} — "
                       "сузьте фильтры в боковой панели, чтобы увидеть остальные.")
            ops = ops[:MAX_OP_CHARTS]

        month_names = [MONTHS[m - 1] for m in months]
        for op in ops:
            ui.section(op, card=True)
            op_rows = filtered[filtered["ОП"] == op]
            left, right = st.columns(2)
            with left:
                st.markdown(f"### Динамика по месяцам: {BASE_YEAR} vs {CURR_YEAR}")
                series = [
                    ([float(op_rows[f"Факт_{m}_{BASE_YEAR}"].sum()) for m in months],
                     LBL_FACT_BASE, "dash"),
                    ([float(op_rows[f"Факт_{m}_{CURR_YEAR}"].sum()) for m in months],
                     LBL_FACT_CURR, "solid"),
                    ([float(op_rows[f"План_{m}_{CURR_YEAR}"].sum()) for m in months],
                     LBL_PLAN_CURR, "dot"),
                ]
                fig_op = go.Figure()
                for values, name, dash in series:
                    fig_op.add_trace(go.Scatter(
                        x=month_names, y=values, mode="lines+markers",
                        name=name, line=dict(dash=dash),
                    ))
                fig_op.update_layout(
                    title=op,
                    height=420,
                    margin=dict(t=50, b=30),
                    hovermode="x unified",
                    xaxis_title="",
                    yaxis_title="Значение из выгрузки",
                    legend_title="",
                )
                ui.chart(_apply_year_palette(fig_op), width="stretch", key=f"etm_op_monthly_{op}")
            with right:
                st.markdown(f"### {dimension} по ОП (ТОП-10): {BASE_YEAR} vs {CURR_YEAR}")
                ui.note("ТОП-10 по сумме факта двух лет за выбранный период. Медная черта — план текущего года.")
                pivot = pd.DataFrame({
                    LBL_FACT_BASE: op_rows.groupby(dimension)[fact_base_cols].sum().sum(axis=1),
                    LBL_FACT_CURR: op_rows.groupby(dimension)[actual_cols].sum().sum(axis=1),
                    LBL_PLAN_CURR: op_rows.groupby(dimension)[plan_cols].sum().sum(axis=1),
                })
                pivot["_total"] = pivot[LBL_FACT_BASE] + pivot[LBL_FACT_CURR]
                top10 = pivot.sort_values("_total", ascending=False).head(10)
                # горизонтальный бар рисуется снизу вверх — сортируем по возрастанию,
                # чтобы крупнейшие группы были сверху
                top10 = top10.sort_values(LBL_FACT_CURR)
                fig_top = go.Figure()
                fig_top.add_trace(go.Bar(y=top10.index, x=top10[LBL_FACT_BASE],
                                         orientation="h", name=str(BASE_YEAR)))
                fig_top.add_trace(go.Bar(y=top10.index, x=top10[LBL_FACT_CURR],
                                         orientation="h", name=str(CURR_YEAR)))
                fig_top.add_trace(go.Scatter(
                    x=top10[LBL_PLAN_CURR], y=top10.index,
                    mode="markers", name=LBL_PLAN_CURR,
                    marker=dict(symbol="line-ns", size=24, line=dict(width=3, color=YEAR_SERIES_STYLES[LBL_PLAN_CURR][0])),
                    hovertemplate="%{y}<br>План: %{x:,.0f}<extra></extra>",
                    cliponaxis=False,
                ))
                fig_top.update_layout(
                    title=op,
                    barmode="group",
                    height=420,
                    margin=dict(t=50, b=30),
                    xaxis_title="Значение из выгрузки",
                    yaxis_title="",
                    legend_title="",
                )
                ui.chart(_apply_year_palette(fig_top), width="stretch", key=f"etm_op_top10_{op}")

    with sources_tab:
        ui.render_notes()
