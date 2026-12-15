<<<<<<< HEAD
# HR Report Checker — first build stage

This local prototype compares the provided EK HR and Saviour report layouts. It accepts Excel `.xls`, Excel `.xlsx`, and `.csv` files. It loads division choices from the uploaded EK HR file, including an **All divisions** option. For the selected division, it matches EK HR rows by employee ID and work date, checks normalized employee names, compares In/Out times with configured tolerances, and exports flagged records.

## Run it

1. Install Python 3.10 or newer.
2. Install the legacy Excel reader with `python -m pip install -r requirements.txt`.
3. Open a terminal in this folder.
4. Run `python server.py`.
5. Open `http://127.0.0.1:8765` in a browser.

The prototype uses Python's standard library plus `xlrd` and binds to the local computer. Uploaded files are held in memory while comparing; successful comparisons are then saved to local history.

Each successful comparison is also saved with both original reports and its result. The latest five comparison runs are retained in `data/history.sqlite3`; older runs are deleted after a new run is saved. This SQLite file is not encrypted by the application. Keep its folder access-restricted and do not expose this prototype to other networks until authentication and appropriate storage protection are added.

## User accounts

The app requires an individual account to use comparisons and history. Passwords are stored as salted scrypt hashes; sessions use random tokens stored as hashes and expire after 12 hours. The first account must be created from a terminal on the app computer:

```powershell
python manage_users.py add-user admin --role admin
```

Create additional HR accounts with `python manage_users.py add-user <username> --role hr`. Password entry is hidden and passwords must be at least 12 characters. Other account commands:

- `python manage_users.py list-users`
- `python manage_users.py reset-password <username>`
- `python manage_users.py disable <username>`
- `python manage_users.py enable <username>`

All signed-in users currently share access to the same reports and five-run history; the roles are recorded but division-level permissions are not yet applied. The app still runs on local HTTP and has no TLS or encrypted database. Keep it restricted to the app computer until hosting security is added. When served behind HTTPS, set `HR_COOKIE_SECURE=1` so browsers only send session cookies over HTTPS.

## Current inputs

- EK HR daily rows with `EmployeeCode`, `EmployeeName`, `DIVISION`, `AttDate`, `TimeIn`, and `OutTime`
- Saviour weekly matrix with the report period in the title, `Pay Code` / `Employee Name`, day columns, and paired `IN` / `OUT` rows
- Maximum combined request size: 20 MB

The `.xls` reader uses `xlrd` (declared in `requirements.txt`). For Saviour, empty daily cells are skipped. The comparison reports employee/date entries present in only one file, and displays employee IDs that appear in only one report so the report scope can be checked.

## Comparison rules

- Match by normalized employee ID, then work date.
- Filter EK HR records by the selected `DIVISION` value, or use **All divisions** to include all divisions. Since this Saviour report layout has no division column, restrict Saviour records to employee IDs present in the selected EK HR division(s).
- Remove surrounding whitespace and a leading Excel text apostrophe from IDs; ignore ID capitalization.
- Normalize names for capitalization and repeated whitespace. If names differ, flag the row and do not compare times.
- In time differences of 15 minutes or less pass; larger differences are flagged.
- Out time differences of 30 minutes or less pass; larger differences are flagged.
- Duplicate employee/date entries are sent for review.
- This version does not calculate OT; it compares only In and Out times.

This is an early working foundation. The actual sample exports should be used to confirm whether the header row, worksheets, date formats, and required fields match these assumptions.
=======
# hr-report-checker
>>>>>>> 09d20e58ef7a1f8476aa70d1986ac07ffb5453ec
