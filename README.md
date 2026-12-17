# Cloudflare 優選 IP 自動更新（cf2dns GitHub Actions 版）

把 Cloudflare 優選 IP 自動更新到 DNSPod 解析：GitHub Actions 每 15 分鐘執行 `cf2dns.py`（基於 gacjie/cf2dns v1.15），從優選源取得各線路的優選 IP，寫入你網域的 A / AAAA 解析記錄，讓不同運營商的訪客連到對其線路更快的 Cloudflare 節點。

## 快速開始

1. Fork 或克隆本倉庫到你的 GitHub 帳號下（Fork 後需在 Actions 頁面啟用 workflows）。
2. 確認你的網域已託管在 DNSPod（NS 已切到 DNSPod），並在 DNSPod 控制台取得 API 密鑰（SecretId / SecretKey）。
3. 在倉庫 **Settings → Secrets and variables → Actions** 中，點 **New repository secret**，新增下面兩個 Secret，值均為 JSON 字串。
4. 到 Actions 頁面手動跑一次驗證（見「手動運行」），之後每 15 分鐘自動執行。

> 所有密鑰只放在 GitHub Secrets 裡，不要寫進倉庫任何檔案。

## CF2DNS_CONFIG

解析與優選的整體設定，範例（請把佔位符換成你自己的值）：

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

| 欄位 | 說明 |
| --- | --- |
| `dns_server` | 解析商：`1` = DNSPod（騰訊雲）、`2` = 阿里雲、`3` = 華為雲、`4` = 青雲 |
| `secretid` | 解析商密鑰 Id（阿里雲為 AccessKeyId、華為雲為 AK、青雲為 AccessKey） |
| `secretkey` | 解析商密鑰 Key（阿里雲為 AccessKeySecret、華為雲為 SK、青雲為 SecretKey） |
| `data_server` | 優選源：`1` = WeTest.vip（Cloudflare）、`2` = HostMonit（Cloudflare）、`5` = WeTest.vip（CloudFront） |
| `key` | 優選源授權碼（依優選源要求填寫） |
| `ipv4` / `ipv6` | 是否更新 IPv4（A 記錄）/ IPv6（AAAA 記錄）：`"on"` 或 `"off"`；兩者都開會雙倍消耗優選源積分 |
| `affect_num` | 每條線路寫入的記錄數（DNSPod 免費版建議 ≤ 2） |
| `ttl` | 解析 TTL（秒），預設 `600` |

使用阿里雲 / 華為雲時還需在 JSON 中加區域欄位：阿里雲 `region_ali`（如 `cn-hangzhou`）、華為雲 `region_hw`（如 `cn-east-3`）。

## CF2DNS_DOMAINS

要更新的網域清單，格式為「主網域 → 子網域 → 線路碼清單」：

```json
{
  "example.com": {
    "@": ["CM", "CU", "CT"],
    "www": ["CM", "CU", "CT"]
  }
}
```

`@` 表示主網域本身。每條線路會按 `affect_num` 寫入對應數量的優選 IP 記錄。

### 線路碼

| 線路碼 | 線路 |
| --- | --- |
| `CM` | 移動 |
| `CU` | 聯通 |
| `CT` | 電信 |
| `AB` | 境外 |
| `DEF` | 默認 |

腳本會把線路碼映射成 DNSPod 要求的中文線路名（移動 / 聯通 / 電信 / 境外 / 默認）再寫入。

## 運行方式

- 自動：`.github/workflows/optimize.yml` 以 cron `*/15 * * * *` 每 15 分鐘執行一次，單次超時 5 分鐘，並以 concurrency 鎖避免多次運行互相覆蓋。
- 手動：在倉庫 **Actions** 頁面左側選擇 **Preferred IP**，點右上角 **Run workflow**，分支選 `main` 後確認執行。

## 查看日誌

在 **Actions** 頁面點開任意一次運行，進入 `optimize` job，展開 **Run cf2dns** 步驟即可看到輸出。成功時每條記錄一行，例如：

```text
CREATE DNS SUCCESS: TYPE: A SUBDOMAIN: @ RECORDLINE: 移动 VALUE: 203.0.113.1
CHANGE DNS SUCCESS: TYPE: AAAA SUBDOMAIN: @ RECORDLINE: 电信 VALUE: 2001:db8::1
```

注意：腳本在部分記錄寫入失敗時仍可能以 0 結束、workflow 顯示綠色，請以日誌中是否有 `ERROR` 行為準，不要只看狀態顏色。

## 常見問題

- **DomainNotExists**：DNSPod 查不到該網域。通常是網域 NS 尚未切到 DNSPod、剛切換還未生效，或密鑰所屬帳號下沒有這個網域。先確認 NS 已指向 DNSPod 並等待生效，再核對密鑰帳號。
- **RecordLineInvalid（记录线路不正确）**：傳給 DNSPod 的線路名不正確。DNSPod 要求中文線路名（移動 / 聯通 / 電信 / 境外 / 默認），不能直接傳 `CM` / `CU` / `CT` 等線路碼；本倉庫腳本已做映射，若你自行修改腳本，請確保 create / change 記錄時傳的是映射後的線路名。
- **沒有可用配置 / 配置缺失**：檢查 Secrets 名稱是否為 `CF2DNS_CONFIG` 與 `CF2DNS_DOMAINS`，且值是合法的單行或多行 JSON 字串（不要加多餘的引號或註解）。
- **Fork 後沒有自動運行**：Fork 的倉庫預設停用 Actions，需先到 Actions 頁面啟用 workflows；定時任務只在預設分支上運行。
