"""Attendance comparison for the EK HR row report and Saviour weekly matrix."""

from __future__ import annotations

from collections import Counter, defaultdict
import csv
from datetime import date, datetime, time, timedelta
import io
import posixpath
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET

import xlrd


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _canonical_header(value) -> str:
    return re.sub(r"[^a-z0-9]", "", _text(value).casefold())


def _normal_id(value) -> str:
    result = unicodedata.normalize("NFKC", _text(value)).strip().strip("'").strip().casefold()
    result = re.sub(r"\s+", "", result)
    if result.endswith(".0") and result[:-2].isdigit():
        result = result[:-2]
    return result


def _normal_name(value) -> str:
    result = unicodedata.normalize("NFKC", _text(value)).casefold()
    return " ".join(result.split())


def _parse_date(value) -> date | None:
    if isinstance(value, (int, float)) and 20000 <= float(value) <= 80000:
        return (datetime(1899, 12, 30) + timedelta(days=float(value))).date()
    raw = _text(value)
    if not raw:
        return None
    try:
        serial = float(raw)
        if 20000 <= serial <= 80000:
            return (datetime(1899, 12, 30) + timedelta(days=serial)).date()
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(raw).date()
    except ValueError:
        pass
    for fmt in ("%d-%m-%y", "%d-%m-%Y", "%d/%m/%y", "%d/%m/%Y", "%d.%m.%y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _parse_time(value) -> time | None:
    raw = _text(value)
    if not raw:
        return None
    try:
        fraction = float(value)
        if 0 <= fraction < 1:
            minutes = round(fraction * 24 * 60) % (24 * 60)
            return time(minutes // 60, minutes % 60)
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(raw).time()
    except ValueError:
        pass
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M:%S %p"):
        try:
            return datetime.strptime(raw, fmt).time()
        except ValueError:
            continue
    return None


def _minute_of_day(value: time) -> int:
    return value.hour * 60 + value.minute


def _sheet_rows(sheet, datemode):
    rows = []
    for row_index in range(sheet.nrows):
        values = []
        for cell in sheet.row(row_index):
            if cell.ctype == xlrd.XL_CELL_DATE:
                value = xlrd.xldate_as_datetime(cell.value, datemode)
                values.append(value.isoformat(sep=" "))
            else:
                values.append(cell.value)
        rows.append(values)
    return rows


def _column_number(cell_ref: str) -> int:
    letters = re.match(r"[A-Z]+", cell_ref.upper())
    if not letters:
        return 0
    value = 0
    for char in letters.group(0):
        value = value * 26 + ord(char) - ord("A") + 1
    return value - 1


def _xlsx_rows(data: bytes):
    ns = {
        "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "pkg": "http://schemas.openxmlformats.org/package/2006/relationships",
    }
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        shared_strings = []
        if "xl/sharedStrings.xml" in book.namelist():
            root = ET.fromstring(book.read("xl/sharedStrings.xml"))
            shared_strings = ["".join(node.text or "" for node in item.findall(".//main:t", ns)) for item in root.findall("main:si", ns)]
        workbook = ET.fromstring(book.read("xl/workbook.xml"))
        first_sheet = workbook.find("main:sheets/main:sheet", ns)
        if first_sheet is None:
            raise ValueError("The workbook does not contain a worksheet.")
        relationship_id = first_sheet.attrib.get(f"{{{ns['rel']}}}id")
        relationships = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        target = next((item.attrib["Target"] for item in relationships.findall("pkg:Relationship", ns) if item.attrib.get("Id") == relationship_id), None)
        if not target:
            raise ValueError("Could not locate the first worksheet in this workbook.")
        sheet_path = target.lstrip("/") if target.startswith("/") else posixpath.join("xl", target)
        sheet_path = posixpath.normpath(sheet_path)
        sheet_root = ET.fromstring(book.read(sheet_path))
        rows = []
        for row_node in sheet_root.findall(".//main:sheetData/main:row", ns):
            cells = {}
            for cell in row_node.findall("main:c", ns):
                index = _column_number(cell.attrib.get("r", ""))
                value_node = cell.find("main:v", ns)
                value = value_node.text if value_node is not None and value_node.text else ""
                if cell.attrib.get("t") == "s" and value:
                    value = shared_strings[int(value)]
                elif cell.attrib.get("t") == "inlineStr":
                    value = "".join(node.text or "" for node in cell.findall(".//main:t", ns))
                cells[index] = value
            if cells:
                rows.append([cells.get(index, "") for index in range(max(cells) + 1)])
            else:
                rows.append([])
        return rows


def _csv_rows(data: bytes):
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = data.decode("cp1252")
    try:
        dialect = csv.Sniffer().sniff(content[:8192], delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    return [list(row) for row in csv.reader(io.StringIO(content), dialect)]


def _read_rows(filename: str, data: bytes):
    suffix = filename.casefold().rsplit(".", 1)[-1] if "." in filename else ""
    if suffix == "xls":
        try:
            workbook = xlrd.open_workbook(file_contents=data, on_demand=True)
            return _sheet_rows(workbook.sheet_by_index(0), workbook.datemode)
        except (xlrd.XLRDError, IndexError) as error:
            raise ValueError(f"Could not read {filename}: {error}") from error
    if suffix == "xlsx":
        try:
            return _xlsx_rows(data)
        except (zipfile.BadZipFile, KeyError, ET.ParseError) as error:
            raise ValueError(f"Could not read {filename}: {error}") from error
    if suffix == "csv":
        return _csv_rows(data)
    raise ValueError("Use an Excel .xls, Excel .xlsx, or .csv report file.")


def _find_ek(records_rows):
    header_index = None
    columns = {}
    aliases = {
        "employee_id": {"employeecode", "employeecodeno", "empcode"},
        "employee_name": {"employeename", "empname"},
        "work_date": {"attdate", "attendancedate", "date"},
        "in_time": {"timein", "in"},
        "out_time": {"outtime", "out"},
        "division": {"division"},
    }
    for row_index, row in enumerate(records_rows[:30]):
        found = {}
        for column_index, value in enumerate(row):
            key = _canonical_header(value)
            for field, options in aliases.items():
                if key in options:
                    found[field] = column_index
        if all(field in found for field in aliases):
            header_index, columns = row_index, found
            break
    if header_index is None:
        raise ValueError("EK HR report: could not find EmployeeCode, EmployeeName, AttDate, TimeIn, and OutTime columns.")

    records = []
    for row_index, row in enumerate(records_rows[header_index + 1:], start=header_index + 2):
        def cell(field):
            idx = columns[field]
            return row[idx] if idx < len(row) else ""
        employee_id = _normal_id(cell("employee_id"))
        work_date = _parse_date(cell("work_date"))
        if not employee_id and not work_date:
            continue
        if not employee_id or not work_date:
            continue
        in_value = _text(cell("in_time"))
        out_value = _text(cell("out_time"))
        if not in_value and not out_value:
            continue
        records.append({
            "employee_id": employee_id,
            "employee_id_display": _text(cell("employee_id")),
            "name": _text(cell("employee_name")),
            "division": _text(cell("division")),
            "date": work_date,
            "in": in_value,
            "out": out_value,
            "source_row": row_index,
        })
    return records


def _period_from_rows(rows) -> tuple[date, date] | None:
    for row in rows[:15]:
        line = " ".join(_text(value) for value in row if _text(value))
        match = re.search(r"from\s+(\d{1,2}/\d{1,2}/\d{4})\s+to\s+(\d{1,2}/\d{1,2}/\d{4})", line, re.I)
        if match:
            return datetime.strptime(match.group(1), "%d/%m/%Y").date(), datetime.strptime(match.group(2), "%d/%m/%Y").date()
    return None


def _find_saviour(rows):
    header_index = None
    header = []
    for row_index, row in enumerate(rows[:30]):
        values = {_canonical_header(value) for value in row}
        if "paycode" in values and "employeename" in values:
            header_index, header = row_index, row
            break
    if header_index is None:
        raise ValueError("Saviour report: could not find the Pay Code and Employee Name header row.")

    columns = {}
    day_columns = {}
    for column_index, value in enumerate(header):
        canonical = _canonical_header(value)
        if canonical == "paycode":
            columns["employee_id"] = column_index
        elif canonical == "employeename":
            columns["employee_name"] = column_index
        elif re.fullmatch(r"0?[1-9]|[12]\d|3[01]", _text(value)):
            day_columns[column_index] = int(_text(value))

    period = _period_from_rows(rows)
    if period is None:
        raise ValueError("Saviour report: could not read the reporting period from its title row.")
    start_date, end_date = period
    dates_by_day = {}
    cursor = start_date
    while cursor <= end_date:
        dates_by_day[cursor.day] = cursor
        cursor += timedelta(days=1)

    in_rows = []
    for row_index in range(header_index + 1, len(rows)):
        row = rows[row_index]
        label = next((_text(value).casefold() for value in row if _text(value).casefold() in {"in", "out"}), "")
        if label == "in":
            in_rows.append(row_index)

    records = []
    for row_index in in_rows:
        in_row = rows[row_index]
        out_index = None
        for candidate in range(row_index + 1, min(row_index + 4, len(rows))):
            if any(_text(value).casefold() == "out" for value in rows[candidate]):
                out_index = candidate
                break
            if any(_text(value) for value in rows[candidate]):
                break
        out_row = rows[out_index] if out_index is not None else []
        employee_id_raw = in_row[columns["employee_id"]] if columns["employee_id"] < len(in_row) else ""
        name_raw = in_row[columns["employee_name"]] if columns["employee_name"] < len(in_row) else ""
        employee_id = _normal_id(employee_id_raw)
        if not employee_id:
            continue
        for column_index, day in day_columns.items():
            work_date = dates_by_day.get(day)
            if work_date is None:
                continue
            in_value = _text(in_row[column_index]) if column_index < len(in_row) else ""
            out_value = _text(out_row[column_index]) if column_index < len(out_row) else ""
            if not in_value and not out_value:
                continue
            records.append({
                "employee_id": employee_id,
                "employee_id_display": _text(employee_id_raw).strip("'"),
                "name": _text(name_raw),
                "date": work_date,
                "in": in_value,
                "out": out_value,
                "source_row": row_index + 1,
            })
    return records


def parse_attendance_file(filename: str, data: bytes, source: str):
    rows = _read_rows(filename, data)
    if source == "ek_hr":
        return _find_ek(rows)
    if source == "saviour":
        return _find_saviour(rows)
    raise ValueError("Unknown report source.")


def extract_ek_divisions(filename: str, data: bytes) -> list[str]:
    rows = _read_rows(filename, data)
    header_index = None
    division_column = None
    for row_index, row in enumerate(rows[:30]):
        for column_index, value in enumerate(row):
            if _canonical_header(value) == "division":
                header_index, division_column = row_index, column_index
                break
        if header_index is not None:
            break
    if header_index is None:
        raise ValueError("EK HR report: could not find a DIVISION column.")
    divisions = {
        _text(row[division_column])
        for row in rows[header_index + 1:]
        if division_column < len(row) and _text(row[division_column])
    }
    return sorted(divisions, key=str.casefold)


def compare_attendance(ek_records, saviour_records, division_scoped=False):
    def grouped(records):
        result = defaultdict(list)
        for record in records:
            result[(record["employee_id"], record["date"])].append(record)
        return result

    ek = grouped(ek_records)
    sav = grouped(saviour_records)
    ek_ids = {record["employee_id"] for record in ek_records}
    sav_ids = {record["employee_id"] for record in saviour_records}
    shared_ids = ek_ids & sav_ids
    all_keys = sorted((set(ek) | set(sav)), key=lambda item: (item[1], item[0]))
    results = []
    totals = Counter()

    # Keep out-of-scope employee IDs visible without producing one false-looking
    # missing-time result for every day in the broader report.
    for employee_id in sorted(ek_ids - sav_ids):
        record = next(item for item in ek_records if item["employee_id"] == employee_id)
        status = "Missing from Saviour" if division_scoped else "Scope mismatch"
        results.append({
            "employeeId": record["employee_id_display"], "date": "",
            "ekName": record["name"], "saviourName": "", "ekIn": "", "saviourIn": "",
            "ekOut": "", "saviourOut": "", "inDifference": None, "outDifference": None,
            "status": status,
            "details": "Employee belongs to the selected EK HR division but has no Saviour records." if division_scoped else "Employee ID appears only in EK HR; no daily time comparison was made.",
        })
        totals[status] += 1
    for employee_id in sorted(sav_ids - ek_ids):
        record = next(item for item in saviour_records if item["employee_id"] == employee_id)
        results.append({
            "employeeId": record["employee_id_display"], "date": "",
            "ekName": "", "saviourName": record["name"], "ekIn": "", "saviourIn": "",
            "ekOut": "", "saviourOut": "", "inDifference": None, "outDifference": None,
            "status": "Scope mismatch", "details": "Employee ID appears only in Saviour; no daily time comparison was made.",
        })
        totals["Scope mismatch"] += 1

    for employee_id, work_date in all_keys:
        if employee_id not in shared_ids:
            continue
        ek_rows = ek.get((employee_id, work_date), [])
        sav_rows = sav.get((employee_id, work_date), [])
        base = {
            "employeeId": (ek_rows or sav_rows)[0]["employee_id_display"],
            "date": work_date.isoformat(),
            "ekName": ek_rows[0]["name"] if ek_rows else "",
            "saviourName": sav_rows[0]["name"] if sav_rows else "",
            "ekIn": ek_rows[0]["in"] if ek_rows else "",
            "saviourIn": sav_rows[0]["in"] if sav_rows else "",
            "ekOut": ek_rows[0]["out"] if ek_rows else "",
            "saviourOut": sav_rows[0]["out"] if sav_rows else "",
            "inDifference": None,
            "outDifference": None,
        }
        if len(ek_rows) > 1 or len(sav_rows) > 1:
            base.update(status="Review required", details="Duplicate employee/date entry in a report.")
        elif not ek_rows:
            base.update(status="Missing from EK HR", details="Employee/date entry appears in Saviour only.")
        elif not sav_rows:
            base.update(status="Missing from Saviour", details="Employee/date entry appears in EK HR only.")
        elif not _normal_name(ek_rows[0]["name"]) or not _normal_name(sav_rows[0]["name"]):
            base.update(status="Review required", details="Employee name is blank in one report.")
        elif _normal_name(ek_rows[0]["name"]) != _normal_name(sav_rows[0]["name"]):
            base.update(status="Name mismatch", details="Employee IDs match, but normalized names differ; times were not compared.")
        else:
            discrepancy_details = []
            review_details = []
            for key, title, limit in (("in", "In time", 15), ("out", "Out time", 30)):
                ek_time = _parse_time(ek_rows[0][key])
                sav_time = _parse_time(sav_rows[0][key])
                diff_key = "inDifference" if key == "in" else "outDifference"
                if ek_time is None and sav_time is None:
                    review_details.append(f"{title} is missing or unreadable in both reports")
                    continue
                if ek_time is None or sav_time is None:
                    review_details.append(f"{title} is missing or unreadable in one report")
                    continue
                difference = abs(_minute_of_day(ek_time) - _minute_of_day(sav_time))
                base[diff_key] = difference
                if difference > limit:
                    discrepancy_details.append(f"{title} differs by {difference} min (limit {limit} min)")
            if discrepancy_details:
                base.update(status="Discrepancy", details="; ".join(discrepancy_details + review_details))
            elif review_details:
                base.update(status="Review required", details="; ".join(review_details))
            else:
                base.update(status="Match", details="Names and available In/Out times are within tolerance.")

        totals[base["status"]] += 1
        results.append(base)

    return {
        "summary": {
            "ekRecords": len(ek_records),
            "saviourRecords": len(saviour_records),
            "employeeIdsInBoth": len(ek_ids & sav_ids),
            "employeeIdsOnlyInEk": len(ek_ids - sav_ids),
            "employeeIdsOnlyInSaviour": len(sav_ids - ek_ids),
            "checkedEmployeeDates": sum(1 for key in set(ek) | set(sav) if key[0] in shared_ids),
            "flaggedRecords": sum(count for status, count in totals.items() if status != "Match"),
            "statuses": dict(totals),
        },
        "results": results,
    }


def compare_division(ek_records, saviour_records, selected_division):
    all_divisions = selected_division == "__ALL__"
    normalized_division = _normal_name(selected_division)
    selected_ek = list(ek_records) if all_divisions else [record for record in ek_records if _normal_name(record.get("division", "")) == normalized_division]
    selected_ids = {record["employee_id"] for record in selected_ek}
    selected_saviour = [record for record in saviour_records if record["employee_id"] in selected_ids]
    result = compare_attendance(selected_ek, selected_saviour, division_scoped=True)
    result["summary"].update({
        "division": "All divisions" if all_divisions else selected_division,
        "ekEmployeesInDivision": len(selected_ids),
        "saviourEmployeesCompared": len({record["employee_id"] for record in selected_saviour}),
        "saviourEmployeesOutsideDivision": len({record["employee_id"] for record in saviour_records} - selected_ids),
    })
    return result
