import streamlit as st
import dashboard_ui as ui


@ui.report
def render(ctx):
    st.title("Партнеры — аналитика продаж")
    overview, sources = st.tabs(["Обзор", "Исходные данные"])
    with overview:
        st.info("📌 Раздел в разработке. Данные будут добавлены позже.")
        st.markdown(
            """
            Планируется:
            - реестр партнёров;
            - продажи по партнёрам;
            - сравнение год к году.
            """
        )
    with sources:
        ui.section("О разделе")
        st.markdown("Раздел партнёров находится в разработке. Данные и расчёты пока отсутствуют.")
