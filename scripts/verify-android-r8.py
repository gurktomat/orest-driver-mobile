#!/usr/bin/env python3
"""Checks a finished, compressed Android bundle (.aab) before it is published. Usage: scripts/verify-android-r8.py <app-release.aab>

R8 removes and renames what it does not see being used. What the app finds BY NAME while it runs breaks without a build error: with
R8 merely switched on the driver app closed itself at the start, and the number on the app's icon would have vanished on Samsung,
Huawei, Oppo, Vivo, Asus and ZTE phones with no error at all (2026-12-26). The rules are in android/app/proguard-rules.pro.

Reads the bundle itself, not the build's logs:
  1. R8's own statistics (r8.json), the ones Google Play reads: at least 25% each from 2027-02-15; here 40%, so there is time to react.
  2. Every Capacitor plugin of capacitor.plugins.json under its own name, with the constructor Capacitor calls and its marked functions.
  3. The annotation types Capacitor reads at run time.
  4. The icon number's class for every phone brand, with its constructor.
  5. Every ring tone MainActivity names, and the picture of an alert.
"""
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_PERCENT = 40


class Dex:
    """Just enough of the DEX format: the classes a file defines, their functions, and the annotations on both."""

    def __init__(self, data: bytes) -> None:
        self.d = data
        u = lambda at: struct.unpack_from("<I", data, at)[0]  # noqa: E731
        self.strings = [self._string(u(u(0x3C) + 4 * i)) for i in range(u(0x38))]
        self.types = [self.strings[u(u(0x44) + 4 * i)] for i in range(u(0x40))]
        protos = [(u(u(0x4C) + 12 * i + 4), u(u(0x4C) + 12 * i + 8)) for i in range(u(0x48))]
        methods = []
        for i in range(u(0x58)):
            _cls, proto, name = struct.unpack_from("<HHI", data, u(0x5C) + 8 * i)
            methods.append((self.strings[name], protos[proto][1] == 0))
        self.classes: dict[str, dict] = {}
        for i in range(u(0x60)):
            c = struct.unpack_from("<8I", data, u(0x64) + 32 * i)
            entry = {"functions": set(), "marks": set(), "marked": 0}
            if c[6]:
                entry["functions"] = self._functions(c[6], methods)
            if c[5]:
                entry["marks"], entry["marked"] = self._marks(c[5])
            self.classes[self.types[c[0]][1:-1].replace("/", ".")] = entry

    def _leb(self, at: int) -> tuple[int, int]:
        value = shift = 0
        while True:
            b = self.d[at]
            at += 1
            value |= (b & 0x7F) << shift
            if b < 0x80:
                return value, at
            shift += 7

    def _string(self, at: int) -> str:
        _n, at = self._leb(at)
        return self.d[at:self.d.index(b"\0", at)].decode("utf-8", "replace")

    def _functions(self, at: int, methods: list) -> set:
        counts = []
        for _ in range(4):
            n, at = self._leb(at)
            counts.append(n)
        for n in counts[:2]:  # fields: index difference, access flags
            for _ in range(n * 2):
                _v, at = self._leb(at)
        found = set()
        for n in counts[2:]:  # methods: index difference, access flags, code offset
            index = 0
            for _ in range(n):
                diff, at = self._leb(at)
                index += diff
                _flags, at = self._leb(at)
                _code, at = self._leb(at)
                name, no_parameters = methods[index]
                found.add(name + ("()" if no_parameters else "(...)"))
        return found

    def _set(self, at: int) -> set:
        size = struct.unpack_from("<I", self.d, at)[0]
        out = set()
        for i in range(size):
            item = struct.unpack_from("<I", self.d, at + 4 + 4 * i)[0]
            kind, _ = self._leb(item + 1)
            out.add(self.types[kind][1:-1].replace("/", "."))
        return out

    def _marks(self, at: int) -> tuple[set, int]:
        on_class, fields, methods, _params = struct.unpack_from("<4I", self.d, at)
        marked = 0
        for i in range(methods):
            _m, off = struct.unpack_from("<2I", self.d, at + 16 + 8 * fields + 8 * i)
            marked += "com.getcapacitor.PluginMethod" in self._set(off)
        return (self._set(on_class) if on_class else set()), marked


def main() -> int:
    bundle = zipfile.ZipFile(sys.argv[1])
    names = bundle.namelist()
    wrong: list[str] = []

    stats = [n for n in names if n.endswith("/r8.json")]
    if not stats:
        print("FAIL: the bundle was not compressed (no r8.json): is minifyEnabled still true?")
        return 1
    for key, value in (json.loads(bundle.read(stats[0])).get("stats") or {}).items():
        share = 100 - value
        print(f"  {key.removeprefix('no').removesuffix('Percentage'):13} {share:5.1f}%")
        if share < MIN_PERCENT:
            wrong.append(f"{key}: only {share:.0f}%, Google asks for 25%. A keep rule covers too much")

    classes: dict[str, dict] = {}
    size = 0
    for n in names:
        if re.fullmatch(r"base/dex/classes\d*\.dex", n):
            data = bundle.read(n)
            size += len(data)
            classes.update(Dex(data).classes)
    print(f"  code {size / 1048576:.1f} MB, {len(classes)} classes")

    for mark in ("annotation.CapacitorPlugin", "annotation.Permission", "annotation.ActivityCallback", "annotation.PermissionCallback", "PluginMethod"):
        if f"com.getcapacitor.{mark}" not in classes:
            wrong.append(f"com.getcapacitor.{mark} is gone: no native function would work")

    plugins = json.loads(bundle.read("base/assets/capacitor.plugins.json"))
    for plugin in plugins:
        found = classes.get(plugin["classpath"])
        if found is None:
            wrong.append(f"plugin {plugin['pkg']}: {plugin['classpath']} is gone or renamed")
        elif "<init>()" not in found["functions"]:
            wrong.append(f"plugin {plugin['pkg']}: its constructor is gone")
        elif not found["marks"] & {"com.getcapacitor.annotation.CapacitorPlugin", "com.getcapacitor.NativePlugin"} or not found["marked"]:
            wrong.append(f"plugin {plugin['pkg']}: the marks Capacitor looks for are gone")
    print(f"  {len(plugins)} plugins")

    brands = [c for c in classes if re.fullmatch(r"me\.leolin\.shortcutbadger\.impl\.\w+Bad(g)?er", c)]
    for need in ("Samsung", "Huawei", "OPPO", "Vivo", "Asus", "ZTE", "Sony", "NewHtc", "Default"):
        if not any(c.split(".")[-1].startswith(need) and "<init>()" in classes[c]["functions"] for c in brands):
            wrong.append(f"the number on the app's icon: the class for {need} phones is gone or cannot be created")
    print(f"  icon number: {len(brands)} phone brands")

    activity = next((ROOT / "android/app/src/main/java").rglob("MainActivity.java")).read_text(encoding="utf-8")
    tones = sorted(set(re.findall(r'"/raw/(\w+)"', activity)))
    for tone in tones:
        if not any(re.fullmatch(rf"base/res/raw[^/]*/{tone}\.\w+", n) for n in names):
            wrong.append(f"ring tone {tone} is gone")
    if not any(re.fullmatch(r"base/res/drawable[^/]*/ic_stat_notify\.xml", n) for n in names):
        wrong.append("the picture of an alert (ic_stat_notify) is gone")
    print(f"  {len(tones)} ring tones")

    for line in wrong:
        print("FAIL:", line)
    print("OK: the compressed app is complete" if not wrong else f"{len(wrong)} problem(s): see android/app/proguard-rules.pro")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
