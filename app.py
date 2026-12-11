from io import BytesIO
from pathlib import Path

import pandas as pd
import streamlit as st

from data_loader import load_sales
from plans import load_plans
from winter_theme import render_new_year_theme
from project_analytics import validate_offers, month_bounds, distributor_group
from tabs import tab_dynamics, tab_project, tab_rs, tab_etm, tab_partners, tab_test, tab_weekly

APP_VERSION = "1.3.6"
NEW_YEAR_THEME = True

st.set_page_config(page_title="Dashboard DKS", layout="wide")

ETM_SHEETS = {
    "Товарные категории": ("%ВП ГО DKC по ТГ", "Товарная категория"),
    "Специализации": ("%ВП ГО DKC по спец", "Специализация"),
}

SALES_GEOGRAPHY_DEPENDENTS = ["sales_city", "sales_dist", "sales_material"]
SALES_FILTER_KEYS = ["sales_geography", *SALES_GEOGRAPHY_DEPENDENTS,
                     "sales_base_year", "sales_curr_year"]

MAIN_TAB_FILTERS = {
    "📈 Динамика": "main_filter_sales",
    "🟧 ЭТМ": "main_filter_etm",
    "🟦 Русский Свет": "main_filter_rs",
    "👥 Партнеры": "main_filter_partners",
    "🤝 Проектное взаимодействие": "main_filter_project",
    "📋 Еженедельная отчетность": "main_filter_weekly",
}


def _on_main_tab_change():
    active = st.session_state.get("main_dashboard_tab", "📈 Динамика")
    for tab, key in MAIN_TAB_FILTERS.items():
        st.session_state[key] = tab == active


def _reset_etm_filters():
    for state_key in list(st.session_state.keys()):
        if state_key.startswith("etm_sidebar_"):
            st.session_state.pop(state_key, None)


# Загруженные пользователем файлы живут только в памяти сессии —
# на диск ничего не записывается.
if "sales_bytes" not in st.session_state:
    st.session_state["sales_bytes"] = None
if "sales_engine" not in st.session_state:
    st.session_state["sales_engine"] = "openpyxl"
if "etm_bytes" not in st.session_state:
    st.session_state["etm_bytes"] = None
if "etm_engine" not in st.session_state:
    st.session_state["etm_engine"] = "openpyxl"
if "project_bytes" not in st.session_state:
    st.session_state["project_bytes"] = None
if "weekly_bytes" not in st.session_state:
    st.session_state["weekly_bytes"] = None
if "plans_df" not in st.session_state:
    # стартовый план из data/plans.csv, если файл есть в репозитории
    st.session_state["plans_df"] = load_plans()


def _reset_filter_keys(keys):
    for key in keys:
        st.session_state.pop(key, None)


def _multiselect(label, options, key, default=None, on_change=None, args=None):
    """Мультивыбор с очисткой устаревших значений при изменении родительских фильтров."""
    options = list(options)
    if key in st.session_state:
        current = st.session_state[key]
        if not isinstance(current, list):
            current = []
        st.session_state[key] = [value for value in current if value in options]
    else:
        # Явно задаём состояние: после сброса Streamlit не должен
        # восстанавливать прежний пустой выбор существующего виджета.
        st.session_state[key] = list(default) if default is not None else []
    return st.multiselect(label, options, key=key, on_change=on_change, args=args)


def _project_multiselect(label, series, key, on_change=None, args=None):
    options = sorted(series.fillna("(не указано)").astype(str).unique().tolist())
    return _multiselect(label, options, key, default=options, on_change=on_change, args=args)


# =====================================================================
# ЕДИНАЯ БОКОВАЯ ПАНЕЛЬ: загрузка источников и все фильтры приложения
# =====================================================================
with st.sidebar:
    with st.container(gap=None):
        with st.container(horizontal=True, horizontal_alignment="center", gap=None):
            st.image(str(Path(__file__).resolve().parent / "assets" / "dkc_logo.svg"), width=160, alt="Логотип ДКС")
        st.title("Параметры отчёта")
    with st.expander("📂 Загрузка данных", expanded=True):
        with st.container(gap=None):
            sales_upload = st.file_uploader(
                "Данные из Аналайзера (.xlsx или .xlsb)", type=["xlsx", "xlsb"], key="sales_file_uploader"
            )
            if sales_upload is not None:
                payload = sales_upload.getvalue()
                if payload != st.session_state["sales_bytes"]:
                    st.session_state["sales_bytes"] = payload
                    st.session_state["sales_engine"] = (
                        "pyxlsb" if sales_upload.name.lower().endswith(".xlsb") else "openpyxl"
                    )
                    for state_key in SALES_FILTER_KEYS:
                        st.session_state.pop(state_key, None)
                    tab_rs.reset_sidebar_filters()
                    st.cache_data.clear()

            if st.session_state["sales_bytes"] is not None and st.button(
                "🗑 Очистить загруженный файл продаж", key="clear_sales"
            ):
                st.session_state["sales_bytes"] = None
                for state_key in SALES_FILTER_KEYS:
                    st.session_state.pop(state_key, None)
                tab_rs.reset_sidebar_filters()
                st.cache_data.clear()
                st.rerun()

            etm_upload = st.file_uploader(
                "Файл ЭТМ (.xlsx или .xlsb)", type=["xlsx", "xlsb"], key="etm_file_uploader"
            )
            if etm_upload is not None:
                payload = etm_upload.getvalue()
                if payload != st.session_state["etm_bytes"]:
                    st.session_state["etm_bytes"] = payload
                    st.session_state["etm_engine"] = (
                        "pyxlsb" if etm_upload.name.lower().endswith(".xlsb") else "openpyxl"
                    )
                    _reset_etm_filters()
                    st.cache_data.clear()

            if st.session_state["etm_bytes"] is not None and st.button(
                "🗑 Очистить загруженный файл ЭТМ", key="clear_etm"
            ):
                st.session_state["etm_bytes"] = None
                _reset_etm_filters()
                st.cache_data.clear()
                st.rerun()

            project_upload = st.file_uploader(
                "Файлы проектного взаимодействия (.xlsx)", type=["xlsx"], accept_multiple_files=True, key="project_file_uploader"
            )
            if project_upload:
                payload = tuple(item.getvalue() for item in project_upload)
                if payload != st.session_state["project_bytes"]:
                    st.session_state["project_bytes"] = payload
                    for state_key in list(st.session_state.keys()):
                        if state_key.startswith("project_sidebar_"):
                            st.session_state.pop(state_key, None)
                    st.cache_data.clear()

            if st.session_state["project_bytes"] is not None and st.button(
                "🗑 Очистить файл проектного взаимодействия", key="clear_project"
            ):
                st.session_state["project_bytes"] = None
                for state_key in list(st.session_state.keys()):
                    if state_key.startswith("project_") and state_key != "project_bytes":
                        st.session_state.pop(state_key, None)
                st.cache_data.clear()
                st.rerun()

            weekly_upload = st.file_uploader(
                "Еженедельная отчетность (.xlsx)", type=["xlsx"], key="weekly_file_uploader"
            )
            if weekly_upload is not None:
                payload = weekly_upload.getvalue()
                if payload != st.session_state["weekly_bytes"]:
                    st.session_state["weekly_bytes"] = payload
                    st.session_state["weekly_filename"] = weekly_upload.name
                    tab_weekly.reset_filters()
            if st.session_state["weekly_bytes"] is not None:
                st.button("Очистить еженедельную отчетность", key="clear_weekly", on_click=tab_weekly.clear_source)

            st.caption("Файлы обрабатываются только в памяти текущей сессии.")

    # ------------------------- ПРОДАЖИ -------------------------------
    sales = None
    base = pd.DataFrame()
    plans = st.session_state["plans_df"]
    years = []
    city, dist, material = [], [], []
    base_year = curr_year = None
    sales_error = None

    if st.session_state["sales_bytes"] is not None:
        @st.cache_data(show_spinner="Читаю файл продаж…")
        def _load_sales(payload: bytes, engine: str):
            return load_sales(BytesIO(payload), engine=engine)

        try:
            sales = _load_sales(
                st.session_state["sales_bytes"],
                st.session_state["sales_engine"],
            )
            years = sorted(int(y) for y in sales["Год"].dropna().unique())

            with st.expander("🔎 Фильтры динамики", expanded=st.session_state.get("main_dashboard_tab", "📈 Динамика") == "📈 Динамика", key="main_filter_sales", on_change="rerun"):
                st.caption("Эти фильтры не влияют на «Русский Свет»: у него отдельный блок ниже.")
                zones = sales["Город"].map(tab_etm._city_zone)
                geography_options = sorted(zones.unique())
                geography = _multiselect(
                    "География", geography_options, "sales_geography", default=geography_options,
                    on_change=_reset_filter_keys, args=(SALES_GEOGRAPHY_DEPENDENTS,),
                )
                scoped_sales = sales.loc[zones.isin(geography)]
                cities = sorted(scoped_sales["Город"].dropna().unique())
                city = _multiselect("Город", cities, "sales_city", cities)

                dists = sorted(scoped_sales["Дистрибьютор"].dropna().unique())
                dist = _multiselect("Дистрибьютор", dists, "sales_dist", dists)

                mats = (scoped_sales[["Код_материала", "Материал"]]
                        .drop_duplicates()
                        .sort_values("Код_материала")["Материал"]
                        .tolist())
                material = _multiselect("Материал", mats, "sales_material", mats)

                st.subheader("Сравнение годов (YoY)")
                if years:
                    default_base = max(0, len(years) - 2)
                    default_curr = max(0, len(years) - 1)
                    base_year = st.selectbox(
                        "Базовый год (прошлый)", years,
                        index=default_base, key="sales_base_year"
                    )
                    curr_year = st.selectbox(
                        "Отчётный год (текущий)", years,
                        index=default_curr, key="sales_curr_year"
                    )
                    if base_year == curr_year:
                        st.warning("Базовый и отчётный годы совпадают — YoY будет 0/∞.")

            base = scoped_sales[
                scoped_sales["Город"].isin(city)
                & scoped_sales["Дистрибьютор"].isin(dist)
                & scoped_sales["Материал"].isin(material)
            ].copy()
        except Exception as exc:
            sales_error = str(exc)
            st.error(f"Ошибка чтения файла продаж: {exc}")
    else:
        st.info("Загрузите файл продаж в разделе «Загрузка данных», чтобы открыть вкладки продаж.")

    rs_filters = tab_rs.sidebar_filters(sales, expanded=st.session_state.get("main_dashboard_tab") == "🟦 Русский Свет") if sales is not None else None

    # --------------------------- ЭТМ ---------------------------------
    etm_context = None
    etm_error = None
    etm_summary_source = None

    # Фильтры ЭТМ показываем только после загрузки файла.
    if st.session_state["etm_bytes"] is not None:
        with st.expander("🟧 Фильтры ЭТМ", expanded=st.session_state.get("main_dashboard_tab") == "🟧 ЭТМ", key="main_filter_etm", on_change="rerun"):
            etm_kind = st.radio(
                "Разрез аналитики",
                list(ETM_SHEETS),
                horizontal=False,
                key="etm_kind_sidebar",
            )
            sheet_name, dimension = ETM_SHEETS[etm_kind]
            try:
                etm_df, etm_fact_months = tab_etm._read_etm(
                    st.session_state["etm_bytes"], sheet_name,
                    engine=st.session_state["etm_engine"],
                    expected_dimension=dimension,
                )

                filter_fields = [
                    "Макрорегион ДКС", "География", "Тип подразделения",
                    "ОП", "ПОК",
                ]
                selected_filters = {}
                filter_keys = {
                    "Макрорегион ДКС": "etm_sidebar_v104_macro",
                    "География": "etm_sidebar_v104_geo",
                    "Тип подразделения": "etm_sidebar_v104_unit_type",
                    "ОП": "etm_sidebar_v104_op",
                    "ПОК": "etm_sidebar_v104_pok",
                }

                for field in filter_fields:
                    # Каждый следующий фильтр показывает только значения,
                    # доступные после применения предыдущих фильтров.
                    options_df = etm_df.copy()
                    for previous_field in filter_fields[:filter_fields.index(field)]:
                        chosen = selected_filters.get(previous_field, [])
                        options_df = options_df[
                            options_df[previous_field].astype(str).isin(chosen)
                        ]
                    options = sorted(options_df[field].dropna().astype(str).unique())
                    default = options
                    if field == "Макрорегион ДКС":
                        default = [value for value in options if value == "Центр (ЦО)"]
                    elif field == "Тип подразделения":
                        default = [value for value in options if value == "ОП"]
                    elif field == "ПОК":
                        default = [value for value in options if value.startswith("DKC (138+2572")]
                    downstream_keys = [filter_keys[name] for name in filter_fields[filter_fields.index(field) + 1:]]
                    downstream_keys += [f"etm_sidebar_v104_dimension_{kind}" for kind in ETM_SHEETS]
                    selected_filters[field] = _multiselect(
                        field, options, filter_keys[field], default=default,
                        on_change=_reset_filter_keys, args=(downstream_keys,),
                    )

                filtered_etm = etm_df.copy()
                for field in filter_fields:
                    chosen = selected_filters[field]
                    if chosen:
                        filtered_etm = filtered_etm[
                            filtered_etm[field].astype(str).isin(chosen)
                        ]
                    else:
                        filtered_etm = filtered_etm.iloc[0:0]

                dimension_options = sorted(
                    filtered_etm[dimension].dropna().astype(str).unique()
                )
                selected_dimensions = _multiselect(
                    dimension,
                    dimension_options,
                    f"etm_sidebar_v104_dimension_{etm_kind}",
                    dimension_options,
                )
                if selected_dimensions:
                    filtered_etm = filtered_etm[
                        filtered_etm[dimension].astype(str).isin(selected_dimensions)
                    ]
                else:
                    filtered_etm = filtered_etm.iloc[0:0]

                available_months = etm_fact_months
                if available_months:
                    period_start = st.selectbox(
                        "Период с",
                        available_months,
                        format_func=lambda month: f"{tab_etm.MONTHS[month - 1]} {tab_etm.CURR_YEAR}",
                        key="etm_sidebar_period_start",
                    )
                    end_months = [month for month in available_months if month >= period_start]
                    end_key = "etm_sidebar_period_end"
                    if st.session_state.get(end_key) not in end_months:
                        st.session_state[end_key] = end_months[-1]
                    period_end = st.selectbox(
                        "Период по",
                        end_months,
                        format_func=lambda month: f"{tab_etm.MONTHS[month - 1]} {tab_etm.CURR_YEAR}",
                        key=end_key,
                    )
                else:
                    period_start = period_end = None
                    st.warning("В загруженной выгрузке ЭТМ не найдены месяцы с фактическими данными.")

                st.button(
                    "↩️ Сбросить фильтры ЭТМ", key="etm_sidebar_reset",
                    on_click=_reset_etm_filters,
                )

                etm_context = {
                    "df": etm_df,
                    "filtered": filtered_etm,
                    "kind": etm_kind,
                    "dimension": dimension,
                    "selected_filters": selected_filters,
                    "selected_dimensions": selected_dimensions,
                    "period_start": period_start,
                    "period_end": period_end,
                    "fact_months": etm_fact_months,
                }
                # Каждый разрез читается со своего листа: категории и
                # специализации нельзя объединять, иначе суммы задвоятся.
                overview_dimensions = {}
                overview_dimension_errors = {}
                for overview_kind, (overview_sheet, overview_dimension) in ETM_SHEETS.items():
                    try:
                        if overview_kind == etm_kind:
                            overview_rows, overview_months = filtered_etm, etm_fact_months
                        else:
                            overview_rows, overview_months = tab_etm._read_etm(
                                st.session_state["etm_bytes"], overview_sheet,
                                engine=st.session_state["etm_engine"],
                                expected_dimension=overview_dimension,
                            )
                            for field, chosen in selected_filters.items():
                                overview_rows = overview_rows[overview_rows[field].astype(str).isin(chosen)]
                        overview_dimensions[overview_dimension] = (overview_rows, overview_months)
                    except ValueError as exc:
                        overview_dimension_errors[overview_dimension] = str(exc)
                etm_context["overview_dimensions"] = overview_dimensions
                etm_context["overview_dimension_errors"] = overview_dimension_errors
            except Exception as exc:
                etm_error = str(exc)
                st.error(f"Не удалось прочитать выгрузку ЭТМ: {exc}")

        # Сводная динамики использует отдельный разрез из того же файла,
        # независимо от выбранных пользователем фильтров вкладки ЭТМ.
        if sales is not None:
            for summary_sheet, summary_dimension in ETM_SHEETS.values():
                try:
                    etm_summary_source, _ = tab_etm._read_etm(
                        st.session_state["etm_bytes"], summary_sheet,
                        engine=st.session_state["etm_engine"],
                        expected_dimension=summary_dimension,
                    )
                    break
                except Exception:
                    # Ошибка источника уже показывается в разделе ЭТМ.
                    continue

    # ---------------------- ПРОЕКТНОЕ ВЗАИМОДЕЙСТВИЕ ----------------------
    project_df = None
    project_filtered_df = None
    project_comparison_df = None
    project_error = None
    project_filters = {}
    if st.session_state["project_bytes"] is not None:
        try:
            project_payload = st.session_state["project_bytes"]
            project_payload = (project_payload,) if isinstance(project_payload, bytes) else project_payload
            project_df = pd.concat([tab_project.parse_project_file(payload) for payload in project_payload], ignore_index=True)
            validate_offers(project_df)
            project_df["Группа дистрибьютора"] = project_df["Дистрибьютор"].map(distributor_group)
            with st.expander("🤝 Фильтры проектного взаимодействия", expanded=st.session_state.get("main_dashboard_tab") == "🤝 Проектное взаимодействие", key="main_filter_project", on_change="rerun"):
                group_options = sorted(project_df["Группа дистрибьютора"].unique().tolist())
                project_group = st.selectbox("Дистрибьютор (сеть)", ["Все дистрибьюторы"] + group_options,
                    key="project_sidebar_group", on_change=_reset_filter_keys,
                    args=(["project_sidebar_dist", "project_sidebar_city"],))
                group_source = project_df if project_group == "Все дистрибьюторы" else project_df[project_df["Группа дистрибьютора"] == project_group]
                project_distributors = _project_multiselect(
                    "Дистрибьютор / филиал", group_source["Дистрибьютор"], "project_sidebar_dist",
                    on_change=_reset_filter_keys, args=(["project_sidebar_city"],)
                )
                city_source = group_source[
                    group_source["Дистрибьютор"].fillna("(не указано)").astype(str).isin(project_distributors)
                ] if project_distributors else group_source.iloc[0:0]
                project_cities = _project_multiselect(
                    "Город", city_source["Город"], "project_sidebar_city"
                )
                project_industries = _project_multiselect(
                    "Подотрасль", project_df["Подотрасль"], "project_sidebar_industry"
                )
                project_stages = _project_multiselect(
                    "Стадия", project_df["Стадия"], "project_sidebar_stage"
                )
                project_managers = _project_multiselect(
                    "Ответственный", project_df["Ответственный"], "project_sidebar_manager"
                )
                project_clients = _project_multiselect(
                    "Конечный клиент", project_df["Конечный клиент"], "project_sidebar_client"
                )
                valid_project_dates = project_df["Дата создания"].dropna()
                if not valid_project_dates.empty:
                    project_year = int(valid_project_dates.dt.year.max())
                    month_names = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
                    start_month = st.selectbox("Начальный месяц сравнения", range(1, 13), format_func=lambda m: month_names[m - 1], key="project_sidebar_compare_start_month")
                    end_options = list(range(start_month, 13))
                    if st.session_state.get("project_sidebar_compare_end_month", 10) not in end_options:
                        st.session_state["project_sidebar_compare_end_month"] = end_options[-1]
                    end_month = st.selectbox("Конечный месяц сравнения", end_options, index=end_options.index(10) if 10 in end_options else len(end_options) - 1, format_func=lambda m: month_names[m - 1], key="project_sidebar_compare_end_month")
                    project_compare_base = month_bounds(f"{project_year - 1}-{start_month:02d}", f"{project_year - 1}-{end_month:02d}")
                    project_compare_current = month_bounds(f"{project_year}-{start_month:02d}", f"{project_year}-{end_month:02d}")
                    st.caption(f"Сравниваются {project_year - 1} и {project_year} годы по выбранным месяцам.")
                else:
                    project_compare_base = project_compare_current = ()
                if st.button("↩️ Сбросить фильтры проектов", key="project_sidebar_reset"):
                    for state_key in list(st.session_state.keys()):
                        if state_key.startswith("project_sidebar_"):
                            st.session_state.pop(state_key, None)
                    st.rerun()

            project_filtered_df = group_source[
                group_source["Дистрибьютор"].fillna("(не указано)").astype(str).isin(project_distributors)
                & group_source["Город"].fillna("(не указано)").astype(str).isin(project_cities)
                & group_source["Подотрасль"].fillna("(не указано)").astype(str).isin(project_industries)
                & group_source["Стадия"].fillna("(не указано)").astype(str).isin(project_stages)
                & group_source["Ответственный"].fillna("(не указано)").astype(str).isin(project_managers)
                & group_source["Конечный клиент"].fillna("(не указано)").astype(str).isin(project_clients)
            ].copy()
            project_comparison_df = project_filtered_df.copy()
            project_filters = {
                "distributor_group": project_group,
                "distributors": project_distributors,
                "cities": project_cities,
                "industries": project_industries,
                "stages": project_stages,
                "managers": project_managers,
                "clients": project_clients,
                "compare_base": project_compare_base,
                "compare_current": project_compare_current,
            }
        except Exception as exc:
            project_df = None
            project_filtered_df = None
            project_comparison_df = None
            project_error = str(exc)
            st.error(f"Не удалось прочитать файл проектного взаимодействия: {exc}")
    else:
        project_df = None
        project_filtered_df = None
        project_error = None

    if st.session_state.get("main_dashboard_tab") == "👥 Партнеры":
        with st.expander("👥 Фильтры партнёров", expanded=True, key="main_filter_partners", on_change="rerun"):
            st.info("Для раздела «Партнеры» фильтры пока не предусмотрены.")

    weekly_context = None
    if st.session_state["weekly_bytes"] is not None:
        with st.expander("📋 Фильтры еженедельной отчетности",
                         expanded=st.session_state.get("main_dashboard_tab") == "📋 Еженедельная отчетность",
                         key="main_filter_weekly", on_change="rerun"):
            weekly_context = tab_weekly.sidebar_filters(
                st.session_state["weekly_bytes"], st.session_state.get("weekly_filename", "Еженедельная отчетность.xlsx")
            )
    st.caption(f"Версия приложения: **{APP_VERSION}**")
    winter_enabled = NEW_YEAR_THEME and st.toggle(
        "Новогодняя тема", value=True, key="winter_theme_enabled"
    )

if winter_enabled:
    render_new_year_theme()

# =====================================================================
# СТАРТОВЫЙ ЭКРАН — пока не загружен ни один источник данных
# =====================================================================
if (st.session_state["sales_bytes"] is None
        and st.session_state["etm_bytes"] is None
        and st.session_state["project_bytes"] is None
        and st.session_state["weekly_bytes"] is None):
    st.title("Аналитика продаж ДКС")
    st.markdown("Откройте **«Загрузка данных»** в боковой панели и добавьте файл нужного источника.")
    st.html(Path(__file__).resolve().parent / "assets" / "start_page.html")
    with st.expander("История изменений", expanded=False, icon=":material/history:"):
        changelog = Path(__file__).resolve().parent / "CHANGELOG.md"
        if changelog.is_file():
            for section in changelog.read_text(encoding="utf-8").split("\n## ")[1:]:
                title, _, changes = section.partition("\n")
                with st.expander(title.strip(), expanded=False, type="compact"):
                    st.markdown(changes.strip())
        else:
            st.info("История изменений пока недоступна.")
    st.stop()

# =====================================================================
# ОБЩИЙ КОНТЕКСТ ДЛЯ ВКЛАДОК
# =====================================================================
ctx = {
    "sales": sales if sales is not None else pd.DataFrame(),
    "base": base,
    "plans": plans,
    "city": city,
    "dist": dist,
    "material": material,
    "base_year": base_year,
    "curr_year": curr_year,
    "years": years,
    "sales_error": sales_error,
    "etm": etm_context,
    "etm_summary_source": etm_summary_source,
    "etm_error": etm_error,
    "project_df": project_df,
    "project_filtered_df": project_filtered_df,
    "project_comparison_df": project_comparison_df,
    "project_filters": project_filters,
    "project_error": project_error,
}

# =====================================================================
# ВКЛАДКИ — только визуализация и аналитика
# =====================================================================
tab_dynamics_view, tab_etm_view, tab_rs_view, tab_partners_view, tab_project_view, tab_weekly_view, tab_test_view = st.tabs([
    "📈 Динамика",
    "🟧 ЭТМ",
    "🟦 Русский Свет",
    "👥 Партнеры",
    "🤝 Проектное взаимодействие",
    "📋 Еженедельная отчетность",
    "🧪 Тест",
], key="main_dashboard_tab", on_change=_on_main_tab_change)

with tab_dynamics_view:
    if sales is None:
        st.info("Для отображения динамики загрузите файл продаж в боковой панели.")
    elif base.empty:
        st.warning("По выбранным фильтрам продаж нет данных.")
    else:
        tab_dynamics.render(ctx)

with tab_project_view:
    tab_project.render(ctx)

with tab_rs_view:
    if sales is None:
        st.info("Для работы раздела загрузите файл продаж в боковой панели.")
    else:
        tab_rs.render(dict(ctx, **rs_filters))

with tab_etm_view:
    tab_etm.render(ctx)

with tab_partners_view:
    if sales is None:
        st.info("Для работы раздела загрузите файл продаж в боковой панели.")
    else:
        tab_partners.render(ctx)

with tab_weekly_view:
    tab_weekly.render(weekly_context)

if tab_test_view.open:
    with tab_test_view:
        tab_test.render()
