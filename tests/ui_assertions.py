"""Чтение точного значения из карточки без привязки теста к округлению в млн."""
from html.parser import HTMLParser


def metric_value(block, label):
    found = []

    class Reader(HTMLParser):
        def handle_starttag(self, tag, attrs):
            data = dict(attrs)
            if data.get("data-label") == label and data.get("data-raw"):
                found.append(float(data["data-raw"]))

    for element in block.get("html"):
        Reader().feed(element.proto.body)
    if not found:
        raise AssertionError(f"Карточка «{label}» не найдена")
    return f"{found[0]:,.0f}".replace(",", " ")
