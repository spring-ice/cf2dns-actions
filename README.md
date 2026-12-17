# springice-optimize

`springice.cc` 優選 IP 自動更新：由 GitHub Actions 每 15 分鐘執行 `cf2dns.py`（GitHub Actions 版，基於 gacjie/cf2dns v1.15），把優選 IP 寫入 DNSPod 解析。

## 設定 Secrets

在倉庫 **Settings → Secrets and variables → Actions** 中新增以下 Repository secrets，值均為 JSON 字串：

- `CF2DNS_CONFIG`：解析設定（DNSPod 密鑰、線路、TTL 等），欄位說明見 `cf2dns.py` 頭部註解。
- `CF2DNS_DOMAINS`：網域清單，例如 `{"springice.cc": {"@": ["CM", "CU", "CT"]}}`。

## 執行方式

- 自動：`.github/workflows/optimize.yml` 以 cron `*/15 * * * *` 每 15 分鐘執行一次。
- 手動：在 Actions 頁面選擇 **Preferred IP**，點 **Run workflow** 立即執行。

## 分工

- 青龍原版繼續管理 `webssh.dev`。
- 本倉庫只管理 `springice.cc`，請勿把 `webssh.dev` 加入本倉庫的 `CF2DNS_DOMAINS`，避免兩邊互相覆蓋解析。
