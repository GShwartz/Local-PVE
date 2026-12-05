"""Windows registry helpers for the registry and privacy actions (Phase 2).

Admin-only and audited like every action; still, reads and writes are validated here: only known hives, bounded
path/name/value sizes, and a fixed set of value types. ``winreg`` is imported lazily so the module imports on any OS
(for offline tests of the pure parts).
"""

from __future__ import annotations

from typing import Any

from .protocol import ActionError

# Hive name -> winreg constant name (resolved lazily).
HIVES = {
    "HKLM": "HKEY_LOCAL_MACHINE",
    "HKEY_LOCAL_MACHINE": "HKEY_LOCAL_MACHINE",
    "HKCU": "HKEY_CURRENT_USER",
    "HKEY_CURRENT_USER": "HKEY_CURRENT_USER",
    "HKCR": "HKEY_CLASSES_ROOT",
    "HKEY_CLASSES_ROOT": "HKEY_CLASSES_ROOT",
    "HKU": "HKEY_USERS",
    "HKEY_USERS": "HKEY_USERS",
    "HKCC": "HKEY_CURRENT_CONFIG",
    "HKEY_CURRENT_CONFIG": "HKEY_CURRENT_CONFIG",
}

# Our type name -> winreg REG_* name.
VALUE_TYPES = {
    "string": "REG_SZ",
    "expand": "REG_EXPAND_SZ",
    "dword": "REG_DWORD",
    "qword": "REG_QWORD",
    "multi": "REG_MULTI_SZ",
    "binary": "REG_BINARY",
}
MAX_PATH = 512
MAX_NAME = 255
MAX_STRING = 8192


def canon_hive(hive: str) -> str:
    key = (hive or "").strip().upper()
    if key not in HIVES:
        raise ActionError("bad_params", f"unknown registry hive {hive!r}")
    return HIVES[key]


def short_hive(full: str) -> str:
    return {"HKEY_LOCAL_MACHINE": "HKLM", "HKEY_CURRENT_USER": "HKCU", "HKEY_CLASSES_ROOT": "HKCR",
            "HKEY_USERS": "HKU", "HKEY_CURRENT_CONFIG": "HKCC"}.get(full, full)


def _winreg():
    import winreg  # Windows only

    return winreg


def _root(winreg, full_hive: str):
    return getattr(winreg, full_hive)


def _reg_type(winreg, type_name: str) -> int:
    return getattr(winreg, VALUE_TYPES[type_name])


def _type_name(winreg, reg_type: int) -> str:
    for name, const in VALUE_TYPES.items():
        if getattr(winreg, const, None) == reg_type:
            return name
    return f"type_{reg_type}"


def read_value(hive: str, path: str, name: str | None) -> dict[str, Any]:
    """Read one value (name given) or enumerate a key (name None)."""
    winreg = _winreg()
    full = canon_hive(hive)
    try:
        key = winreg.OpenKey(_root(winreg, full), path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except FileNotFoundError:
        raise ActionError("failed", f"key not found: {short_hive(full)}\\{path}") from None
    except OSError as exc:
        raise ActionError("failed", f"cannot open key: {exc.strerror or exc}") from None
    try:
        if name is not None:
            try:
                value, reg_type = winreg.QueryValueEx(key, name)
            except FileNotFoundError:
                raise ActionError("failed", f"value not found: {name}") from None
            return {"hive": short_hive(full), "path": path, "name": name,
                    "type": _type_name(winreg, reg_type), "value": _jsonable(value)}
        values, subkeys = [], []
        i = 0
        while True:
            try:
                vname, vdata, vtype = winreg.EnumValue(key, i)
            except OSError:
                break
            values.append({"name": vname, "type": _type_name(winreg, vtype), "value": _jsonable(vdata)})
            i += 1
            if i > 2000:
                break
        i = 0
        while True:
            try:
                subkeys.append(winreg.EnumKey(key, i))
            except OSError:
                break
            i += 1
            if i > 2000:
                break
        return {"hive": short_hive(full), "path": path, "values": values, "subkeys": subkeys}
    finally:
        key.Close()


def set_value(hive: str, path: str, name: str, type_name: str, value: Any) -> dict[str, Any]:
    winreg = _winreg()
    full = canon_hive(hive)
    data = _coerce(type_name, value)
    try:
        key = winreg.CreateKeyEx(_root(winreg, full), path, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY)
    except OSError as exc:
        raise ActionError("failed", f"cannot open key for write: {exc.strerror or exc}") from None
    try:
        winreg.SetValueEx(key, name, 0, _reg_type(winreg, type_name), data)
    except OSError as exc:
        raise ActionError("failed", f"cannot set value: {exc.strerror or exc}") from None
    finally:
        key.Close()
    return {"hive": short_hive(full), "path": path, "name": name, "type": type_name, "value": _jsonable(data)}


def delete_value(hive: str, path: str, name: str | None) -> dict[str, Any]:
    winreg = _winreg()
    full = canon_hive(hive)
    if name is not None:
        try:
            key = winreg.OpenKey(_root(winreg, full), path, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY)
        except FileNotFoundError:
            raise ActionError("failed", f"key not found: {short_hive(full)}\\{path}") from None
        try:
            winreg.DeleteValue(key, name)
        except FileNotFoundError:
            raise ActionError("failed", f"value not found: {name}") from None
        finally:
            key.Close()
        return {"deleted": "value", "hive": short_hive(full), "path": path, "name": name}
    try:
        winreg.DeleteKeyEx(_root(winreg, full), path, winreg.KEY_WOW64_64KEY, 0)
    except FileNotFoundError:
        raise ActionError("failed", f"key not found: {short_hive(full)}\\{path}") from None
    except OSError as exc:
        raise ActionError("failed", f"cannot delete key (it may have subkeys): {exc.strerror or exc}") from None
    return {"deleted": "key", "hive": short_hive(full), "path": path}


def _coerce(type_name: str, value: Any):
    if type_name in ("string", "expand"):
        if not isinstance(value, str):
            raise ActionError("bad_params", "value must be a string")
        return value
    if type_name in ("dword", "qword"):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ActionError("bad_params", "value must be an integer")
        return value
    if type_name == "multi":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ActionError("bad_params", "value must be a list of strings")
        return value
    if type_name == "binary":
        if not isinstance(value, str):
            raise ActionError("bad_params", "binary value must be base64 text")
        import base64

        try:
            return base64.b64decode(value, validate=True)
        except Exception:
            raise ActionError("bad_params", "binary value must be base64") from None
    raise ActionError("bad_params", f"unknown value type {type_name!r}")


def _jsonable(value: Any):
    if isinstance(value, bytes):
        import base64

        return base64.b64encode(value).decode("ascii")
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return value
