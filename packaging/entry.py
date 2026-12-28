"""PyInstaller 진입점."""
import sys

if sys.argv[1:2] == ["--model3d-worker"]:   # 3D 읽기 프로세스(model3d/worker.py): Qt 를 불러오기 전에 가로챈다
    from oneview.model3d.worker import main as worker_main

    raise SystemExit(worker_main())

from oneview.__main__ import main

raise SystemExit(main())
