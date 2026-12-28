# 单机安装与首次启用

仅对新建、专用的 Fedora 44 x86_64 Linux 主机或虚拟机执行安装。普通开发机执行 `make doctor`、`make test-ops`。所有脚本在仓库或完整发行包根目录运行。已有 K3s、历史数据库、目录冲突、同名版本、启动检查失败均停下核对，不能通过移除标识或清目录继续。主机管理权可以绕过应用控制，应限制系统账号和备份解密权限。

## 构建与交付

1. 使用专用构建机。安装 Go 1.26.12、Maven 3.9.11、JDK 17.0.21.1、Python 3.11+ 和 PyYAML、Docker（支持 docker image save --platform）、createrepo_c、rpmkeys、kubectl 1.34。使用受信 Git 检出或校验后的原版工程组件包。Go 依赖已随附在 vendor。解开 recon-maven-1.0.0-rc.3.tar.gz，将 RECON_MAVEN_REPO 指向解开的同名目录。构建器按 [Maven 依赖摘要](../deploy/maven.sha256) 只复制已核实的 JAR 和 POM 到新的临时仓库。运行源码验证。更新依赖只在受控构建环境完成，检查来源、更新清单和审核差异后再发布。
2. 在仓库外建立 `OFFLINE_DIR`。放入预先核验的 K3s `v1.34.13+k3s1` 可执行文件 `k3s`、`k3s-airgap-images-amd64.tar.zst`、同版 `install.sh`。锁定的 `images.json` 使用 db、portal、prometheus、alertmanager 四个键，值为预装在构建机 Docker 中的完整 `仓库@sha256:64位摘要`。数据库底座选 Debian 版 PostgreSQL 16，postgres UID 999。门户选 Tomcat 10.1 JDK 17。构建机须已验证这些镜像签名、来源、漏洞和架构。
3. `deb/` 存放目标数据库镜像适用的 pgBackRest 和全部增量依赖。采用 `dpkg -i` 离线安装。`rpms/` 存放目标主机缺少的软件及完整依赖，至少核对 Nginx、openssl、curl、rsync、sqlite、age、pgBackRest、PostgreSQL 16 服务端与客户端、python3-pyyaml、k3s-selinux、container-selinux、iproute、util-linux、logrotate、审计和时钟同步工具。离线引导前 Fedora 基础环境要有 bash、Python 3.11+、dnf、coreutils、findutils、grep、awk、ss、findmnt、openssl、systemd 以及有效的签名密钥。补齐离线站点的时钟源。
4. 将 PGDG Fedora 和 Rancher 公共签名证书放在 `rpms/keys/pgdg.asc` 与 `rpms/keys/rancher.asc`。在 Fedora 44 构建端运行 `python3 ops/rpms.py index "$OFFLINE_DIR/rpms"`。逐包按包名校验签名方后生成 DNF 本地仓库。目标端将再次使用临时密钥环校验同一批 RPM，只从本地目录解析工具依赖。系统发行版的签名证书取自目标机。第三方签名证书仅授权 pgbackrest 和 k3s-selinux。密钥或版本变化须重新审查来源。对核过签名的完整输入目录制作 `SHA256SUMS`，通过独立渠道保管清单摘要。在上级目录执行 `(cd "$OFFLINE_DIR" && find . -type f -print0 | sort -z | xargs -0 sha256sum) > inputs.sha256` 后校对并将清单放入输入目录。目录中不应夹带其他文件、符号链接或密钥。复建此版时应直接使用本版介质中的 rpms、deb、K3s 程序及基础镜像清单等锁定输入，沿用原有 repodata。重新索引会改变仓库时间戳和摘要。更换任何依赖需先独立确认来源，更新 [版本锁](../deploy/versions.lock)、[离线输入清单](../deploy/offline.sha256) 及对应依赖摘要，以新版本重新构建验收。
5. `export OFFLINE_DIR` 后执行 `make build-release VERSION=1.0.0-rc.3 ARCH=amd64`，使用全新版本号。产出 `dist/recon-ops-<版本>-linux-amd64/` 及 tar.gz。检查 `CHECKSUMS`、`images.lock.json`、`sbom.json`、`go-modules.txt`、`version`、镜像清单和恢复材料。预存容器设置 Never，安装后比对实际镜像 ID。给接收方独立交付签名及包摘要。只持有源码或缺失镜像的包不能离线安装。

### 源码取材范围

`make build-release` 和 `make source-package` 首先生成独立暂存目录。在 Git 工作区，文件路径和可执行位取自索引，内容取自当前工作树的普通文件。新文件要先纳入版本控制，未跟踪文件、被忽略的本地文件不会自动加入。正式制包前核对 `git status --short` 和提交号。离线重建也可使用工程组件包，核对独立提供的摘要后解包。构建器逐项比较 `CHECKSUMS` 中的源码摘要，忽略清单外文件和上次的产物。禁止从缺少两种清单的任意目录递归抓取发布文件。

若遇到 `private or generated file`，先检查是否有环境配置、密钥、日志、编辑器临时文件或门户构建目录误入了 Git 索引。依赖更新时排除编辑器交换文件（包括 jsonschema/v6 的 `.swp`）。构建器会拒绝常见私钥标记，核对 WAR 静态资源、类来源和依赖摘要。发布人仍须另行审查提交历史和日志内容，禁止以改扩展名等方式绕过核对。发现真实凭据立即停止交付并执行轮换。

### 核对交付源码与可执行文件

先从独立渠道核对发行压缩包的可信摘要。将 `RELEASE_DIR` 设为实际解包目录，`VERSION` 设为批准的完整版本号。在已核准的工程目录运行 `python3 -B ops/release.py verify "$RELEASE_DIR" "$VERSION"`。除逐项核对 `CHECKSUMS`，还对照 `SOURCE.sha256` 中的运维脚本、数据库、合同、配置与入口文件，核对 `SHA256SUMS` 的离线输入、版本锁和 SBOM 中的 Go、Maven、基础镜像和 WAR 依赖记录。历史包没有构建源码清单时，无法核对那部分来源。发现差异应停用该包并查明来源。重生成包内清单不能消除差异，也不能替代外部可信摘要。

在普通构建账号下解开工程源码与同版部署包。先单独核对受信发行摘要，再从源码目录运行 `RECON_MAVEN_REPO=/受控路径/本地仓库 make reproduce RELEASE_DIR=/受控路径/解开发行目录`。构建机需要与 go-modules.txt 首行一致的 Go 工具链。本次在 Fedora 44 上使用 Go 1.26.12 的 nodwarf5 构建、JDK 17.0.21.1 和 Maven 3.9.11。SOURCE.sha256 关联应用、部署、依赖及自动化测试源码，不包含后补的验收记录。校验软件物料清单、镜像配置及来源后，工具在全新临时目录中禁用 Go 网络解析、使用 vendor 和锁定的 Maven 依赖，逐字节比对 recon、recon-load 和 ops.war。重建程序不操作容器服务。镜像内容与外层归档使用各自的发布摘要验收，未承诺跨工具链生成同一压缩归档。

### 检查控制器启动

安装和升级等待数据库最多 1260 秒，包含 1200 秒的启动探针窗口。API、门户、Worker、Dispatch 各等最多 180 秒，包含 120 秒的启动探针窗口。standard 的 Prometheus、Alertmanager 各等最多 120 秒。控制器就绪即继续。等待期间不会自动批准变更或打开业务门禁。升级在数据库就绪后、提交迁移前会再次核对变更窗口。

超时或观察请求失败时停止操作，核对 `sudo k3s kubectl -n recon get pods -o wide` 和 `sudo k3s kubectl -n recon get events --sort-by=.lastTimestamp`。先检查调度、容器网络、离线镜像和存储挂载，再检查启动、就绪探针与上游依赖。只在受控终端查看原始事件，向外提供时保留组件、分类及次数。核实已执行的迁移、当前版本和变更窗口，按[变更手册](change.md)处置。切勿跳过探针或反复提交迁移。单个控制器的等待上限不改变 A22 原盘重启后 15 分钟内恢复读写和补跑的目标。分别记录重启开始、主机可用与业务可用时间，保留补跑记录。

### 核验门户内容

Tomcat 启动时编译首页 JSP。安装、重装、恢复和切换的入口检查通过本机 HTTPS 读取 `/ops/`，再逐个比较 `ops.war` 内的脚本、样式和图标。`ops/verify.sh` 还会检查登录表单、六个导航入口、响应类型、匿名访问不产生会话和禁用缓存。输出只含页面与资源检查结果及耗时。若 healthz 与 readyz 已通但页面检查失败，保持冻结，核对 Tomcat 启动时的 JSP 编译、挂载的 work 可写性、WAR/镜像摘要与 Nginx 指向的门户端口。不要通过关闭 TLS 验证或跳过检查来放行。

## 准备存储与网络

1. 先核实系统盘和全部数据盘物理关系。按 `deploy/storage/volumes.tsv` 给出独立持久挂载、卷标、UID 及最低容量。生产按批准的日增量与保留天数扩大。compact 4 核 8 GiB，standard 8 核 16 GiB，临盘预算分别 8 GiB、32 GiB。每个卷使用固定 UUID、加密卷、文件系统配额。备份不得与业务卷或系统盘共用物理设备。虚机设备隔离须在宿主机核实。系统、K3s 状态、数据库、交付制品与日志也需静态加密。
2. 在每个卷根创建 `.recon-instance`，内容为同一实例 ID 和换行，root 所有、0444。实例 ID 用 3–64 个字母数字、减号或下划线。inbox 和 backup 根目录由 root 管理并设 0755，敏感子目录 0700。其他卷 0700，UID 见表。业务进程用 UID 10001，PostgreSQL 用 UID 999。根目录禁止符号链接或组写。实例 ID、卷标、UUID、磁盘映射和只读属性在重启时复核。硬件 RAID 或虚拟磁盘隐藏实际设备时另存物理证据。
3. inbox 采用 `/srv/recon/inbox/范围/日期/A或B/来源版本/`。宿主人员在每个批准日准备所属来源目录，A、B 由不同 Linux 用户管理，父目录不可由任一来源重命名。只给 UID 10001 目录遍历、只读权限。约束同一文件只允许正常文件，并为新增文件继承扫描器可读 ACL。先写 .part、同步、同盘改名，最后交 manifest.json。PRODUCTION 和 SHADOW 的范围、日期两级目录由 root 管理，禁止组或其他人写。A、B 目录 UID 必须不同且都不能为 root 或 10001。例如 A 由 20001:10001 所有，B 由 20002:10001 所有，目录权限 2750。版本目录为 2750，普通文件 0640，所有者与来源 UID 一致。不得给其他人任何权限。门户上传区由 API 管理。
4. 保持 SELinux 强制模式。先核实本机容器数据目录、K3s 和 Nginx 的标签，核查 `ls -Z`、`ausearch -m AVC -ts recent` 及本地代理到 Service 的访问权限。只配置已审查的最小权限规则。安装器保留宿主强制模式，安装离线的 k3s-selinux 和 container-selinux 策略包，在强制模式下显式启用 K3s 的 `--selinux`。安装器不接管已有集群。K3s 管理节点内部的容器转发和网络策略。专机上的 [SELinux 模块](../deploy/selinux/recon_nginx.cil) 仅增加 httpd_t 到 http_cache_port_t 的 TCP name_connect，宿主其他 httpd_t 进程也会继承此权限，禁止与无关网站共用。无需启用 httpd_can_network_connect 或 httpd_can_network_relay。recon-nginx.service 另限制到 127.0.0.1、默认 Pod 网段 10.42.0.0/16 和 Service 网段 10.43.0.0/16。只放行 ClusterIP 将使地址转换后的响应无法返回。部署前核对这两个专用网段与现网无重叠。核实空卷后执行 `ops/check-volumes.sh "$INSTANCE" prepare`。首装器通过 [持久标签清单](../deploy/selinux/contexts) 将受控发行目录下的脚本和二进制标为 bin_t，Nginx 可写目录标为 httpd_var_lib_t，已验专用容器卷及数据库备份区使用 container_file_t。检查 `semanage fcontext -l -C` 和 `matchpathcon -V /srv/recon/current/ops/volume-guard.sh`。严禁对含其他数据的目录批量改标签。主机侧预先隔离 K3s 管理、应用内网、指标端口，禁止从外部路由到 Pod 与 Service。仅从本机进入 HTTPS 8443。虚机仅允许受控的主机回环转发。

## 共享卷和 SELinux

API、扫描 Job、Worker 与发件器会先后挂载同一业务卷。渲染器从实例标识固定生成三组 MCS 类别，给这四种工作负载设置一致的 [Pod 安全上下文](https://kubernetes.io/docs/tasks/configure-pod-container/security-context/)。数据库、门户、维护和监控使用各自的运行时标签。实际文件访问仍受只读挂载和 UID 权限限制。每台专机只装一套实例。

首班和每次升级均比较 `ops/render.py` 输出的 `seLinuxOptions.level` 与实际 Pod，执行 `ls -Zd /srv/recon/{uploads,archive,reports,work}`，通过浏览器上传后至少观察两轮扫描。若出现上传 503 或扫描权限错误，检查 AVC 和新建 Pod 是否改变了共享卷标签。变更前须冻结和排空所有旧 Job，不能直接对运行中的卷递归执行 restorecon，也不能通过关闭 SELinux 恢复服务。
5. 准备 root 管理的 `/etc/recon/`，受信任 CA `ca.crt`，含 IP SAN 127.0.0.1 的完整证书链 `portal.crt`，私钥 `portal.key`，仅有公钥接收人的 `recovery.age`。私钥和 age 解密身份严禁入包。隔离验收机另写 `/etc/recon/environment` 为 `isolated`。非隔离机不得伪造此标记。

## 离线部署顺序

1. 在断网、无缓存的隔离机用独立签名校验包，再以 root 解包到只读临时位置。运行 `ops/preflight.sh` 和 `ops/install.sh` 查看缺项。后者无参数退出 3。运行 `ops/check-volumes.sh "$ID" prepare`。首装时缺 K3s 为预期，其余引导需求见上节。
2. 经批准运行 `ops/install.sh --init "$ID" compact` 或 standard。脚本拒绝覆盖、重建经历初始化的数据库。依次核对制品和空盘，登记卷、安装离线 RPM、配置 K3s 守卫、启用 Secrets 加密、导入镜像、创建静态 PV/PVC、数据库和迁移 Job，然后启用冻结的应用和代理。Worker 与发件器的副本数均为零，CronJob 已挂起。重新运行只复核已成功安装的同版实例。半途失败时保全日志、数据库标志和阶段文件，由管理员核对实际状态，禁止强制清空重装。
3. 运行 `ops/verify.sh`。仅 `/ops/healthz` 和 `/ops/readyz` 都返回 200 才能继续。K3s 查询使用 `/usr/local/bin/k3s kubectl --kubeconfig=/etc/rancher/k3s/k3s.yaml -n recon`，检查 Pod、PVC、NetworkPolicy、Service、Job。数据库重建演练只在获准的专用虚机进行，重建后核对实例号、报告、回执和迁移摘要。验门户拒绝直连数据库和外部网络。
4. 准备仅 root 可读的 0600 初始账号文件，顶层字段 `scope_id`、`mode`、`users`。每个用户含 `username`、`person`、`password`、`roles`。账号及人员编号为 3–64 位字母数字、下划线或减号。每人单独随机口令，14–72 字节，分渠道交付。可以用同一结构的受控名册，把每人的 password 字段替换为已核实的 age_recipient 公钥。执行 `python3 ops/issue-accounts.py --create "$ID" --roster "$ROSTER" --output "$PRIVATE_DIR"`，输出路径须位于加密的 root 私有目录下且不存在。工具创建 bootstrap.json 和单独的加密信封，不向外发送。核准个人公钥归属后分渠道移交对应信封。至少两位不同的 ADMIN 和 REVIEWER。TEST、SHADOW、PRODUCTION 各用独立范围和用户，SHADOW 禁止 RECIPIENT。运行 `ops/bootstrap.sh --apply "$ID" "$FILE"`，核对审计后收回临时文件。维护 Job 使用受限的短期 Secret。脚本遇到断电时需人工清点残留 Secret 与实际审计。已有范围增员通过 [账号交接](../docs/rbac.md) 的 enroll 操作创建零授权账号，双人完成角色提案和批准。已有账号轮换用 `ops/rotate.sh --apply "$ID" "$USER_ID" "$PASSWORD_FILE" "$CHANGE"`。核验旧会话失效。
5. 首次备份并核验恢复链。按 [变更手册](change.md) 确认唯一输出者、建立独立变更凭据后激活。首次先只启用 TEST 或 SHADOW，确认映射、日历、留存与时限。生产需独立批准并提供五天影子证据。日常操作见 [门户说明](../docs/portal.md)。
6. 隔离验收机设 `RECON_ISOLATED_INSTANCE` 和 `OFFLINE_PACKAGE` 后执行 `make verify-offline PROFILE=compact`、`make test-entry`，再按门户说明完成 `make test-e2e`。分别保存断网证明、初次安装、浏览器流程、重启和重复安装结果。一个健康探针成功不足以签发 A18。

检查 `systemctl is-active recon-logrotate.timer`、`ls -Zd /var/lib/recon/nginx/logs`，核对[日志标签与轮转](alerts.md#入口日志与轮转)。旧版升级保留原日志，改用独立日志子目录。首次启用前若尚无共同恢复点，在账号初始化完成后执行 `systemctl start recon-backup.service`，检查服务结果和备份链。未经核验不得开放输出。

## 实施时核对的上游文档

K3s 离线组件及版本参照 [离线安装](https://docs.k3s.io/installation/airgap) 和 [锁定版本发布页](https://github.com/k3s-io/k3s/releases/tag/v1.34.13%2Bk3s1)。调度和卷定义参照 [CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/) 及 [本地卷](https://kubernetes.io/docs/concepts/storage/volumes/#local)。核对 [网络策略](https://kubernetes.io/docs/concepts/services-networking/network-policies/) 与 [Nginx 代理路径](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)。按 [K3s 私有仓库设置](https://docs.k3s.io/installation/private-registry) 关闭默认端点回退。部署时随包写入 registries.yaml，Docker Hub 和通配项都指向本机关闭的端口 1。冷启动若遇到基础镜像尚未导入，先核对 K3s 镜像导入日志和本地镜像清单。缺失时修复离线包，禁止临时恢复公网回退。上述操作本身不依赖在线访问。

## 数据库字符集

本版空库初始化指定 UTF8 编码和 C 排序、字符分类，与逐字节归并和开发库保持一致。在 db-0 的 recon 库执行 `select datcollate,datctype,pg_encoding_to_char(encoding) from pg_database where datname=current_database()`，新库应为 C、C、UTF8。已存在数据库不执行 initdb。历史介质若使用其他区域设置，先在恢复机核实区域和排序库版本，评估索引与既有数据，禁止为改变排序清空卷。

## 运行状态对照

自 1.0.0-rc.2 起，运行清单显式查询 Job。先核对冻结阶段 `frozen`，再核对写入程序就绪且扫描挂起的 `prepared`。即使没有 Pod，未取得最终条件、仍有活动或正在终止的 Job 都会阻止进入下一阶段。暂停的 Job 也会等待。通过查询事件、所属任务和迁移记录确定处置方式，按[排空标准](change.md#如何确认任务已排空)复核。未完成任务不得靠删除来放行。早于 rc.2 的包缺少这项二次核对。rc.3 还会复核维护任务 UID，失联时按[账号维护故障卡](failures.md#账号维护期间失联)处置。

若资源清单返回 `TimeoutExpired` 或等待超时，此次核对未完成。`runtime.py` 的单次 Kubernetes 请求超时为 45 秒，整个清单命令的时限为 60 秒。一条命令可能读取多类资源。保存具体阶段与时间，先按[检查控制器启动](#检查控制器启动)核实 API 可用性、节点资源和事件，检查并发的备份与扫描。在受控终端确认故障解除后重新读取完整清单。部分结果不得用于放行。

按本机已安装版本执行 `sudo python3 -B /srv/recon/current/ops/runtime.py observe`。程序从指定 K3s 配置读取控制器和运行 Pod，核对不可变镜像标识、资源、探针、卷源、挂载权限、服务映射、网络策略及 Nginx 配置。卷须 Bound，PV 本地目录、节点亲和、Retain 及实际声明 UID 要吻合。observe 只核实资源和当前副本，不判定是否已经放行。排空完成用 frozen，Worker 已就绪且定时器尚暂停用 prepared，已恢复调度用 active。放行业务前仍须核对数据库门禁、启动代号、唯一输出授权和实际访问测试。
