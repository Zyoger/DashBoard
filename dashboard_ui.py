"""Общие элементы отчетов: карточки, заголовки, графики и пояснения."""
from contextvars import ContextVar
from functools import wraps
from html import escape
import math

import streamlit as st

BASE, FACT, PLAN, POTENTIAL = "#94A3B8", "#4F46E5", "#B45309", "#0D9488"
_notes = ContextVar("dashboard_notes", default=None)

STYLE = """<style>
.dashboard-kpi {display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);
 align-items:center;gap:12px;min-height:48px;}
.dashboard-kpi-label {font-size:18px;font-weight:500;line-height:1.3;overflow-wrap:anywhere;}
.dashboard-kpi-value {text-align:right;overflow-wrap:anywhere;font-size:clamp(20px,1.6vw,32px);font-weight:650;
 line-height:1.2;font-variant-numeric:tabular-nums;}
.dashboard-kpi-good {color:light-dark(#087f5b,#6bd4a5);}
.dashboard-kpi-bad {color:light-dark(#a92735,#ff858d);}
.dashboard-kpi-detail {grid-column:1/-1;font-size:13px;line-height:1.3;}
</style>"""


def report(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        token = _notes.set([])
        st.html(STYLE)
        try:
            return function(*args, **kwargs)
        finally:
            _notes.reset(token)
    return wrapped


def note(text, **kwargs):
    """Собирает пояснения только в пределах одного запуска отчета."""
    notes = _notes.get()
    if notes is not None and text not in notes:
        notes.append(str(text))


def render_notes():
    section("Пояснения к отчету")
    for text in _notes.get() or []:
        st.markdown(text)
    if not _notes.get():
        st.info("Дополнительных пояснений для выбранных данных нет.")


def meets_plan(actual, plan):
    if actual is None or plan is None:
        return None
    if not math.isfinite(float(actual)) or not math.isfinite(float(plan)) or plan <= 0:
        return None
    return bool(actual >= plan)


def positive(value):
    if value is None or not math.isfinite(float(value)):
        return None
    return bool(value >= 0)


def money(value):
    if value is None or not math.isfinite(float(value)):
        return "—"
    amount = float(value) / 1e6
    number = f"{amount:,.1f}" if abs(value) >= 100_000 or value == 0 else f"{amount:.6f}".rstrip("0").rstrip(".")
    return number.replace(",", " ") + " млн"


def metric(label, value, *, kind="text", good=None, detail=None, border=True):
    raw = value if kind in ("money", "number", "percent") else ""
    if kind == "money":
        display = money(value)
    elif kind == "percent":
        display = f"{value:.1f}%" if value is not None and math.isfinite(float(value)) else "—"
    elif kind == "number":
        display = f"{value:,.0f}".replace(",", " ") if value is not None else "—"
    else:
        display = str(value)
    state = "" if good is None else " dashboard-kpi-good" if good else " dashboard-kpi-bad"
    detail_html = f'<div class="dashboard-kpi-detail">{escape(str(detail))}</div>' if detail else ""
    with st.container(border=border, gap=None, height="stretch"):
        st.html(f'<div class="dashboard-kpi" role="group" aria-label="{escape(label, quote=True)}" '
                f'data-label="{escape(label, quote=True)}" data-raw="{escape(str(raw), quote=True)}">'
                f'<span class="dashboard-kpi-label">{escape(label)}</span>'
                f'<span class="dashboard-kpi-value{state}">{escape(display)}</span>{detail_html}</div>')


def section(title, *, card=False, **kwargs):
    st.subheader(f":blue[{title}]" if card else title, divider="gray" if card else "blue", **kwargs)


def chart(figure, *args, **kwargs):
    """Не меняет данные, типы графиков, высоты и индивидуальные отметки плана."""
    figure.update_layout(font=dict(size=13), hoverlabel=dict(font_size=13))
    figure.update_layout(legend=dict(orientation="h"))
    config = dict(kwargs.pop("config", {}) or {})
    config["scrollZoom"] = False
    kwargs.setdefault("width", "stretch")
    return st.plotly_chart(figure, *args, config=config, **kwargs)
