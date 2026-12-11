"""Store Stockbit credentials in the OS keyring (gnome-keyring, encrypted, unlocked with your desktop login).
Nothing is written to disk files or env vars. Run by hand so the password never passes through chat:
    .venv/bin/python stockbit_creds.py set
    .venv/bin/python stockbit_creds.py delete
"""
import getpass, sys, keyring
SERVICE = "stockbit-agent"

def get():
    user = keyring.get_password(SERVICE, "username")
    pw = keyring.get_password(SERVICE, "password")
    return (user, pw) if user and pw else None

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "set":
        keyring.set_password(SERVICE, "username", input("Stockbit username/email: ").strip())
        keyring.set_password(SERVICE, "password", getpass.getpass("Stockbit password (hidden): "))
        print("Saved to OS keyring.")
    elif cmd == "delete":
        for k in ("username", "password"):
            try: keyring.delete_password(SERVICE, k)
            except keyring.errors.PasswordDeleteError: pass
        print("Deleted.")
    else:
        print("usage: stockbit_creds.py set|delete"); sys.exit(2)
