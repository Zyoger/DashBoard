"""Независимый источник еженедельной отчетности и правила его агрегации."""
from io import BytesIO
import re

import pandas as pd
from openpyxl import load_workbook
from numeric_validation import numeric_values

MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
          "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
MONTH_NUMBER = {name.casefold(): i + 1 for i, name in enumerate(MONTHS)}
NETWORKS = ("Русский Свет", "ЭТМ")
SUMMARY_NAMES = {"Север", "Юг", "Регион ЦО", "Толедо Север", *NETWORKS,
                 *(f"{n} {r}" for n in NETWORKS for r in ("Север", "Юг"))}


def parse_weekly(payload: bytes) -> dict:
    """Читает месячные строки; квартальные итоги не прибавляет к месяцам.

    Сохраненные результаты формул берутся из Excel. При отсутствии кэша
    требуется пересохранить книгу в Excel, а не подменять формулу нулем.
    """
    values = load_workbook(BytesIO(payload), data_only=True, read_only=False)
    formulas = load_workbook(BytesIO(payload), data_only=False, read_only=False)
    records, memberships, years = [], {}, set()
    try:
        for sheet in formulas:
            for row in sheet.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.data_type != "f":
                        years.update(re.findall(r"\b20\d{2}\b", cell.value))
        for quarter in range(1, 5):
            title = next((name for name in formulas.sheetnames
                          if re.fullmatch(rf"{quarter}\s*кв\.?", name.strip(), re.I)), None)
            if title is None:
                continue
            sheet, cached = formulas[title], values[title]
            header_row = None
            columns = {}
            for row in sheet.iter_rows(max_row=min(15, sheet.max_row)):
                found = {str(c.value).strip().casefold(): c.column for c in row if c.value is not None}
                if {"дистрибьютор", "период", "план", "факт", "потенциальные отгрузки"} <= found.keys():
                    columns, header_row = found, row[0].row
                    break
            if header_row is None:
                raise ValueError(f"Лист «{title}»: не найдены заголовки отчетности.")
            rows, addresses = [], {}
            for r in range(header_row + 1, sheet.max_row + 1):
                name = cached.cell(r, columns["дистрибьютор"]).value
                period = cached.cell(r, columns["период"]).value
                month = MONTH_NUMBER.get(str(period).strip().casefold())
                if name is None or month is None:
                    continue
                if (month - 1) // 3 + 1 != quarter:
                    raise ValueError(f"Лист «{title}», строка {r}: месяц не соответствует кварталу.")
                name = str(name).strip()
                record = {"name": name, "quarter": quarter, "month": month, "row": r}
                for field, label in [("plan", "план"), ("actual", "факт"), ("potential", "потенциальные отгрузки")]:
                    cell = sheet.cell(r, columns[label])
                    value = cached[cell.coordinate].value
                    if cell.data_type == "f" and value is None:
                        raise ValueError(f"Лист «{title}», {cell.coordinate}: нет результата формулы. Пересохраните книгу в Excel.")
                    record[field] = value
                rows.append(record)
                addresses[(name, month)] = sheet.cell(r, columns["факт"]).coordinate
            if not rows:
                raise ValueError(f"Лист «{title}»: нет месячных строк отчетности.")
            frame = pd.DataFrame(rows)
            if frame.duplicated(["name", "month"]).any():
                raise ValueError(f"Лист «{title}»: повторяются офисы или итоги за один месяц.")
            for field in ["plan", "actual", "potential"]:
                numbers = pd.Series(frame[field].tolist(), index=frame.row.to_numpy())
                frame[field] = numeric_values(numbers, f"{title}: {field}", row_offset=0).to_numpy()
            for name in SUMMARY_NAMES - {"Толедо Север"}:
                if name not in set(frame.name):
                    raise ValueError(f"Лист «{title}»: отсутствуют итоги «{name}».")
            leaf_names = set(frame.name) - SUMMARY_NAMES
            leaf_by_row = {int(row.row): row["name"] for _, row in frame.iterrows() if row["name"] in leaf_names}

            def dependencies(address, seen):
                if address in seen:
                    return set()
                seen.add(address)
                cell = sheet[address]
                if cell.row in leaf_by_row:
                    return {leaf_by_row[cell.row]}
                if cell.data_type != "f":
                    return set()
                refs = re.findall(r"(?<![A-Za-zА-Яа-я0-9_])\$?([A-Z]{1,3})\$?(\d+)\b", cell.value)
                return set().union(*(dependencies(col + r, seen) for col, r in refs))

            mapping = {}
            for region in ["Север", "Юг"]:
                names = set().union(*(dependencies(addresses[(region, m)], set())
                                      for m in sorted(frame.month.unique()) if (region, m) in addresses))
                for name in names:
                    if name in mapping and mapping[name] != region:
                        raise ValueError(f"Лист «{title}»: офис «{name}» включен в оба региона.")
                    mapping[name] = region
            if set(mapping) != leaf_names:
                raise ValueError(f"Лист «{title}»: не удалось определить регион всех офисов по формулам.")
            memberships[quarter] = mapping
            records.extend(frame.to_dict("records"))
        if not records:
            raise ValueError("Не найдены квартальные листы «1кв»–«4кв». Загрузите файл еженедельной отчетности.")
        all_rows = pd.DataFrame(records)
        offices = all_rows.loc[~all_rows.name.isin(SUMMARY_NAMES)].rename(columns={"name": "office"}).copy()
        offices["network"] = offices.office.map(lambda name: next((n for n in (*NETWORKS, "Толедо") if name.startswith(n + " ")), "Другие партнеры"))
        offices["region"] = [memberships[q][name] for q, name in zip(offices.quarter, offices.office)]
        regions = all_rows.loc[all_rows.name.isin(["Север", "Юг"])].rename(columns={"name": "region"}).copy()
        total = all_rows.loc[all_rows.name == "Регион ЦО"].drop(columns="name").copy()
        networks = all_rows.loc[all_rows.name.isin({*NETWORKS, *(f"{n} {r}" for n in NETWORKS for r in ["Север", "Юг"])})].copy()
        networks["network"] = networks.name.map(lambda name: next(n for n in NETWORKS if name == n or name.startswith(n + " ")))
        networks["region"] = [name[len(network):].strip() or "Всего" for name, network in zip(networks.name, networks.network)]
        return {"offices": offices, "regions": regions, "networks": networks, "total": total,
                "year": next(iter(years)) if len(years) == 1 else None}
    finally:
        values.close()
        formulas.close()


def potential_snapshot(source, quarter, months):
    available = source.loc[(source.quarter == quarter) & source.month.isin(months) & source.potential.notna(), "month"]
    return int(available.max()) if not available.empty else None


OFFER_WEIGHT = 0.3


def office_summary(frame, potential_month):
    summary = frame.groupby("office")[["plan", "actual"]].sum(min_count=1)
    summary["potential"] = (frame.loc[frame.month == potential_month].set_index("office").potential
                             if potential_month is not None else float("nan"))
    summary["expected"] = summary.actual + OFFER_WEIGHT * summary.potential
    summary["execution"] = summary.actual.div(summary.plan.where(summary.plan != 0)).mul(100)
    summary["expected_execution"] = summary.expected.div(summary.plan.where(summary.plan != 0)).mul(100)
    summary["gap"] = (summary.plan - summary.actual).clip(lower=0)
    summary["remaining"] = (summary.plan - summary.expected).clip(lower=0)
    return summary.sort_values("plan", ascending=False, kind="stable")


def report_summary(data, quarter, months, potential_month):
    """Обзор ЦО: готовый итог книги, а не сумма офисов на иной базе.

    Фильтры офисов и сетей относятся к детализации. Для региона выбирается
    тот же период и один общий актуальный снимок потенциала.
    """
    source = data["total"]
    monthly = source.loc[(source.quarter == quarter) & source.month.isin(months)]
    monthly = monthly.set_index("month")[["plan", "actual", "potential"]].sort_index()
    if monthly.empty:
        raise ValueError("В строках «Регион ЦО» нет данных за выбранный период.")
    result = monthly[["plan", "actual"]].sum(min_count=1)
    result["potential"] = monthly.loc[potential_month, "potential"] if potential_month in monthly.index else float("nan")
    result["expected"] = result.actual + OFFER_WEIGHT * result.potential
    has_plan = pd.notna(result.plan) and result.plan > 0
    result["execution"] = result.actual / result.plan * 100 if has_plan else float("nan")
    result["expected_execution"] = result.expected / result.plan * 100 if has_plan else float("nan")
    result["remaining"] = max(result.plan - result.expected, 0) if pd.notna(result.expected) else float("nan")
    return result, monthly
