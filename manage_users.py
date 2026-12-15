from __future__ import annotations

import argparse
from getpass import getpass

from auth import create_user, initialize_auth, list_users, reset_password, set_user_enabled


def read_new_password():
    first = getpass("New password (minimum 12 characters): ")
    second = getpass("Repeat password: ")
    if first != second:
        raise ValueError("The passwords did not match.")
    return first


def main():
    parser = argparse.ArgumentParser(description="Manage HR Report Checker user accounts.")
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add-user", help="Create an account")
    add.add_argument("username")
    add.add_argument("--role", choices=("admin", "hr"), default="hr")

    reset = commands.add_parser("reset-password", help="Set a new password and end existing sessions")
    reset.add_argument("username")

    disable = commands.add_parser("disable", help="Disable an account and end its sessions")
    disable.add_argument("username")

    enable = commands.add_parser("enable", help="Enable an account")
    enable.add_argument("username")

    commands.add_parser("list-users", help="List accounts and roles")
    args = parser.parse_args()
    initialize_auth()

    try:
        if args.command == "add-user":
            create_user(args.username, read_new_password(), args.role)
            print(f"Created {args.role} account: {args.username}")
        elif args.command == "reset-password":
            reset_password(args.username, read_new_password())
            print(f"Password reset for: {args.username}")
        elif args.command == "disable":
            set_user_enabled(args.username, False)
            print(f"Disabled: {args.username}")
        elif args.command == "enable":
            set_user_enabled(args.username, True)
            print(f"Enabled: {args.username}")
        elif args.command == "list-users":
            users = list_users()
            if not users:
                print("No accounts configured.")
            for user in users:
                status = "enabled" if user["enabled"] else "disabled"
                print(f"{user['username']}  |  {user['role']}  |  {status}")
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
