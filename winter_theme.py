from base64 import b64encode
from functools import lru_cache
from pathlib import Path

import streamlit as st


@lru_cache(maxsize=1)
def _winter_markup():
    assets = Path(__file__).resolve().parent / "assets"
    template = (assets / "winter_theme.html").read_text(encoding="utf-8")
    for token, filename in (("{{fir}}", "winter_fir.webp"), ("{{logo}}", "dkc_logo.svg")):
        template = template.replace(token, b64encode((assets / filename).read_bytes()).decode("ascii"))
    return template


def render_new_year_theme():
    st.html(_winter_markup())
