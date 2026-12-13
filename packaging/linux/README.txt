掼蛋 AI —— Linux 独立运行版 / Guandan AI — standalone Linux build
==================================================================

这个包自带 Python 解释器、Rust 规则引擎和全部依赖，
**目标服务器不需要装 Python、不需要 pip、不需要虚拟环境**。

This bundle ships its own Python interpreter, the Rust rules engine and every
dependency. The target server needs **no Python, no pip, no virtualenv** —
only a Linux kernel and glibc (see "glibc" below).


一、目录结构 / What's inside
----------------------------
  guandan            主程序（自带解释器） / the program (interpreter included)
  _internal/         打包进去的依赖（只有目录版才有） / bundled dependencies
  bin/run.sh         前台运行（systemd 用） / run in the foreground
  bin/start.sh       后台启动 / start in the background
  bin/stop.sh        停止 / stop
  bin/status.sh      看状态 / status
  etc/guandan.service  systemd 单元 / systemd unit
  guandan_data/      数据目录（模型库、训练记录） / data folder
  playHistory/       牌局记录（保存的对局） / saved rounds
  logs/              日志 / logs
  run/               pid 文件 / pid file


二、最快上手 / Quick start
---------------------------
  tar -xzf guandan-linux-*-v*.tar.gz
  cd guandan-linux-*
  ./bin/start.sh                 # 后台启动，监听 0.0.0.0:8000
  # 浏览器打开 http://<服务器IP>:8000/
  ./bin/status.sh                # 看状态
  ./bin/stop.sh                  # 停止

  换端口 / different port:
      PORT=9000 ./bin/start.sh


三、装成系统服务 / Run as a systemd service
--------------------------------------------
  sudo mkdir -p /opt/guandan
  sudo cp -a ./. /opt/guandan/
  sudo cp /opt/guandan/etc/guandan.service /etc/systemd/system/guandan.service
  sudo systemctl daemon-reload
  sudo systemctl enable --now guandan
  sudo systemctl status guandan
  journalctl -u guandan -f        # 看日志

  建议建一个专用用户（可选，但更干净）：
      sudo useradd -r -s /usr/sbin/nologin -d /opt/guandan guandan
      sudo chown -R guandan:guandan /opt/guandan
      # 然后在 service 文件里加上 User=guandan / Group=guandan

  防火墙 / firewall（局域网手机要连的话）：
      sudo ufw allow 8000/tcp        # 或 sudo firewall-cmd --add-port=8000/tcp


四、数据放在哪 / Where the data lives
-------------------------------------
  模型库、训练记录、模型显示名  ->  guandan_data/
  保存的对局（牌局记录）        ->  playHistory/

  换位置：
      export GUANDAN_HOME=/data/guandan        # 模型库 / 训练记录
      export GUANDAN_PLAY_HISTORY_DIR=/data/history   # 牌局记录

  升级时只要保留 guandan_data/ 和 playHistory/，其余换成新版本即可。


五、这个版本能做什么 / What this build can do
----------------------------------------------
  能 / yes:
    - 局域网对战平台（网页 + WebSocket，手机浏览器就能加入）
    - 内置模型用 numpy 推理（不需要 PyTorch）
    - 导入牌局记录、复盘

  不能 / no:
    - 训练。训练需要 PyTorch（约几个 GB），这个包默认不带。
      要训练就用源码安装（见仓库 scripts/install.sh），或者用
      `--with-torch` 重新打一个带 PyTorch 的包（包会变成 2 GB 以上）。


六、glibc 要求 / glibc requirement
-----------------------------------
  这个包是用打包机器上的 glibc 编的（libstdc++ / libgcc_s 是从打包机器带进
  包的），目标机的 glibc 必须 **不低于** 下面这个版本：

      (见构建脚本输出的 "glibc" 一行)

  查目标机的版本：
      ldd --version | head -1

  打包机器越老，这个要求就越低：
    - 用系统自带的 Python 打包        -> 要求跟系统发行版一样（Debian 13 / Ubuntu 24.04 是 2.38）
    - 用 uv 的独立 Python 3.12 打包   -> libpython 只要 2.17，但 libstdc++ 仍然跟着打包机器
  要支持更老的服务器（比如 CentOS 7 的 glibc 2.17），就在同样老的系统上
  跑一次 `packaging/build_linux.sh`，命令完全一样。


七、排错 / Troubleshooting
---------------------------
  - 服务起不来：看 logs/guandan.log，或者前台跑 ./bin/run.sh 直接看报错。
  - 端口被占：PORT=9000 ./bin/start.sh
  - 手机连不上：确认 HOST=0.0.0.0，且防火墙放行了端口。
  - 想确认包本身是好的：./guandan --selftest
