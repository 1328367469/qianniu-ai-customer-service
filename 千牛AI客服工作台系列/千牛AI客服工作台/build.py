"""PyInstaller 打包脚本（规避已知坑）。

坑1：不用 --clean（会删 build 目录触发拦截）——这里先用 shutil 清空。
坑2：单文件 --onefile，--windowed 无控制台（GUI 程序）。
坑3：中文 exe 名——先用英文名打包，再重命名为中文，避免 spec 中文名问题。
"""
import os
import sys
import subprocess
import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(BASE, "app")
NAME_EN = "QianNiuAIBot"
NAME_CN = "千牛AI客服工作台"


def pick_distpath():
    """选一个可用且不冲突的输出目录。

    背景：Windows 下 dist 常被杀软/索引器短暂占用，导致删除/重命名失败
    （WinError 32 / Device or resource busy）。这里不做任何 delete/rmtree，
    而是换一个新的输出目录，彻底绕开占用。
    """
    base = os.path.join(BASE, "dist")
    if not os.path.exists(base):
        return base
    # 已存在 -> 用带时间戳的新目录，避免触碰被占用的旧文件
    ts = datetime.datetime.now().strftime("%H%M%S")
    return base + "_" + ts


def pick_workpath(ts):
    """每次都用全新的工作目录。

    坑：复用同一个 workpath 时，PyInstaller 会尝试 os.remove(base_library.zip)
    重新生成，在启用了删除保护的宿主环境里会被拦截（fail-closed），导致
    EXIT=1。用一次性目录可彻底绕开删除动作。
    """
    return os.path.join(BASE, "build_" + ts)


def main():
    console = "--console" in sys.argv  # 开发调试用，默认 windowed
    distpath = pick_distpath()
    ts = os.path.basename(distpath).replace("dist_", "")
    workpath = pick_workpath(ts)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--onefile",
        "--windowed" if not console else "--console",
        "--name", NAME_EN,
        "--distpath", distpath,
        "--workpath", workpath,
        "--specpath", workpath,
        # 注：不 --add-data data。冻结态下 paths.py 把数据目录解析到「exe 同级目录」，
        # 运行时读写的是 exe 旁的 data\，打包进去只会白白增大体积且不会被用到。
        os.path.join(APP, "main.py"),
    ]

    print("打包命令：", " ".join(cmd))
    subprocess.check_call(cmd)

    src = os.path.join(distpath, NAME_EN + ".exe")
    dst = os.path.join(distpath, NAME_CN + ".exe")
    if os.path.exists(src):
        os.rename(src, dst)
    print("打包完成：", dst)
    # 在 dist 同级放一个指针文件，指明最新产物位置
    try:
        with open(os.path.join(BASE, "dist_latest.txt"), "w", encoding="utf-8") as f:
            f.write(os.path.relpath(dst, BASE))
    except Exception:
        pass


if __name__ == "__main__":
    main()
