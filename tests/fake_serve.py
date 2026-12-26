# -*- coding: utf-8 -*-
"""冒烟测试辅助：启动假 Strata/Ollama 服务并写实例文件，常驻等待被结束。"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fake_localai import FakeLocalAI, SMALL  # noqa: E402


def main() -> None:
    inst_dir = Path(sys.argv[1])
    info_path = Path(sys.argv[2])
    fake = FakeLocalAI(loaded=True, small_loaded=[SMALL], unload_delay=0.2, load_delay=0.6).start()
    fake.write_instance(inst_dir)
    info_path.write_text(
        json.dumps({"strata_dir": str(inst_dir), "ollama_base": fake.ollama_base}), encoding="utf-8"
    )
    print("ready", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
