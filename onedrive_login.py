"""One-time Microsoft sign-in. Prints a code; enter it at microsoft.com/devicelogin on your phone."""
from reimburse import config, storage

if __name__ == "__main__":
    config.require("MS_CLIENT_ID")
    storage.interactive_login()
    data, _ = storage.download()
    print(f"✓ Found {config.ONEDRIVE_PATH} ({len(data):,} bytes). You're set.")
