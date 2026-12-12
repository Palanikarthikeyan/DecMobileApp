"""Generate one credential stanza for .streamlit/secrets.toml."""
import json
from getpass import getpass
from security import make_password_hash

username = input("Username: ").strip().casefold()
role = input("Role (manager/employee): ").strip().casefold()
employee_id = input("Assigned employee ID (blank for manager): ").strip().upper()
password = getpass("Password (minimum 12 characters): ")
if not username or role not in {"manager", "employee"}:
    raise SystemExit("Provide a username and role manager or employee.")
if role == "employee" and not employee_id:
    raise SystemExit("Employee accounts need an assigned ID, such as E01.")
if len(password) < 12:
    raise SystemExit("Use a password of at least 12 characters.")
print("\nPaste this stanza into .streamlit/secrets.toml:\n")
print("[[users]]")
print(f"username = {json.dumps(username)}")
print(f"role = {json.dumps(role)}")
print(f"employee_id = {json.dumps(employee_id)}")
print(f"password_hash = {json.dumps(make_password_hash(password))}")
