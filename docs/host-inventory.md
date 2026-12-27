# P01 开发环境与部署记录

2026-12-27 首次执行 `make doctor` 读取 Fedora 44 WSL (x86_64)、32 个逻辑 CPU、16272592 KiB 内存、工作区 ext4，普通用户。Go 1.26.12、PostgreSQL 16.15、OpenJDK 25 JRE、kubectl 1.34.13、Nginx 1.30.9、ShellCheck 可用，PATH 缺 javac、mvn、k3s、sqlite3。Docker 客户端存在但当前用户不能连接守护进程。未见可核实的 NTP、生产卷、独立备份介质或 K3s 安装。开发可继续，部署及生产准入受阻。

目标主机待登记。安装前另存 `make doctor`、`lsblk -o NAME,TYPE,PKNAME,SIZE,LABEL`、`df -ih`、`timedatectl`、`getenforce` 与端口占用核对结果。向值班人员提供脱敏副本。按虚机所在物理磁盘追溯备份设备，虚拟磁盘名不同不足以通过 A23。compact 最低 4 核 8 GiB、standard 最低 8 核 16 GiB。镜像与业务计算共享资源，按实测核准并发和磁盘额度。
