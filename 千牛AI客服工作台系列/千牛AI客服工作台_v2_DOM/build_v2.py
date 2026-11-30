import datetime
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
dist = os.path.join(BASE, "dist_v2_" + stamp)
work = os.path.join(BASE, "build_v2_" + stamp)
cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--console",
       "--name", "千牛AI客服工作台_v2", "--distpath", dist, "--workpath", work,
       "--specpath", work, "--add-data", f"{os.path.join(BASE,'data')};data",
       "--add-data", f"{os.path.join(BASE,'app')};app", os.path.join(BASE, "run_v2.py")]
print(" ".join(cmd))
subprocess.check_call(cmd)
print(os.path.join(dist, "千牛AI客服工作台_v2.exe"))
