"""Fill an Inscape template from confirmed trip data."""

import argparse
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from xml.dom import minidom
from xml.dom.minidom import Document, Element
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from agent.odometer import calculate_odometer_delta_km

SHEET = "xl/worksheets/sheet1.xml"
STYLES = "xl/styles.xml"
WORKBOOK = "xl/workbook.xml"
SEOUL = ZoneInfo("Asia/Seoul")
EXCEL_EPOCH = date(1899, 12, 30)
ROW_LIMITS = {"corporate": (5, 31), "personal": (10, 80)}
SHEET_NAMES = {"corporate": "Sheet1", "personal": "개인경비 청구 내역서"}
PERSONAL_TEXT = {
    "C": "account", "D": "trip_type", "E": "vendor", "F": "origin",
    "G": "waypoint", "H": "destination", "Q": "project_name", "R": "note",
}
PERSONAL_COSTS = {
    "K": "toll_krw", "L": "parking_krw", "M": "per_diem_krw",
    "N": "holiday_work_krw", "O": "other_krw",
}


def _tag(element, name: str) -> Element:
    return element.getElementsByTagName(name)[0]


def _decimal(value, field: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except ArithmeticError as error:
        raise ValueError(f"{field} must be numeric") from error
    if not number.is_finite() or number < 0:
        raise ValueError(f"{field} must be finite and nonnegative")
    return number


def _text(data: dict, key: str) -> str:
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    return value.strip()


def _local_datetime(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.utcoffset() is None:
        raise ValueError("운행 시각에는 UTC 오프셋이 필요합니다")
    return timestamp.astimezone(SEOUL)


def _serial(day: date) -> int:
    return (day - EXCEL_EPOCH).days


def _time_number(timestamp: datetime) -> Decimal:
    seconds = timestamp.hour * 3600 + timestamp.minute * 60 + timestamp.second
    return Decimal(seconds) / Decimal(86400)


def _set_cell(
    document: Document, cell: Element, value: str | Decimal | int, *, cached=False
) -> None:
    if bool(cell.getElementsByTagName("f")) != cached:
        raise ValueError(f"셀 {cell.getAttribute('r')}의 수식이 지정 양식과 일치하지 않습니다")
    for child in list(cell.childNodes):
        if child.nodeName in ("v", "is"):
            cell.removeChild(child)
    if isinstance(value, str) and not cached:
        cell.setAttribute("t", "inlineStr")
        inline = document.createElement("is")
        text = document.createElement("t")
        text.appendChild(document.createTextNode(value))
        inline.appendChild(text)
        cell.appendChild(inline)
        return

    cell.setAttribute("t", "str" if isinstance(value, str) else "n")
    node = document.createElement("v")
    text = format(value, "f") if isinstance(value, Decimal) else str(value)
    node.appendChild(document.createTextNode(text))
    cell.appendChild(node)


def _date_time_styles(styles: Document, cells: dict[str, Element], last: int) -> None:
    root = styles.documentElement
    xfs = _tag(root, "cellXfs")
    num_formats = root.getElementsByTagName("numFmts")
    if num_formats:
        formats = num_formats[0]
    else:
        formats = root.insertBefore(styles.createElement("numFmts"), _tag(root, "fonts"))
    existing_ids = {int(node.getAttribute("numFmtId")) for node in formats.getElementsByTagName("numFmt")}
    created_styles = {}
    for columns, pattern in (("AC", "m/d"), ("BD", "hh:mm:ss")):
        format_id = str(max({163, *existing_ids}) + 1)
        existing_ids.add(int(format_id))
        number_format = styles.createElement("numFmt")
        number_format.setAttribute("numFmtId", format_id)
        number_format.setAttribute("formatCode", pattern)
        formats.appendChild(number_format)
        for row in range(5, last + 1):
            for column in columns:
                cell = cells[f"{column}{row}"]
                original_style = int(cell.getAttribute("s") or 0)
                key = (original_style, format_id)
                if key not in created_styles:
                    all_styles = xfs.getElementsByTagName("xf")
                    clone = all_styles[original_style].cloneNode(deep=True)
                    clone.setAttribute("numFmtId", format_id)
                    clone.setAttribute("applyNumberFormat", "1")
                    created_styles[key] = str(len(all_styles))
                    xfs.appendChild(clone)
                cell.setAttribute("s", created_styles[key])
    formats.setAttribute("count", str(len(formats.getElementsByTagName("numFmt"))))
    xfs.setAttribute("count", str(len(xfs.getElementsByTagName("xf"))))


def _corporate_values(trip: dict, start: datetime, end: datetime, distance: Decimal) -> dict:
    unit = trip["odometer_unit"]
    start_odometer = _decimal(trip["odometer_start"], "odometer_start")
    end_odometer = _decimal(trip["odometer_end"], "odometer_end")
    factor = Decimal("1.609344") if unit == "mi" else Decimal(1)
    values = {
        "A": _serial(start.date()), "B": _time_number(start),
        "C": _serial(end.date()), "D": _time_number(end),
        "E": _text(trip, "department"), "F": _text(trip, "driver_name"),
        "G": start_odometer * factor, "H": end_odometer * factor, "I": distance,
        "J": _text(trip, "destination"), "L": _text(trip, "card_type"),
    }
    liters, amount = (trip.get(key) for key in ("fuel_liters", "fuel_amount_krw"))
    if liters is not None or amount is not None:
        quantity = "" if liters is None else f"{_decimal(liters, 'fuel_liters'):,f}"
        payment = "" if amount is None else f"{_decimal(amount, 'fuel_amount_krw'):,f}"
        values["K"] = f"{quantity} / {payment}".strip()
    return values


def _fill_workbook(archive: ZipFile, form: str, header: dict, trips: list[dict]) -> dict:
    first, last = ROW_LIMITS[form]
    if not 1 <= len(trips) <= last - first + 1:
        raise ValueError(f"{form} 양식에는 한 파일당 {last - first + 1}건을 입력할 수 있습니다")
    workbook = minidom.parseString(archive.read(WORKBOOK))
    if _tag(workbook, "sheet").getAttribute("name") != SHEET_NAMES[form]:
        raise ValueError("선택한 서식과 엑셀 시트가 일치하지 않습니다")
    sheet = minidom.parseString(archive.read(SHEET))
    cells = {cell.getAttribute("r"): cell for cell in sheet.getElementsByTagName("c")}
    marker = "G" if form == "corporate" else "A"
    if any(cells[f"{marker}{row}"].getElementsByTagName("v") or
           cells[f"{marker}{row}"].getElementsByTagName("is") for row in range(first, last + 1)):
        raise ValueError("기록이 이미 입력된 파일에는 빈 원본 양식을 사용해야 합니다")
    replacements = {}
    if form == "corporate":
        plate = _text(header, "vehicle_plate")
        vehicle = _text(header, "vehicle_name")
        if not plate or not vehicle:
            raise ValueError("법인 차량번호와 차명이 필요합니다")
        _set_cell(sheet, cells["A1"], f"업무용 차량 운행기록부 ({plate} / {vehicle})")
        styles = minidom.parseString(archive.read(STYLES))
        _date_time_styles(styles, cells, first + len(trips) - 1)
        replacements[STYLES] = styles.toxml(encoding="UTF-8")
    else:
        for address, key in (("A4", "department"), ("B4", "driver_name")):
            if value := _text(header, key):
                _set_cell(sheet, cells[address], value)
        rate = header.get("fuel_rate_krw_per_km")
        if rate is not None:
            rate = _decimal(rate, "fuel_rate_krw_per_km")
            _set_cell(sheet, cells["R6"], rate)
        else:
            rate = _decimal(_tag(cells["R6"], "v").firstChild.data, "R6")
        totals = {column: Decimal(0) for column in "IJKLMNOP"}

    for row, trip in enumerate(trips, first):
        start = _local_datetime(trip["actual_start_at"])
        end = _local_datetime(trip["actual_end_at"])
        if end <= start:
            raise ValueError(f"{row}행의 도착 시각은 출발 시각보다 늦어야 합니다")
        distance = calculate_odometer_delta_km(
            _decimal(trip["odometer_start"], "odometer_start"),
            _decimal(trip["odometer_end"], "odometer_end"),
            trip["odometer_unit"],
        )
        if form == "corporate":
            values = _corporate_values(trip, start, end, distance)
        else:
            values = {"A": _serial(start.date()), "I": distance}
            values.update({column: _text(trip, key) for column, key in PERSONAL_TEXT.items()})
            for column, key in PERSONAL_COSTS.items():
                if trip.get(key) is not None:
                    values[column] = _decimal(trip[key], key)
            cached = {"B": ("월", "화", "수", "목", "금", "토", "일")[start.weekday()] + "요일"}
            cached["J"] = distance * rate
            cached["P"] = cached["J"] + sum(values.get(column, 0) for column in PERSONAL_COSTS)
            for column, value in cached.items():
                _set_cell(sheet, cells[f"{column}{row}"], value, cached=True)
            for column in totals:
                totals[column] += values.get(column, cached.get(column, 0))
        for column, value in values.items():
            if value != "":
                _set_cell(sheet, cells[f"{column}{row}"], value)

    if form == "personal":
        for column, value in totals.items():
            _set_cell(sheet, cells[f"{column}7"], value, cached=True)
    replacements[SHEET] = sheet.toxml(encoding="UTF-8")
    return replacements


def write_workbook(template: Path, output: Path, form: str, header: dict, trips: list[dict]) -> None:
    """Write a fresh copy while preserving the source's workbook features."""
    if template.resolve() == output.resolve():
        raise ValueError("양식 원본과 결과 파일은 다른 경로를 사용해야 합니다")
    with ZipFile(template) as archive:
        replacements = _fill_workbook(archive, form, header, trips)
        with NamedTemporaryFile(dir=output.parent, suffix=".xlsx", delete=False) as temporary:
            temporary_path = Path(temporary.name)
        try:
            with ZipFile(temporary_path, "w") as result:
                for item in archive.infolist():
                    contents = replacements.get(item.filename)
                    result.writestr(item, archive.read(item) if contents is None else contents)
            temporary_path.replace(output)
        finally:
            temporary_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("form", choices=ROW_LIMITS)
    parser.add_argument("template", type=Path)
    parser.add_argument("records", type=Path, help='JSON object with "header" and "trips"')
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    records = json.loads(args.records.read_text(encoding="utf-8"))
    write_workbook(args.template, args.output, args.form, records["header"], records["trips"])


if __name__ == "__main__":
    main()
