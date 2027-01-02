import argparse, getpass, os, sqlite3, sys
from pathlib import Path

# run from backend dir
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
config.load_env_file()
import auth_db
from security import hash_password, is_password_hash_supported

def main():
    p = argparse.ArgumentParser(description="InsightAI auth management (operator use only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("reset-password", help="Reset a user's password")
    rp.add_argument("--email", required=True)
    rp.add_argument("--password-env", default="NEW_PASSWORD", help="Env var containing new password")
    rp.add_argument("--confirm", action="store_true", required=True)
    aa = sub.add_parser("set-active", help="Activate/deactivate a user")
    aa.add_argument("--email", required=True)
    aa.add_argument("--active", choices=["true","false"], required=True)
    aa.add_argument("--confirm", action="store_true", required=True)
    sr = sub.add_parser("set-role", help="Set user role")
    sr.add_argument("--email", required=True)
    sr.add_argument("--role", choices=["admin","analyst","viewer"], required=True)
    sr.add_argument("--confirm", action="store_true", required=True)
    args = p.parse_args()

    email = args.email.strip().lower()
    user = auth_db.get_user_by_email(email)
    if not user:
        print(f"ERROR: no user found for {email}")
        sys.exit(2)

    if args.cmd == "reset-password":
        pw = os.environ.get(args.password_env, "")
        if not pw:
            pw = getpass.getpass("New password: ")
            pw2 = getpass.getpass("Confirm password: ")
            if pw != pw2:
                print("ERROR: passwords do not match")
                sys.exit(2)
        if len(pw) < 8:
            print("ERROR: password must be at least 8 characters")
            sys.exit(2)
        auth_db.update_user(user["id"], password=pw)
        updated = auth_db.get_user_by_id(user["id"])
        print(f"OK: password reset for {updated['email']} (id={updated['id']}). Sessions invalidated.")
    elif args.cmd == "set-active":
        active = args.active == "true"
        auth_db.set_active(user["id"], active)
        updated = auth_db.get_user_by_id(user["id"])
        print(f"OK: {updated['email']} active={updated['is_active']}")
    elif args.cmd == "set-role":
        if args.role != "admin" and user["role"] == "admin" and auth_db.count_active_admins() <= 1:
            print("ERROR: refusing to remove the last active admin")
            sys.exit(2)
        auth_db.set_role(user["id"], args.role)
        updated = auth_db.get_user_by_id(user["id"])
        print(f"OK: {updated['email']} role={updated['role']}")

if __name__ == "__main__":
    main()
