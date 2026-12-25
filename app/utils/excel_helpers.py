"""
utils/excel_helpers.py — Read participant data from .xlsx or .csv
==================================================================
`read_table` returns (headers, rows) with every cell converted to a
display string.  Reading stops after max_rows data rows; `truncated`
tells the caller there were more.
"""

import csv
import io
import datetime as dt
from dataclasses import dataclass

import openpyxl  # uses defusedxml automatically when installed


@dataclass
class Table:
    headers: list[str]
    rows: list[list[str]]
    truncated: bool


def _to_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, dt.datetime):
        if value.time() == dt.time(0, 0):
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d")
    return str(value).strip()


def _normalise_headers(raw: list, max_columns: int) -> list[str]:
    headers = []
    for i, cell in enumerate(raw[:max_columns]):
        text = _to_text(cell)[:100]
        headers.append(text or f"Column {i + 1}")
    # Drop trailing auto-named empty columns.
    while headers and headers[-1] == f"Column {len(headers)}" and not _to_text(raw[len(headers) - 1]):
        headers.pop()
    return headers


def _read_xlsx(path: str, max_rows: int, max_columns: int) -> Table:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        iterator = ws.iter_rows(values_only=True)
        first = next(iterator, None)
        if first is None:
            return Table([], [], False)
        headers = _normalise_headers(list(first), max_columns)
        rows, truncated = [], False
        for row in iterator:
            values = [_to_text(v) for v in row[: len(headers)]]
            if not any(values):
                continue
            if len(rows) >= max_rows:
                truncated = True
                break
            rows.append(values)
        return Table(headers, rows, truncated)
    finally:
        wb.close()


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _read_csv(path: str, max_rows: int, max_columns: int) -> Table:
    with open(path, "rb") as fh:
        text = _decode(fh.read())
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    first = next(reader, None)
    if first is None:
        return Table([], [], False)
    headers = _normalise_headers(first, max_columns)
    rows, truncated = [], False
    for row in reader:
        values = [_to_text(v) for v in row[: len(headers)]]
        if not any(values):
            continue
        if len(rows) >= max_rows:
            truncated = True
            break
        rows.append(values)
    return Table(headers, rows, truncated)


def read_table(path: str, max_rows: int, max_columns: int = 50) -> Table:
    if path.lower().endswith(".csv"):
        return _read_csv(path, max_rows, max_columns)
    return _read_xlsx(path, max_rows, max_columns)
