"""
Credential Manager for Industrial Equipment Catalog.
Securely manages PostgreSQL passwords using Windows Credential Manager / OS secure vault via the keyring library.
Passwords are NOT stored in plain text in config.json.
"""
import os
import sys

SERVICE_NAME = "EquipmentCatalog_PostgreSQL"

# In-memory fallback dictionary for testing or environments where Windows Vault is unavailable
_memory_vault = {}
_vault_initialized = False
_vault_available = False


def _init_keyring():
    global _vault_initialized, _vault_available
    if _vault_initialized:
        return _vault_available

    try:
        import keyring
        # On Windows, explicitly prefer and verify WinVaultKeyring
        try:
            from keyring.backends.Windows import WinVaultKeyring
            keyring.set_keyring(WinVaultKeyring())
        except Exception:
            pass

        # Smoke-test backend capability
        test_key = "__catalog_smoketest__"
        keyring.set_password(SERVICE_NAME, test_key, "ok")
        val = keyring.get_password(SERVICE_NAME, test_key)
        try:
            keyring.delete_password(SERVICE_NAME, test_key)
        except Exception:
            pass

        if val == "ok":
            _vault_available = True
        else:
            _vault_available = False
    except Exception as e:
        _vault_available = False
        print(f"[CredentialManager] Native keyring unavailable ({e}), using secure in-memory fallback.")

    _vault_initialized = True
    return _vault_available


def is_vault_available() -> bool:
    """Returns True if Windows Credential Manager / native keyring is functional."""
    return _init_keyring()


def get_account_key(host: str = None, port: int = None, dbname: str = None, user: str = None) -> str:
    """
    Constructs a consistent account identifier for the Windows Credential Manager.
    e.g.: metz@localhost:5432/equipbase
    """
    u = (user or "postgres").strip()
    h = (host or "localhost").strip()
    p = port or 5432
    d = (dbname or "postgres").strip()
    return f"{u}@{h}:{p}/{d}"


def get_db_password(host: str = None, port: int = None, dbname: str = None, user: str = None, default: str = "") -> str:
    """
    Retrieves the PostgreSQL database password from Windows Credential Manager.
    Tries:
      1. Specific connection key: user@host:port/dbname
      2. Host key: user@host
      3. User key: user
      4. Default key: default_db_password
    """
    keys_to_try = [
        get_account_key(host, port, dbname, user),
        f"{(user or 'postgres').strip()}@{(host or 'localhost').strip()}",
        (user or 'postgres').strip(),
        "default_db_password"
    ]

    if is_vault_available():
        import keyring
        for k in keys_to_try:
            try:
                pwd = keyring.get_password(SERVICE_NAME, k)
                if pwd is not None:
                    return pwd
            except Exception:
                pass

    # Check memory fallback
    for k in keys_to_try:
        if k in _memory_vault:
            return _memory_vault[k]

    return default


def set_db_password(password: str, host: str = None, port: int = None, dbname: str = None, user: str = None) -> bool:
    """
    Saves the PostgreSQL database password in Windows Credential Manager.
    """
    key = get_account_key(host, port, dbname, user)
    pwd_to_save = password if password is not None else ""

    # Always update in-memory cache
    _memory_vault[key] = pwd_to_save
    _memory_vault["default_db_password"] = pwd_to_save

    if is_vault_available():
        import keyring
        try:
            keyring.set_password(SERVICE_NAME, key, pwd_to_save)
            keyring.set_password(SERVICE_NAME, "default_db_password", pwd_to_save)
            return True
        except Exception as e:
            print(f"[CredentialManager] Error saving password to keyring: {e}")
            return False

    return True


def delete_db_password(host: str = None, port: int = None, dbname: str = None, user: str = None) -> bool:
    """
    Removes the database password from Windows Credential Manager and cache.
    """
    key = get_account_key(host, port, dbname, user)
    _memory_vault.pop(key, None)
    _memory_vault.pop("default_db_password", None)

    if is_vault_available():
        import keyring
        success = True
        for k in [key, "default_db_password"]:
            try:
                keyring.delete_password(SERVICE_NAME, k)
            except Exception:
                pass
        return success

    return True

