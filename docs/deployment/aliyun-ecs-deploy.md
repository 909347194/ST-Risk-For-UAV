# 阿里云 ECS（2核2G / 40G，Ubuntu 24.04 LTS）部署手册

> 适用：`ecs.e-c1m1.large`（2 vCPU 2 GiB，华中1 武汉-本地地域，ESSD Entry 40 GiB，Ubuntu 24.04 LTS）。
> 购买时选了 0 Mbps 带宽/未分配公网 IP 的话，在实例页点「分配公网 IP」：计费选「按使用流量」、峰值带宽 5 Mbps。
> 24.04 LTS 对 Docker 支持成熟，`docker.io` + `docker-compose-v2` 在 Ubuntu 官方源可直接装；
> 之前的 Ubuntu 26.04 镜像不再使用。
> 2G 内存装不下「Postgres + Python 算法 + Node + Nginx」+ 镜像构建，所以采用：
> **本地（Windows Docker Desktop）构建镜像 + 本地导出数据库 → 上传服务器 → `docker load` 直接运行**。
> 服务器上不执行 `docker compose build`，也不需要连 Docker Hub / GitHub release。

## 架构与端口

```
浏览器 :8080 ──> frontend (nginx:80，静态 dist 含 cesium/ worlds/)
                    ├─ /api/v1/    ──> node-backend:3000
                    ├─ /__space/   ──> node-backend:3000（对话工程落盘）
                    └─ /api/python/──> python-backend:8000（/api/v1/* 算法）
node-backend ──> python-backend:8000 / postgres:5432
python-backend ──> postgres:5432
postgres（PostgreSQL 16 + pgvector + PostGIS）只绑定 127.0.0.1:5432
```

- 对外只暴露 **8080**（阿里云安全组放行 TCP 8080）；5432/8000/3000 只在 `127.0.0.1`。
- 镜像名：`st-risk/postgres:local`、`st-risk/python-backend:local`、`st-risk/node-backend:local`、`st-risk/frontend:local`。

## 第 1 步：本地准备（Windows + Docker Desktop）

在仓库根目录（Git Bash）执行。**先启动 Docker Desktop**，确认 `docker info` 不报错。

```bash
# 1) 构建 4 个镜像（postgres 会在 pgvector 基础上装 PostGIS；pip 默认走清华源，pnpm 默认走 npmmirror）
docker compose -f infra/docker/docker-compose.yml build

# 2) 导出镜像（约 0.5~1 GB，压缩后更小；需几分钟）
docker save \
  st-risk/postgres:local \
  st-risk/python-backend:local \
  st-risk/node-backend:local \
  st-risk/frontend:local \
  | gzip > deploy-out/st-risk-images.tar.gz

# 3) 数据库种子（已生成 deploy-out/st_risk_seed.sql.gz：1 基站 / 10 机 / 1687 POI / 空域建筑 9468 栋 + 障碍圆 / 示例任务）
#    如果本地库数据有更新，用本机 .env 的 DATABASE_URL 重新导出：
#    pg_dump "$DATABASE_URL" --no-owner --no-privileges \
#      --exclude-table=public.dem --exclude-table=public.test -f deploy-out/st_risk_seed.sql
#    再删掉 PG18 特有的 \restrict / \unrestrict / SET transaction_timeout 三行并 gzip -kf。
ls -lh deploy-out/st-risk-images.tar.gz deploy-out/st_risk_seed.sql.gz
```

把产物和源码传上去（`<登录用户>` 阿里云 Ubuntu 通常是 `root`，`<服务器IP>` 换公网 IP）：

```bash
scp deploy-out/st-risk-images.tar.gz deploy-out/st_risk_seed.sql.gz <登录用户>@<服务器IP>:/root/

# 源码走 git（服务器能访问 GitHub 时）；访问不稳定就先本地打包再 scp：
#   tar czf deploy-out/st-risk-src.tar.gz --exclude=.git --exclude=node_modules --exclude=.venv --exclude=deploy-out --exclude=_verify .
#   scp deploy-out/st-risk-src.tar.gz <登录用户>@<服务器IP>:/root/
```

## 第 2 步：服务器初始化（SSH 登录后执行）

```bash
# 2.1 装 Docker + compose 插件 + git（Ubuntu 官方源）
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 git
sudo systemctl enable --now docker
docker --version && docker compose version   # 要能看到 compose v2.x
```

```bash
# 2.2 开 4G swap（2G 内存的保命配置，必须做）
sudo fallocate -l 4G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h    # 应看到 Swap: 4.0Gi
```

```bash
# 2.3 Docker 日志限制（40G 盘防日志撑爆）
sudo tee /etc/docker/daemon.json >/dev/null <<'EOF'
{ "log-driver": "json-file", "log-opts": { "max-size": "20m", "max-file": "3" } }
EOF
sudo systemctl restart docker
```

```bash
# 2.4 导入镜像（不用 build，也不会去 Docker Hub 拉基础镜像）
gunzip -c /root/st-risk-images.tar.gz | sudo docker load
sudo docker images | grep st-risk   # 应看到 4 个 :local 镜像
```

```bash
# 2.5 拉代码 + 配置 .env
git clone -b develop https://github.com/909347194/ST-Risk-For-UAV.git /root/st-risk
# （若用源码包：mkdir -p /root/st-risk && tar xzf /root/st-risk-src.tar.gz -C /root/st-risk）
cd /root/st-risk
cp .env.example .env
vim .env
#   必须填写：DEEPSEEK_API_KEY=sk-xxxx
#   其余保持模板默认即可（compose 会用容器内地址覆盖 DATABASE_URL / PYTHON_BACKEND_URL）
```

> 说明：`docker-compose.yml` 里 `postgres`/`python`/`node` 三个服务带 `env_file: ../../.env`，所以仓库根必须有 `.env`。
> 数据库口令仍是模板里的 `postgres/postgres`，仅本机回环暴露；演示够用，长期用建议改。

## 第 3 步：初始化数据库并启动

```bash
cd /root/st-risk/infra/docker

# 3.1 先只起数据库（首次启动会执行 infra/db/init.sql 建 postgis / vector 扩展）
sudo docker compose up -d postgres
sudo docker compose ps          # 等 postgres 变成 healthy
sudo docker compose logs --tail=20 postgres

# 3.2 灌入种子数据（约 20MB SQL；ON_ERROR_STOP=1 有错立即停）
gunzip -c /root/st_risk_seed.sql.gz \
  | sudo docker compose exec -T postgres psql -U postgres -d st_risk -v ON_ERROR_STOP=1 > /tmp/restore.log 2>&1
echo "restore exit=$?"; tail -5 /tmp/restore.log
#   正常结尾是若干 "COPY n" / "ALTER TABLE" / "setval"，没有 ERROR。

# 3.3 核对数据
sudo docker compose exec -T postgres psql -U postgres -d st_risk -c \
  "select (select count(*) from uavs) uavs, (select count(*) from bases) bases, (select count(*) from pois) pois, (select count(*) from airspace_obstacles) obstacles;"
#   期望：10 / 1 / 1687 / 9468

# 3.4 启动其余 4 个服务（镜像已 load，直接起容器；绝不加 --build）
sudo docker compose up -d
sudo docker compose ps
```

## 第 4 步：阿里云控制台放行 8080 + 验收

1. 阿里云 ECS 控制台 → 安全组 → 配置规则 → 入方向 → 手动添加：
   - 协议 TCP，端口范围 `8080/8080`，授权对象 `0.0.0.0/0`（或只填你的出口 IP 更安全）。
   - **不要**放行 5432 / 8000 / 3000。
   - 若系统里启用了 ufw：`sudo ufw allow 8080/tcp`。
2. 服务器上自测：

```bash
curl -I http://127.0.0.1:8080/                       # HTTP/1.1 200 OK
curl -s http://127.0.0.1:8080/api/v1/__space/list    # {"spaces":[]}
curl -s http://127.0.0.1:8080/api/v1/airspace/models | head -c 300   # 返回空数组或模型 JSON 即 Node 已通
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/worlds/lhasa_chengguan/region.geojson  # 200
```

3. 浏览器打开 `http://<服务器公网IP>:8080`：
   - 进入工作台应能加载地图底图与拉萨建筑/运营区；
   - 输入「派两架无人机去大昭寺和八廓街巡检」，能走自然语言 → 分配 → 航线规划（需 `.env` 里 DeepSeek Key 有效）；
   - 新建/切换/删除对话工程正常（验证 `/__space` 落盘）。

## 第 5 步：日常运维与更新

```bash
cd /root/st-risk/infra/docker

sudo docker compose ps                 # 状态
sudo docker compose logs -f --tail=100 node-backend python-backend frontend postgres
sudo docker stats --no-stream          # 内存占用（2G 机器重点看）
df -h / && sudo docker system df       # 磁盘（40G 满前清无标签镜像/缓存）

# 重启某服务
sudo docker compose restart node-backend

# 备份数据库
sudo docker compose exec -T postgres pg_dump -U postgres st_risk | gzip > /root/backup-$(date +%F).sql.gz

# 更新代码/镜像（本地重新 build + save 上传后）
gunzip -c /root/st-risk-images.tar.gz | sudo docker load
cd /root/st-risk && git pull
cd infra/docker && sudo docker compose up -d --force-recreate
```

## 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| `docker compose up` 报 `no such image` 或想去 build | 服务器上始终用 `up -d`，不要加 `--build`；确认第 2.4 步 4 个 `st-risk/*:local` 镜像都 load 成功 |
| 容器反复重启 / 被 Killed（退出码 137） | 2G 内存不足：`free -h` 确认 4G swap 生效；避免同时操作多个规划；别在服务器上 build |
| 页面能开但接口 502 | `sudo docker compose logs node-backend python-backend` 看启动错误；常见是 `.env` 缺失（`env_file` 找不到）或 `DEEPSEEK_API_KEY` 没配 |
| 对话/自然语言解析报鉴权错误 | 服务器 `.env` 的 `DEEPSEEK_API_KEY` 未填或无效；改完 `docker compose up -d` 重建 node 容器 |
| 地图空白、`/worlds/...` 404 | 本地构建时 `apps/server/python-fastapi-backend/data/worlds/lhasa_chengguan/{region.geojson,building/buildings.geojson}` 缺失；补齐后重 build frontend 镜像 |
| 对话工程新建报错 / 刷新丢失 | 确认 `nginx.conf` 有 `/__space/` 代理、`node-backend` 挂了 `spaces:/app/spaces` 卷；`docker compose logs node-backend` 看 404 |
| 恢复 SQL 报 `postgis_raster` 不存在 | 检查 `Dockerfile.postgres` 是否成功装了 `postgresql-16-postgis-3`，重新 build/load postgres 镜像并重建 pgdata 卷（会清库） |
| 80/443 被运营商拦截 | 目前用 8080 非标准端口 + IP 直连，无需备案；将来绑域名走 80/443 再办 ICP 备案 |

## 本次为部署做的仓库修复（已提交）

- `infra/docker/Dockerfile.postgres`：新增 PostGIS + pgvector 同镜像（原 `pgvector/pgvector:pg16` 缺 PostGIS，`init.sql` 与 alembic 会失败）。
- `infra/docker/docker-compose.yml`：修复 `init.sql` 挂载路径（`./db` → `../db`）；数据库/Python/Node 端口只绑 `127.0.0.1`；前端改映射 `8080:80`；补齐 `.env` 注入、`UAV_REPOSITORY_BACKEND=db`、`spaces` 卷、`restart: unless-stopped`、固定镜像名。
- `infra/nginx/nginx.conf`：新增 `/__space/` 代理；API 长超时（300s/360s）与 SSE 关闭缓冲。
- Node：新增 `modules/space` 生产落盘接口（替代只在 Vite dev 生效的 `/__space` 中间件），请求体上限放宽到 16MB。
- `infra/docker/Dockerfile.frontend`：构建时复制 `data/worlds`（否则 dist 里没有地图需要的建筑/运营区）；固化 pnpm 10.33 + npmmirror。
- `infra/docker/Dockerfile.node`：固化 pnpm 10.33 + npmmirror。
- `.dockerignore`：构建上下文排除 `.venv`/`node_modules`/`.env` 等；`.gitignore`：入库 `wheels/` 与拉萨世界数据。
- `apps/server/python-fastapi-backend/wheels`：算法 wheel 入库（之前被忽略，服务器构建会缺包）。
