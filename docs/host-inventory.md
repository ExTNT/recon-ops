# P01 开发环境与部署记录

2026-12-27 首次执行 `make doctor` 读取 Fedora 44 WSL (x86_64)、32 个逻辑 CPU、16272592 KiB 内存、工作区 ext4，普通用户。Go 1.26.12、PostgreSQL 16.15、OpenJDK 25 JRE、kubectl 1.34.13、Nginx 1.30.9、ShellCheck 可用，PATH 缺 javac、mvn、k3s、sqlite3。Docker 客户端存在但当前用户不能连接守护进程。未见可核实的 NTP、生产卷、独立备份介质或 K3s 安装。此为首次盘点。后续已补齐隔离构建与测试依赖，未对宿主执行生产安装。

目标主机待登记。安装前另存 `make doctor`、`lsblk -o NAME,TYPE,PKNAME,SIZE,LABEL`、`df -ih`、`timedatectl`、`getenforce` 与端口占用核对结果。向值班人员提供脱敏副本。按虚机所在物理磁盘追溯备份设备，虚拟磁盘名不同不足以通过 A23。compact 最低 4 核 8 GiB、standard 最低 8 核 16 GiB。镜像与业务计算共享资源，按实测核准并发和磁盘额度。

## 隔离开发复测

2026-12-28 以普通账号重跑[开发机盘点](results/full/pre-rc-host.txt)，JDK 17 和 Maven 3.9.11 就绪。用 lab.28 介质的 `sqlite-3.51.2-3.fc44.x86_64.rpm` 校验发行清单、RPM 签名和单文件摘要，取出 sqlite3 到项目工具目录。未改动宿主系统包、集群、系统服务或卷配置。[复测](results/full/pre-rc-sqlite-verified.txt)开发项通过，在线 SQLite 副本和损坏归档检查通过。部署预检列出的 root 表示当前检查的身份。该工作区没有正式实例和专用数据、备份挂载，仍不具备生产准入条件。

2026-12-27，项目内 Git 已恢复。使用项目工具目录中的 Temurin 17.0.21.1、Maven 3.9.11、Tomcat 10.1.63，及专用 Docker 29.10.2 服务。未安装宿主 K3s，未重启宿主。开发数据库使用 PostgreSQL 16.15，容器 PostgreSQL 16.16，pgBackRest 2.60.2。WSL 未提供 KVM，专用测试机使用 QEMU 软件模拟。网络命名空间仅保留回环，测试授时读取 Hyper-V 参考时钟，chronyd 不控制宿主时间。虚机磁盘为同一设备上的独立镜像，不能证明业务卷和备份卷的物理隔离。

2026-12-28 早间 WSL 开发环境重新启动。`uptime -s` 为北京时间 07:00:37，本轮首条持久日志在 07:01:13。宿主内核由 [6.18.54.1](results/full/pre-rc-host.txt) 变为 [6.18.58.1](results/full/src2-rc-host-restore.txt)。重新核对四个构建底座、全部离线依赖和 lab.28 回退包，未重新下载。宿主重启中断了两项数据库验证和一次尚未执行升级的客机安装。[A02、A03](results/full/src2-rc-restore-results.txt) 在当前内核上复测通过。软件仿真客机与使用宿主内核的非特权 K3s 应分开计量。

## 无外网的单机部署试验

cold2 为 Fedora 44 Cloud x86_64 独立客机，QEMU TCG、4 vCPU、8448 MiB RAM、SELinux Enforcing。64 GiB 系统盘及七个 ext4 测试卷，均为宿主上的独立镜像文件。外层网络命名空间只有回环，安装包以只读光盘接入。宿主测试浏览器通过同一隔离空间内的 SSH 转发连接客机回环 HTTPS，节点服务未映射到外部网络。镜像导入前后核查见[网络记录](results/full/cold2-network.txt)。

1.0.0-lab.5 使用 compact。初次安装 625 秒，同机二次执行 51 秒，保留数据库身份、审批、文件引用、账号与回执。证据见[安装](results/full/cold2-init5.txt)、[安装核验](results/full/cold2-verify5.txt)和[重装](results/full/cold2-reinstall5.txt)。开发机原生压测、TCG 客机部署和目标机性能须分别记录。
