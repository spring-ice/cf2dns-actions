# Cloudflare Preferred IP Auto-Update (cf2dns, GitHub Actions Edition)

[简体中文](README.md) | English

Automatically update Cloudflare preferred IPs in your DNSPod records: GitHub Actions runs `cf2dns.py` (based on gacjie/cf2dns v1.15) every 15 minutes, fetches preferred IPs for each carrier line from a preferred-IP source, and writes them into your domain's A / AAAA records, so visitors on different carriers connect to a faster Cloudflare node for their line.

## Quick Start

1. Fork or clone this repository to your GitHub account (after forking, enable workflows on the Actions tab).
2. Make sure your domain is hosted on DNSPod (its NS records point to DNSPod), and get an API key pair (SecretId / SecretKey) from the DNSPod console.
3. In the repository, go to **Settings → Secrets and variables → Actions**, click **New repository secret**, and add the two secrets below. Both values are JSON strings.
4. Run the workflow once manually from the Actions tab to verify (see "How It Runs"), then it runs automatically every 15 minutes.

> Keep all keys in GitHub Secrets only. Never commit them to any file in the repository.

## CF2DNS_CONFIG

Overall DNS and preferred-IP settings. Example (replace the placeholders with your own values):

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

| Field | Description |
| --- | --- |
| `dns_server` | DNS provider: `1` = DNSPod (Tencent Cloud), `2` = Alibaba Cloud, `3` = Huawei Cloud, `4` = QingCloud |
| `secretid` | DNS provider key ID (Alibaba Cloud: AccessKeyId, Huawei Cloud: AK, QingCloud: AccessKey) |
| `secretkey` | DNS provider key secret (Alibaba Cloud: AccessKeySecret, Huawei Cloud: SK, QingCloud: SecretKey) |
| `data_server` | Preferred-IP source: `1` = WeTest.vip (Cloudflare), `2` = HostMonit (Cloudflare), `5` = WeTest.vip (CloudFront) |
| `key` | Preferred-IP source license key (as required by the source) |
| `ipv4` / `ipv6` | Whether to update IPv4 (A records) / IPv6 (AAAA records): `"on"` or `"off"`. Enabling both doubles preferred-IP source credit usage |
| `affect_num` | Number of records written per line (≤ 2 recommended on the DNSPod free plan) |
| `ttl` | DNS TTL in seconds, default `600` |

For Alibaba Cloud / Huawei Cloud, also add a region field to the JSON: `region_ali` for Alibaba Cloud (e.g. `cn-hangzhou`), `region_hw` for Huawei Cloud (e.g. `cn-east-3`).

## CF2DNS_DOMAINS

The domains to update, in the form "apex domain → subdomain → list of line codes":

```json
{
  "example.com": {
    "@": ["CM", "CU", "CT"],
    "www": ["CM", "CU", "CT"]
  }
}
```

`@` is the apex domain itself. For each line, `affect_num` preferred-IP records are written.

### Line Codes

| Code | Line |
| --- | --- |
| `CM` | China Mobile (移动) |
| `CU` | China Unicom (联通) |
| `CT` | China Telecom (电信) |
| `AB` | Overseas (境外) |
| `DEF` | Default (默认) |

The script maps line codes to the Chinese line names DNSPod requires (移动 / 联通 / 电信 / 境外 / 默认) before writing records.

## How It Runs

- Scheduled: `.github/workflows/optimize.yml` runs every 15 minutes via cron `*/15 * * * *`, with a 5-minute timeout and a concurrency lock so overlapping runs cannot overwrite each other.
- Manual: on the repository **Actions** tab, select **Preferred IP** on the left, click **Run workflow** in the top right, choose the `main` branch, and confirm.

## Viewing Logs

On the **Actions** tab, open any run, enter the `optimize` job, and expand the **Run cf2dns** step. Each successful record prints one line, for example:

```text
CREATE DNS SUCCESS: TYPE: A SUBDOMAIN: @ RECORDLINE: 移动 VALUE: 203.0.113.1
CHANGE DNS SUCCESS: TYPE: AAAA SUBDOMAIN: @ RECORDLINE: 电信 VALUE: 2001:db8::1
```

Note: the script may still exit with code 0 (green workflow) even if some records fail to write. Check the log for `ERROR` lines instead of relying on the status color alone.

## FAQ

- **DomainNotExists**: DNSPod cannot find the domain. Usually the domain's NS records do not point to DNSPod yet, a recent NS change has not propagated, or the domain is not under the account the API key belongs to. Confirm the NS records point to DNSPod, wait for propagation, and verify the key's account.
- **RecordLineInvalid**: the line name sent to DNSPod is invalid. DNSPod requires Chinese line names (移动 / 联通 / 电信 / 境外 / 默认); line codes such as `CM` / `CU` / `CT` cannot be sent directly. This repository's script already maps them; if you modify the script, make sure create / change record calls pass the mapped line name.
- **No usable configuration / missing config**: check that the secrets are named exactly `CF2DNS_CONFIG` and `CF2DNS_DOMAINS`, and that each value is a valid JSON string (no extra quotes or comments).
- **Nothing runs after forking**: Actions are disabled by default in forks. Enable workflows on the Actions tab first; scheduled runs only trigger on the default branch.
