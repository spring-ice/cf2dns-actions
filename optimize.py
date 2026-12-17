#!/usr/bin/env python3
"""Cloudflare preferred-IP picker -> DNSPod updater.
Tests candidate Cloudflare IPs, picks the fastest, updates DNSPod A record.
Credentials from env: DNSPOD_SECRET_ID, DNSPOD_SECRET_KEY.
"""
import os, socket, time, json, hashlib, hmac, urllib.request

DOMAIN = os.environ.get("DOMAIN", "springice.cc")
SUB = os.environ.get("SUB_DOMAIN", "@")
CANDIDATES = [
    "104.16.0.1","104.16.1.1","104.17.0.1","104.18.0.1","104.19.0.1",
    "104.20.0.1","104.21.0.1","104.22.0.1","104.24.0.1","104.25.0.1",
    "104.26.0.1","104.27.0.1","104.28.0.1","104.31.0.1","172.64.0.1",
    "172.65.0.1","172.66.0.1","172.67.0.1","162.159.0.1","162.159.1.1",
]

def latency(ip):
    try:
        t0 = time.time()
        with socket.create_connection((ip, 443), timeout=4):
            return (time.time() - t0) * 1000
    except Exception:
        return None

def pick_best():
    ok = sorted((ms, ip) for ip in CANDIDATES if (ms := latency(ip)))
    for ms, ip in ok[:5]:
        print(f"{ip}  {ms:.0f}ms")
    return ok[0][1] if ok else None

def dnspod(action, params):
    sid, skey = os.environ["DNSPOD_SECRET_ID"], os.environ["DNSPOD_SECRET_KEY"]
    ts = int(time.time())
    payload = json.dumps(params)
    canonical = f"POST\n/\n\ncontent-type:application/json\nhost:dnspod.tencentcloudapi.com\n\ncontent-type;host\n{hashlib.sha256(payload.encode()).hexdigest()}"
    scope = f"{time.strftime('%Y-%m-%d', time.gmtime(ts))}/dnspod/tc3_request"
    sts = f"TC3-HMAC-SHA256\n{ts}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    def sign(k, m): return hmac.new(k, m.encode(), hashlib.sha256).digest()
    k = sign(sign(sign(("TC3" + skey).encode(), scope.split("/")[0]), "dnspod"), "tc3_request")
    sig = hmac.new(k, sts.encode(), hashlib.sha256).hexdigest()
    req = urllib.request.Request("https://dnspod.tencentcloudapi.com", data=payload.encode(), headers={
        "Content-Type": "application/json", "X-TC-Action": action, "X-TC-Version": "2021-03-23",
        "X-TC-Timestamp": str(ts),
        "Authorization": f"TC3-HMAC-SHA256 Credential={sid}/{scope}, SignedHeaders=content-type;host, Signature={sig}",
    })
    return json.loads(urllib.request.urlopen(req, timeout=15).read())

def update_record(ip):
    lst = dnspod("DescribeRecordList", {"Domain": DOMAIN, "Subdomain": SUB, "RecordType": "A"})
    records = lst["Response"].get("RecordList", [])
    if records:
        dnspod("ModifyRecord", {"Domain": DOMAIN, "RecordId": records[0]["RecordId"], "SubDomain": SUB,
                                "RecordType": "A", "RecordLine": "默认", "Value": ip, "TTL": 600})
        print(f"updated {SUB}.{DOMAIN} -> {ip}")
    else:
        dnspod("CreateRecord", {"Domain": DOMAIN, "SubDomain": SUB, "RecordType": "A",
                                "RecordLine": "默认", "Value": ip, "TTL": 600})
        print(f"created {SUB}.{DOMAIN} -> {ip}")

if __name__ == "__main__":
    best = pick_best()
    if not best:
        raise SystemExit("no reachable candidate IP")
    print("best:", best)
    if os.environ.get("DNSPOD_SECRET_ID"):
        update_record(best)
    else:
        print("DNSPOD secrets not set, dry run only")
