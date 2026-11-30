import datetime, os, subprocess, sys

BASE = os.path.dirname(os.path.abspath(__file__))
stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
dist = os.path.join(BASE, 'dist_dashboard_' + stamp)
work = os.path.join(BASE, 'build_dashboard_' + stamp)
cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile', '--console',
       '--name', '千牛AI客服工作台', '--distpath', dist, '--workpath', work,
       '--specpath', work, '--add-data', f'{os.path.join(BASE,"data")};data',
       '--add-data', f'{os.path.join(BASE,"app")};app', os.path.join(BASE, 'run_dashboard.py')]
print(' '.join(cmd)); subprocess.check_call(cmd)
print(os.path.join(dist, '千牛AI客服工作台.exe'))
