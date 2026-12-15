from __future__ import annotations

import csv
import io
import json
import mimetypes
import os
import re
import zipfile
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlparse
import xml.etree.ElementTree as ET
from reconciliation import compare_division, extract_ek_divisions, parse_attendance_file
from history import get_comparison, get_report, initialize_history, list_comparisons, save_comparison
from auth import authenticate, create_session, delete_session, get_session_user, initialize_auth, session_token_from_header, user_count

try:
    import xlrd
except ImportError:
    xlrd = None


ROOT = Path(__file__).parent
STATIC = ROOT / "static"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
PORT = 8765
COOKIE_SECURE = os.environ.get("HR_COOKIE_SECURE", "0") == "1"


def _column_number(cell_ref: str) -> int:
    letters = re.match(r"[A-Z]+", cell_ref.upper())
    if not letters:
        return 0
    value = 0
    for char in letters.group(0):
        value = value * 26 + ord(char) - ord("A") + 1
    return value - 1


def _read_xlsx(data: bytes) -> tuple[list[str], list[list[str]]]:
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        ns = {
            "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
            "rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
            "pkg": "http://schemas.openxmlformats.org/package/2006/relationships",
        }
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in book.namelist():
            strings_root = ET.fromstring(book.read("xl/sharedStrings.xml"))
            for item in strings_root.findall("main:si", ns):
                shared_strings.append("".join(node.text or "" for node in item.findall(".//main:t", ns)))

        workbook = ET.fromstring(book.read("xl/workbook.xml"))
        first_sheet = workbook.find("main:sheets/main:sheet", ns)
        if first_sheet is None:
            raise ValueError("The workbook does not contain a worksheet.")
        relationship_id = first_sheet.attrib.get(f"{{{ns['rel']}}}id")
        relationships = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        target = next(
            (item.attrib["Target"] for item in relationships.findall("pkg:Relationship", ns)
             if item.attrib.get("Id") == relationship_id),
            None,
        )
        if not target:
            raise ValueError("Could not locate the first worksheet in this workbook.")
        sheet_path = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
        sheet_path = str(Path(sheet_path).as_posix())
        sheet_root = ET.fromstring(book.read(sheet_path))

        rows: list[list[str]] = []
        for row_node in sheet_root.findall(".//main:sheetData/main:row", ns):
            cells: dict[int, str] = {}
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
                row = [cells.get(index, "") for index in range(max(cells) + 1)]
                rows.append(row)

    if not rows:
        raise ValueError("The first worksheet is empty.")
    return rows[0], rows[1:]


def _read_csv(data: bytes) -> tuple[list[str], list[list[str]]]:
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = data.decode("cp1252")
    sample = content[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(content), dialect))
    if not rows:
        raise ValueError("The CSV file is empty.")
    return rows[0], rows[1:]


def _read_xls(data: bytes) -> tuple[list[str], list[list[str]]]:
    if xlrd is None:
        raise ValueError("Reading .xls files requires xlrd. Install the project dependencies with: python -m pip install -r requirements.txt")
    try:
        workbook = xlrd.open_workbook(file_contents=data, on_demand=True)
        sheet = workbook.sheet_by_index(0)
    except (xlrd.XLRDError, IndexError) as error:
        raise ValueError(f"Could not read this .xls workbook: {error}") from error
    if sheet.nrows == 0:
        raise ValueError("The first worksheet is empty.")

    def display(cell):
        if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
            return ""
        if cell.ctype == xlrd.XL_CELL_DATE:
            value = xlrd.xldate_as_datetime(cell.value, workbook.datemode)
            return value.isoformat(sep=" ")
        if cell.ctype == xlrd.XL_CELL_NUMBER and float(cell.value).is_integer():
            return str(int(cell.value))
        return str(cell.value)

    headers = [display(cell) for cell in sheet.row(0)]
    rows = [[display(cell) for cell in sheet.row(row_index)] for row_index in range(1, sheet.nrows)]
    workbook.release_resources()
    return headers, rows


def inspect_report(filename: str, data: bytes) -> dict:
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        headers, rows = _read_csv(data)
    elif suffix == ".xlsx":
        headers, rows = _read_xlsx(data)
    elif suffix == ".xls":
        headers, rows = _read_xls(data)
    else:
        raise ValueError("Use an .xls, .xlsx, or .csv report file.")

    normalized_headers = []
    seen: dict[str, int] = {}
    for index, header in enumerate(headers):
        label = str(header).strip() or f"Column {index + 1}"
        seen[label] = seen.get(label, 0) + 1
        if seen[label] > 1:
            label = f"{label} ({seen[label]})"
        normalized_headers.append(label)

    preview = []
    for row in rows[:5]:
        padded = list(row) + [""] * max(0, len(normalized_headers) - len(row))
        preview.append({normalized_headers[i]: str(padded[i]) for i in range(len(normalized_headers))})
    return {
        "filename": Path(filename).name,
        "headers": normalized_headers,
        "preview": preview,
        "rowCount": len(rows),
    }


class RequestHandler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _current_user(self):
        token = session_token_from_header(self.headers.get("Cookie"))
        return get_session_user(token)

    def _send_unauthorized(self, page: bool = False):
        if page:
            self._send(303, b"", "text/plain; charset=utf-8", {"Location": "/login"})
        else:
            self._send(401, b'{"error":"Please sign in again."}', "application/json; charset=utf-8")

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/login":
            if self._current_user():
                self._send(303, b"", "text/plain; charset=utf-8", {"Location": "/"})
            else:
                self._send(200, (STATIC / "login.html").read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/login.js":
            self._send(200, (STATIC / "login.js").read_bytes(), "text/javascript; charset=utf-8")
            return
        if path == "/login.css":
            self._send(200, (STATIC / "login.css").read_bytes(), "text/css; charset=utf-8")
            return
        if path == "/auth/status":
            result = json.dumps({"usersConfigured": user_count() > 0}).encode("utf-8")
            self._send(200, result, "application/json; charset=utf-8")
            return
        current_user = self._current_user()
        if path == "/auth/me":
            if not current_user:
                self._send_unauthorized()
            else:
                self._send(200, json.dumps({"username": current_user["username"], "role": current_user["role"]}).encode("utf-8"), "application/json; charset=utf-8")
            return
        if not current_user:
            self._send_unauthorized(page=(path == "/"))
            return
        if path == "/" or path == "/index.html":
            target = STATIC / "index.html"
            content_type = "text/html; charset=utf-8"
        elif path == "/app.js":
            target = STATIC / "app.js"
            content_type = "text/javascript; charset=utf-8"
        elif path == "/style.css":
            target = STATIC / "style.css"
            content_type = "text/css; charset=utf-8"
        elif path == "/history":
            result = json.dumps({"comparisons": list_comparisons()}).encode("utf-8")
            self._send(200, result, "application/json; charset=utf-8")
            return
        elif path.startswith("/history/"):
            parts = path.strip("/").split("/")
            try:
                run_id = int(parts[1])
            except (IndexError, ValueError):
                self._send(404, b"Not found", "text/plain; charset=utf-8")
                return
            if len(parts) == 2:
                saved = get_comparison(run_id)
                if saved is None:
                    self._send(404, b"Not found", "text/plain; charset=utf-8")
                    return
                comparison = saved.pop("comparison")
                comparison["historyId"] = saved["id"]
                comparison["savedAt"] = saved["savedAt"]
                comparison["reports"] = {"ekHr": saved["ekName"], "saviour": saved["saviourName"]}
                self._send(200, json.dumps(comparison).encode("utf-8"), "application/json; charset=utf-8")
                return
            if len(parts) == 4 and parts[2] == "report":
                report = get_report(run_id, parts[3])
                if report is None:
                    self._send(404, b"Not found", "text/plain; charset=utf-8")
                    return
                filename, data = report
                safe_filename = quote(Path(filename).name, safe="")
                content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
                self._send(200, data, content_type, {"Content-Disposition": f"attachment; filename*=UTF-8''{safe_filename}"})
                return
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        else:
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        self._send(200, target.read_bytes(), content_type)

    def do_POST(self) -> None:
        route = urlparse(self.path).path
        if route == "/login":
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 16_384:
                self._send(400, b'{"error":"Invalid sign-in request."}', "application/json; charset=utf-8")
                return
            try:
                credentials = json.loads(self.rfile.read(length).decode("utf-8"))
                username = str(credentials.get("username", ""))
                password = str(credentials.get("password", ""))
            except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                self._send(400, b'{"error":"Invalid sign-in request."}', "application/json; charset=utf-8")
                return
            if user_count() == 0:
                self._send(403, b'{"error":"No accounts are configured. Ask the app administrator to create the first admin account."}', "application/json; charset=utf-8")
                return
            user = authenticate(username, password)
            if not user:
                self._send(401, b'{"error":"Incorrect username or password."}', "application/json; charset=utf-8")
                return
            token = create_session(user["id"])
            cookie = f"hr_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={12 * 60 * 60}"
            if COOKIE_SECURE:
                cookie += "; Secure"
            self._send(200, json.dumps({"ok": True}).encode("utf-8"), "application/json; charset=utf-8", {"Set-Cookie": cookie})
            return
        if route == "/logout":
            token = session_token_from_header(self.headers.get("Cookie"))
            delete_session(token)
            cookie = "hr_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"
            if COOKIE_SECURE:
                cookie += "; Secure"
            self._send(200, b'{"ok":true}', "application/json; charset=utf-8", {"Set-Cookie": cookie})
            return
        if route not in {"/inspect", "/compare", "/divisions"}:
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        current_user = self._current_user()
        if not current_user:
            self._send_unauthorized()
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_UPLOAD_BYTES:
            self._send(413, b'{"error":"Upload must be under 20 MB."}', "application/json")
            return
        raw_body = self.rfile.read(length)
        content_type = self.headers.get("Content-Type", "")
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode() + raw_body
        )
        files: dict[str, tuple[str, bytes]] = {}
        fields: dict[str, str] = {}
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            filename = part.get_filename()
            if name and filename:
                files[name] = (filename, part.get_payload(decode=True) or b"")
            elif name:
                fields[name] = part.get_content()
        try:
            if route == "/divisions":
                if "report_a" not in files:
                    raise ValueError("Upload the EK HR report to load its divisions.")
                filename, data = files["report_a"]
                divisions = extract_ek_divisions(filename, data)
                self._send(200, json.dumps({"divisions": divisions}).encode("utf-8"), "application/json; charset=utf-8")
                return
            if route == "/compare":
                if "report_a" not in files or "report_b" not in files:
                    raise ValueError("Upload both reports before comparing.")
                selected_division = fields.get("division", "").strip()
                if not selected_division:
                    raise ValueError("Select a division before comparing.")
                ek_name, ek_data = files["report_a"]
                saviour_name, saviour_data = files["report_b"]
                ek_records = parse_attendance_file(ek_name, ek_data, "ek_hr")
                saviour_records = parse_attendance_file(saviour_name, saviour_data, "saviour")
                result = compare_division(ek_records, saviour_records, selected_division)
                result["reports"] = {"ekHr": ek_name, "saviour": saviour_name}
                history_id, saved_at = save_comparison(selected_division, ek_name, ek_data, saviour_name, saviour_data, result, current_user["username"])
                result["historyId"] = history_id
                result["savedAt"] = saved_at
                self._send(200, json.dumps(result).encode("utf-8"), "application/json; charset=utf-8")
                return
            reports = {}
            for key in ("report_a", "report_b"):
                if key not in files:
                    raise ValueError("Upload both reports before continuing.")
                filename, data = files[key]
                reports[key] = inspect_report(filename, data)
            result = json.dumps({"reports": reports}).encode("utf-8")
            self._send(200, result, "application/json; charset=utf-8")
        except (ValueError, zipfile.BadZipFile, KeyError, ET.ParseError) as error:
            result = json.dumps({"error": str(error)}).encode("utf-8")
            self._send(400, result, "application/json; charset=utf-8")

    def log_message(self, format: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {format % args}")


if __name__ == "__main__":
    initialize_history()
    initialize_auth()
    print(f"HR Report Checker running at http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), RequestHandler).serve_forever()
