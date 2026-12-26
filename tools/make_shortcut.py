# -*- coding: utf-8 -*-
"""生成桌面快捷方式（修正 pylnk3 对中文路径段漏标 UNICODE 类型的问题）。

用法: python tools/make_shortcut.py <目标exe> <lnk路径> [描述]
"""
import sys
from pathlib import Path

from pylnk3 import Lnk, PathSegmentEntry, for_file


def make(target: str, lnk_path: str, desc: str = "") -> bool:
    target = str(Path(target).resolve())
    wd = str(Path(target).parent)
    lnk = for_file(target, None, description=desc or None, icon_file=target, work_dir=wd)
    # pylnk3 在 write() 里先取 entry_type 再给 self.type 追加 " (UNICODE)"，导致类型 ID 仍是 ANSI 版本；
    # 这里提前标好，让类型 ID 用 0x35/0x36（UNICODE 版）。
    for item in lnk.shell_item_id_list.items:
        if isinstance(item, PathSegmentEntry):
            name = item.full_name or item.short_name or ""
            try:
                name.encode("ascii")
            except UnicodeEncodeError:
                if " (UNICODE)" not in (item.type or ""):
                    item.type = (item.type or "") + " (UNICODE)"
    lnk.save(lnk_path)

    chk = Lnk(lnk_path)
    ok = (chk.path == target)
    print("saved:", lnk_path)
    print("target:", chk.path, "| match:", ok)
    print("desc:", chk.description)
    print("items:", [(getattr(i, "type", None), getattr(i, "full_name", None)) for i in chk.shell_item_id_list.items])
    return ok


if __name__ == "__main__":
    target = sys.argv[1]
    lnk_path = sys.argv[2]
    desc = sys.argv[3] if len(sys.argv) > 3 else ""
    sys.exit(0 if make(target, lnk_path, desc) else 1)
