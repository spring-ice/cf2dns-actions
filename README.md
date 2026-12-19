# Cloudflare 优选 IP 自动更新（cf2dns GitHub Actions 版）

简体中文 | [English](README.en.md)

把 Cloudflare 优选 IP 自动更新到 DNSPod 解析：GitHub Actions 每 15 分钟执行 `cf2dns.py`（基于 gacjie/cf2dns v1.15），从优选源取得各线路的优选 IP，写入你域名的 A / AAAA 解析记录，让不同运营商的访客连到对其线路更快的 Cloudflare 节点。

## 快速开始

1. Fork 或克隆本仓库到你的 GitHub 账号下（Fork 后需在 Actions 页面启用 workflows）。
2. 确认你的域名已托管在 DNSPod（NS 已切到 DNSPod），并在 DNSPod 控制台取得 API 密钥（SecretId / SecretKey）。
3. 在仓库 **Settings → Secrets and variables → Actions** 中，点 **New repository secret**，新增下面两个 Secret，值均为 JSON 字符串。
4. 到 Actions 页面手动跑一次验证（见「运行方式」），之后每 15 分钟自动执行。

> 所有密钥只放在 GitHub Secrets 里，不要写进仓库任何文件。

## CF2DNS_CONFIG

解析与优选的整体设置，示例（请把占位符换成你自己的值）：

```json
{
  "dns_server": 1,
  "secretid": "YOUR_SECRET_ID",
  "secretkey": "YOUR_SECRET_KEY",
  "data_server": 1,
  "key": "YOUR_KEY",
  "ipv4": "on",
  "ipv6": "on",
  "affect_num": 2,
  "ttl": 600
}
```

| 字段 | 说明 |
| --- | --- |
| `dns_server` | 解析商：`1` = DNSPod（腾讯云）、`2` = 阿里云、`3` = 华为云、`4` = 青云 |
| `secretid` | 解析商密钥 Id（阿里云为 AccessKeyId、华为云为 AK、青云为 AccessKey） |
| `secretkey` | 解析商密钥 Key（阿里云为 AccessKeySecret、华为云为 SK、青云为 SecretKey） |
| `data_server` | 优选源：`1` = WeTest.vip（Cloudflare）、`2` = HostMonit（Cloudflare）、`5` = WeTest.vip（CloudFront） |
| `key` | 优选源授权码（依优选源要求填写） |
| `ipv4` / `ipv6` | 是否更新 IPv4（A 记录）/ IPv6（AAAA 记录）：`"on"` 或 `"off"`；两者都开会双倍消耗优选源积分 |
| `affect_num` | 每条线路写入的记录数（DNSPod 免费版建议 ≤ 2） |
| `ttl` | 解析 TTL（秒），默认 `600` |
| `cn_cname` | 选填。境内优选 CNAME 目标（公共优选域名，如 `xxx.example.net`）。设了之后每个子域自动确保一条「境内」CNAME 指向它，兜底非三网国内运营商（广电 / 教育网 / 长城宽带等）；三网线路优先级更高，不受影响 |
| `origin_cname` | 选填。回退源 CNAME 目标（如 `origin.example.net`）。设了之后每个子域自动确保一条「搜索引擎」CNAME 指向它，防公共优选 CNAME 劫持蜘蛛；线路清单写了 `AB` / `DEF` 时，境外 / 默认也改为 CNAME 指向它 |

`cn_cname` / `origin_cname` 不是密钥，也可以不写进 Secret，改放在仓库 **Settings → Secrets and variables → Actions → Variables** 里，变量名 `CF2DNS_CN_CNAME` / `CF2DNS_ORIGIN_CNAME`，workflow 会自动传入并覆盖 JSON 里的同名字段。

使用阿里云 / 华为云时还需在 JSON 中加区域字段：阿里云 `region_ali`（如 `cn-hangzhou`）、华为云 `region_hw`（如 `cn-east-3`）。

## CF2DNS_DOMAINS

要更新的域名清单，格式为「主域名 → 子域名 → 线路码清单」：

```json
{
  "example.com": {
    "@": ["CM", "CU", "CT"],
    "www": ["CM", "CU", "CT"]
  }
}
```

`@` 表示主域名本身。每条线路会按 `affect_num` 写入对应数量的优选 IP 记录。

### 线路码

| 线路码 | 线路 |
| --- | --- |
| `CM` | 移动 |
| `CU` | 联通 |
| `CT` | 电信 |
| `CN` | 境内 |
| `SE` | 搜索引擎 |
| `AB` | 境外 |
| `DEF` | 默认 |

脚本会把线路码映射成 DNSPod 要求的中文线路名（移动 / 联通 / 电信 / 境内 / 搜索引擎 / 境外 / 默认）再写入。

分线路完整打法（Cloudflare for SaaS 接入时推荐）：三网 `CM/CU/CT` 写优选 IP；设 `cn_cname` 让境内线路 CNAME 到公共优选域名兜底其他国内运营商；设 `origin_cname` 让搜索引擎线路 CNAME 回回退源防劫持，境外 / 默认同理回源。`CN` 不设 `cn_cname` 时写 A/AAAA 优选 IP（取三网合并池）；`SE` 必须配合 `origin_cname`。境内 / 搜索引擎线路目前支持 DNSPod 与阿里云解析，华为云 / 青云暂不支持（会跳过并打日志）。

## 运行方式

- 自动：`.github/workflows/optimize.yml` 以 cron `7,22,37,52 * * * *` 每 15 分钟错峰执行一次（避开整点等最挤的分钟，减少 GitHub 定时任务被延迟或丢弃；GitHub 的 schedule 本身不保证准时），单次超时 5 分钟，并以 concurrency 锁避免多次运行互相覆盖。
- 手动：在仓库 **Actions** 页面左侧选择 **Preferred IP**，点右上角 **Run workflow**，分支选 `main` 后确认执行。

## 查看日志

在 **Actions** 页面点开任意一次运行，进入 `optimize` job，展开 **Run cf2dns** 步骤即可看到输出。成功时每条记录一行，例如：

```text
CREATE DNS SUCCESS: TYPE: A SUBDOMAIN: @ RECORDLINE: 移动 VALUE: 203.0.113.1
CHANGE DNS SUCCESS: TYPE: AAAA SUBDOMAIN: @ RECORDLINE: 电信 VALUE: 2001:db8::1
```

注意：脚本在部分记录写入失败时仍可能以 0 结束、workflow 显示绿色，请以日志中是否有 `ERROR` 行为准，不要只看状态颜色。

## 常见问题

- **DomainNotExists**：DNSPod 查不到该域名。通常是域名 NS 尚未切到 DNSPod、刚切换还未生效，或密钥所属账号下没有这个域名。先确认 NS 已指向 DNSPod 并等待生效，再核对密钥账号。
- **RecordLineInvalid（记录线路不正确）**：传给 DNSPod 的线路名不正确。DNSPod 要求中文线路名（移动 / 联通 / 电信 / 境内 / 搜索引擎 / 境外 / 默认），不能直接传 `CM` / `CU` / `CT` 等线路码；本仓库脚本已做映射，若你自行修改脚本，请确保 create / change 记录时传的是映射后的线路名。
- **没有可用配置 / 配置缺失**：检查 Secrets 名称是否为 `CF2DNS_CONFIG` 与 `CF2DNS_DOMAINS`，且值是合法的 JSON 字符串（不要加多余的引号或注释）。
- **Fork 后没有自动运行**：Fork 的仓库默认停用 Actions，需先到 Actions 页面启用 workflows；定时任务只在默认分支上运行。
