#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# cf2dns 青龙面板单文件版（基于官方 gacjie/cf2dns v1.15）
#
# 用法：
#   1. 青龙 → 脚本管理 → 新建 cf2dns_ql.py，本文件内容整份粘贴保存
#   2. 青龙 → 环境变量 → 新建（值为 JSON 字符串）：
#        CF2DNS_CONFIG   解析配置，字段见下
#        CF2DNS_DOMAINS  域名清单 {"example.com": {"@": ["CM", "CU", "CT"]}}
#        CF2DNS_PROVIDER 选填，自定义优选接口清单
#   3. 青龙 → 定时任务：命令 task cf2dns_ql.py，规则 */15 * * * *
#
# CF2DNS_CONFIG 字段：
#   dns_server   解析商：1 DNSPod / 2 阿里云 / 3 华为云 / 4 青云
#   secretid     密钥 Id（阿里=AccessKeyId，华为=AK，青云=AccessKey）
#   secretkey    密钥 Key
#   region_ali   阿里云地域，如 cn-hongkong（dns_server=2 时填）
#   region_hw    华为云地域，如 cn-east-3（dns_server=3 时填）
#   data_server  优选接口：1 WeTest CF / 2 HostMonit CF / 5 WeTest CloudFront
#   key          优选授权码，免费码 o1zrmHAF
#   ipv4/ipv6    "on"/"off"，都开会双倍消耗积分
#   affect_num   每线路记录数，DNSPod 免费版 ≤ 2
#   ttl          TTL 秒，默认 600
#
# 线路码：CM 移动 / CU 联通 / CT 电信 / AB 境外 / DEF 默认
# 不设 CF2DNS_* 时回退脚本同目录 config.json / domains.json（可选 data_provider.json）
# 配置缺失或不是合法 JSON 时退非 0。全标准库实现，零第三方依赖。

import base64
import hashlib
import hmac
import json
import email.utils
import os
import random
import socket
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# ===========================================================================
# 日志
# ===========================================================================


class PrintLogger:
    """stdout 日志，只实现引擎用到的 info / error。"""

    def info(self, message):
        print(message)

    def error(self, message):
        print(message)


class RedactingLogger:
    """把敏感串换成 *** 再转发，只替换值、不吞行。"""

    MASK = '***'

    def __init__(self, target, values):
        self.target = target
        # 长串先替换：先换短的会把 a.example.com 削成 a.***
        self.values = sorted({str(v) for v in values if v}, key=len, reverse=True)

    def scrub(self, message):
        text = str(message)
        for value in self.values:
            text = text.replace(value, self.MASK)
        return text

    def info(self, message):
        self.target.info(self.scrub(message))

    def error(self, message):
        self.target.error(self.scrub(message))


# ===========================================================================
# HTTP 公共件与响应封装
# ===========================================================================


def make_line_map(pairs):
    """中文名 ↔ 厂商线路名 双向映射。"""
    mapping = {}
    for cn, vendor in pairs.items():
        mapping[cn] = vendor
        mapping[vendor] = cn
    return mapping


def ok(data=None, message='success'):
    """成功响应，与引擎期望格式一致。"""
    return {'code': 0, 'message': message, 'data': data}


def err(message):
    """失败响应。"""
    return {'code': -1, 'message': str(message)}


def records_response(records):
    """get_record 成功响应。"""
    return {'code': 0, 'message': 'success', 'data': {'records': records}}


def records_error(message):
    """get_record 失败响应。records 必须为空列表：引擎对非 DNSPod 解析商不校验 code。"""
    return {'code': -1, 'message': str(message), 'data': {'records': []}}


# urllib 只接受单一超时值，取较大者
DEFAULT_TIMEOUT = (5, 10)

def _timeout_value(timeout):
    if isinstance(timeout, (tuple, list)):
        return max(timeout)
    return timeout


def http_json(method, url, headers=None, body=None, timeout=DEFAULT_TIMEOUT):
    """发一个 JSON 请求，返回 (状态码, 解析后的 body)。

    HTTP 错误也读出 body 交给调用方解析；只有网络层失败才抛异常。
    """
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else body.encode('utf-8')

    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=_timeout_value(timeout)) as response:
            return response.getcode(), _decode(response.read())
    except urllib.error.HTTPError as e:
        try:
            payload = _decode(e.read())
        except Exception:
            payload = None
        return e.code, payload
    except (urllib.error.URLError, socket.timeout) as e:
        raise IOError('请求失败：{}'.format(e))


def _decode(raw):
    if not raw:
        return None
    text = raw.decode('utf-8', errors='replace')
    try:
        return json.loads(text)
    except Exception:
        return text


# ===========================================================================
# DNSPod（腾讯云）适配器 —— TC3-HMAC-SHA256 签名
# ===========================================================================

HOST = 'dnspod.tencentcloudapi.com'
SERVICE = 'dnspod'
VERSION = '2021-03-23'
TC3_ALGORITHM = 'TC3-HMAC-SHA256'
CONTENT_TYPE = 'application/json; charset=utf-8'

# 「该子域名下还没有任何记录」——不是错误，按空列表处理
EMPTY_RECORD_CODES = (
    'ResourceNotFound.NoDataOfRecord',
    'ResourceNotFound.NoDataOfSubDomain',
)


def _sha256hex(data):
    if not isinstance(data, bytes):
        data = data.encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def _hmac_sha256(key, message):
    if not isinstance(key, bytes):
        key = key.encode('utf-8')
    return hmac.new(key, message.encode('utf-8'), hashlib.sha256)


class QcloudApiV3:
    def __init__(self, SECRETID, SECRETKEY):
        self.SecretId = SECRETID
        self.secretKey = SECRETKEY

    def _authorization(self, action, payload, timestamp):
        """按 TC3-HMAC-SHA256 计算 Authorization 头。"""
        canonical_headers = 'content-type:{}\nhost:{}\nx-tc-action:{}\n'.format(
            CONTENT_TYPE, HOST, action.lower())
        signed_headers = 'content-type;host;x-tc-action'
        canonical_request = '\n'.join([
            'POST',
            '/',
            '',
            canonical_headers,
            signed_headers,
            _sha256hex(payload),
        ])

        # Date 必须取 UTC 且与 X-TC-Timestamp 同源
        date = datetime.fromtimestamp(timestamp, timezone.utc).strftime('%Y-%m-%d')
        credential_scope = '{}/{}/tc3_request'.format(date, SERVICE)
        string_to_sign = '\n'.join([
            TC3_ALGORITHM,
            str(timestamp),
            credential_scope,
            _sha256hex(canonical_request),
        ])

        secret_date = _hmac_sha256('TC3' + self.secretKey, date).digest()
        secret_service = _hmac_sha256(secret_date, SERVICE).digest()
        secret_signing = _hmac_sha256(secret_service, 'tc3_request').digest()
        signature = _hmac_sha256(secret_signing, string_to_sign).hexdigest()

        return '{} Credential={}/{}, SignedHeaders={}, Signature={}'.format(
            TC3_ALGORITHM, self.SecretId, credential_scope, signed_headers, signature)

    def _request(self, action, params):
        """调一次 DNSPod 接口：成功 (Response, None)，报错 (None, {'Code','Message'})。"""
        payload = json.dumps(params)
        timestamp = int(time.time())
        headers = {
            'Authorization': self._authorization(action, payload, timestamp),
            'Content-Type': CONTENT_TYPE,
            'Host': HOST,
            'X-TC-Action': action,
            'X-TC-Version': VERSION,
            'X-TC-Timestamp': str(timestamp),
        }
        _, body = http_json('POST', 'https://' + HOST, headers=headers, body=payload)
        if not isinstance(body, dict):
            return None, {'Code': 'InvalidResponse', 'Message': '接口返回无法解析: {}'.format(body)}
        # API 3.0 返回体统一包一层 Response
        response = body.get('Response', body)
        if 'Error' in response:
            return None, response['Error']
        return response, None

    @staticmethod
    def _ok_response(resp):
        """成功 Response 统一包成 {code: 0, message: 'None'} 并保留原始字段。"""
        resp = dict(resp or {})
        resp['code'] = 0
        resp['message'] = 'None'
        return resp

    def del_record(self, domain: str, record_id: int):
        resp, error = self._request('DeleteRecord', {
            'Domain': domain,
            'RecordId': record_id,
        })
        if error:
            return {'code': -1, 'message': '{}: {}'.format(error.get('Code'), error.get('Message'))}
        return self._ok_response(resp)

    def get_record(self, domain: str, length: int, sub_domain: str, record_type: str):
        def format_record(record: dict):
            new_record = {}
            record['id'] = record['RecordId']
            for key in record:
                new_record[key.lower()] = record[key]
            return new_record

        resp, error = self._request('DescribeRecordList', {
            'Domain': domain,
            'Subdomain': sub_domain,
            'RecordType': record_type,
            'Limit': length,
        })
        if error:
            # 只有「没有记录」才当空列表；鉴权失败必须如实上报，否则会重复创建记录
            if error.get('Code') not in EMPTY_RECORD_CODES:
                return {
                    'code': -1,
                    'message': '{}: {}'.format(error.get('Code'), error.get('Message')),
                    'data': {'records': [], 'domain': {'grade': ''}},
                }
            records = []
        else:
            records = [format_record(record) for record in resp.get('RecordList', [])]
        return {
            'code': 0,
            'data': {
                'records': records,
                'domain': {'grade': self._grade(domain)},  # 形如 DP_Free
            },
        }

    def create_record(self, domain: str, sub_domain: str, value: int,
                      record_type: str = "A", line: str = "默认", ttl: int = 600):
        resp, error = self._request('CreateRecord', {
            'Domain': domain,
            'SubDomain': sub_domain,
            'RecordType': record_type,
            'RecordLine': line,
            'Value': value,
            'TTL': ttl,
        })
        if error:
            return {'code': -1, 'message': '{}: {}'.format(error.get('Code'), error.get('Message'))}
        return self._ok_response(resp)

    def change_record(self, domain: str, record_id: int, sub_domain: str, value: str,
                      record_type: str = "A", line: str = "默认", ttl: int = 600):
        resp, error = self._request('ModifyRecord', {
            'Domain': domain,
            'SubDomain': sub_domain,
            'RecordType': record_type,
            'RecordLine': line,
            'Value': value,
            'TTL': ttl,
            'RecordId': record_id,
        })
        if error:
            return {'code': -1, 'message': '{}: {}'.format(error.get('Code'), error.get('Message'))}
        return self._ok_response(resp)

    def get_domain(self, domain: str):
        resp, error = self._request('DescribeDomain', {'Domain': domain})
        if error:
            return {'code': -1, 'message': '{}: {}'.format(error.get('Code'), error.get('Message'))}
        return resp

    def _grade(self, domain: str):
        """取域名套餐等级，失败返回空串。引擎据此把免费版 affect_num 压到 2。"""
        try:
            resp = self.get_domain(domain)
            return resp.get('DomainInfo', {}).get('Grade', '') or ''
        except Exception:
            return ''


# ===========================================================================
# 阿里云解析适配器 —— RPC HMAC-SHA1（SignatureVersion 1.0）
# ===========================================================================

ALI_ENDPOINT = 'https://alidns.aliyuncs.com'
ALI_VERSION = '2015-01-09'
ALI_LINE_MAP = make_line_map({
    '默认': 'default',
    '电信': 'telecom',
    '联通': 'unicom',
    '移动': 'mobile',
    '境外': 'oversea',
})


def _percent_encode(value):
    """RFC3986 百分号编码。"""
    encoded = urllib.parse.quote(str(value), safe='')
    return encoded.replace('+', '%20').replace('*', '%2A').replace('%7E', '~')


def canonical_query_string(params):
    """按 key 字典序拼接已编码的 k=v，签名与最终 URL 共用。"""
    return '&'.join(
        '{}={}'.format(_percent_encode(key), _percent_encode(params[key]))
        for key in sorted(params)
    )


def ali_string_to_sign(method, query_string):
    """拼接待签名字符串。"""
    return '{}&%2F&{}'.format(method, _percent_encode(query_string))


def ali_sign(access_key_secret, string_to_sign):
    """HMAC-SHA1 + Base64 签名。"""
    digest = hmac.new(
        (access_key_secret + '&').encode('utf-8'),
        string_to_sign.encode('utf-8'),
        hashlib.sha1,
    ).digest()
    return base64.b64encode(digest).decode('utf-8')


class AliyunApi:
    def __init__(self, access_key_id, access_key_secret, region):
        self.access_key_id = access_key_id
        self.access_key_secret = access_key_secret
        self.region = region

    def _common_params(self, action):
        return {
            'Action': action,
            'Version': ALI_VERSION,
            'Format': 'JSON',
            'AccessKeyId': self.access_key_id,
            'SignatureMethod': 'HMAC-SHA1',
            'SignatureVersion': '1.0',
            'SignatureNonce': uuid.uuid4().hex,
            'Timestamp': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'RegionId': self.region,
        }

    def _request(self, action, params):
        """调一次 AliDNS 接口，返回 (body, 错误信息或 None)。"""
        query = self._common_params(action)
        for key, value in params.items():
            if value is not None:
                query[key] = value

        query_string = canonical_query_string(query)
        signature = ali_sign(self.access_key_secret, ali_string_to_sign('GET', query_string))
        url = '{}/?{}&Signature={}'.format(ALI_ENDPOINT, query_string, _percent_encode(signature))

        status, body = http_json('GET', url)
        if not isinstance(body, dict):
            return None, '接口返回无法解析: {}'.format(body)
        # 错误体形如 {"Code": "...", "Message": "..."}
        if status != 200 or 'Code' in body:
            return None, '{}: {}'.format(body.get('Code', status), body.get('Message', ''))
        return body, None

    def _mutate(self, action, params):
        """增删改三类接口的公共封装：调接口并把错误翻译成 {code: -1}。"""
        body, error = self._request(action, params)
        if error:
            return err(error)
        return ok(body)

    def del_record(self, domain, record):
        return self._mutate('DeleteDomainRecord', {'RecordId': record})

    def get_record(self, domain, length, sub_domain, record_type):
        """查记录并翻译成引擎期望的结构。"""
        body, error = self._request('DescribeDomainRecords', {
            'DomainName': domain,
            'PageSize': length,
            'RRKeyWord': sub_domain,
            'Type': record_type,
        })
        if error:
            return records_error(error)

        records = []
        for record in (body.get('DomainRecords') or {}).get('Record') or []:
            records.append({
                'id': record.get('RecordId'),
                'recordid': record.get('RecordId'),
                'line': ALI_LINE_MAP.get(record.get('Line'), record.get('Line')),
                'value': record.get('Value'),
                'type': record.get('Type'),
                'name': record.get('RR'),
                'ttl': record.get('TTL'),
            })
        return records_response(records)

    def create_record(self, domain, sub_domain, value, record_type='A', line='默认', ttl=600):
        return self._mutate('AddDomainRecord', {
            'DomainName': domain,
            'RR': sub_domain,
            'Type': record_type,
            'Value': value,
            'Line': ALI_LINE_MAP.get(line, line),
            'TTL': ttl,
        })

    def change_record(self, domain, record_id, sub_domain, value,
                      record_type='A', line='默认', ttl=600):
        return self._mutate('UpdateDomainRecord', {
            'RecordId': record_id,
            'RR': sub_domain,
            'Type': record_type,
            'Value': value,
            'Line': ALI_LINE_MAP.get(line, line),
            'TTL': ttl,
        })


# ===========================================================================
# 华为云解析适配器 —— SDK-HMAC-SHA256 签名
# 模型：每个 IP 一个 recordset；更新先直连改，失败删后建
# ===========================================================================

HW_ALGORITHM = 'SDK-HMAC-SHA256'

HW_LINE_MAP = make_line_map({
    '默认': 'default_view',
    '电信': 'Dianxin',
    '联通': 'Liantong',
    '移动': 'Yidong',
    '境外': 'Abroad',
})


class HuaWeiApi:
    def __init__(self, ACCESSID, SECRETKEY, REGION='cn-east-3'):
        self.AK = ACCESSID
        self.SK = SECRETKEY
        self.region = REGION
        self.endpoint = 'dns.{}.myhuaweicloud.com'.format(REGION)
        # zone_id 惰性求值：密钥错误不在构造期抛
        self._zone_id = None
        self._deleted_ids = set()

    def _sign(self, method, path, canonical_query, body, headers):
        """按 SDK-HMAC-SHA256 计算 Authorization 头。X-Sdk-Date 必须在 signed_headers 内。"""
        canonical_uri = path if path.endswith('/') else path + '/'

        lower_headers = {k.lower(): str(v).strip() for k, v in headers.items()}
        signed_headers = ';'.join(sorted(lower_headers))
        canonical_headers = ''.join(
            '{}:{}\n'.format(k, lower_headers[k]) for k in sorted(lower_headers)
        )

        canonical_request = '\n'.join([
            method,
            canonical_uri,
            canonical_query,
            canonical_headers,
            signed_headers,
            hashlib.sha256((body or '').encode('utf-8')).hexdigest(),
        ])

        string_to_sign = '\n'.join([
            HW_ALGORITHM,
            headers.get('X-Sdk-Date', ''),
            hashlib.sha256(canonical_request.encode('utf-8')).hexdigest(),
        ])
        signature = hmac.new(
            self.SK.encode('utf-8'),
            string_to_sign.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()
        return '{} Access={}, SignedHeaders={}, Signature={}'.format(
            HW_ALGORITHM, self.AK, signed_headers, signature)

    @staticmethod
    def _canonical_query(query):
        """按 key 字典序拼接 k=v（值做 percent-encoding）。"""
        if not query:
            return ''
        return '&'.join(
            '{}={}'.format(k, urllib.parse.quote(str(query[k]), safe=''))
            for k in sorted(query)
        )

    def _request(self, method, path, query=None, body=None):
        """调一次华为云 DNS 接口，返回 (body, 错误信息或 None)。"""
        query = query or {}
        payload = json.dumps(body) if body is not None else ''
        canonical_query = self._canonical_query(query)

        headers = {
            'Host': self.endpoint,
            'X-Sdk-Date': datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'),
        }
        if body is not None:
            headers['Content-Type'] = 'application/json'

        headers['Authorization'] = self._sign(method, path, canonical_query, payload, headers)

        url = 'https://{}{}'.format(self.endpoint, path)
        if canonical_query:
            url += '?' + canonical_query

        status, result = http_json(
            method, url, headers=headers, body=payload if body is not None else None)

        if 200 <= status < 300:
            return result, None
        if isinstance(result, dict):
            return None, '{}: {}'.format(result.get('code', status), result.get('message', ''))
        return None, 'HTTP {}: {}'.format(status, result)

    def del_record(self, domain, record_id):
        if record_id in self._deleted_ids:
            return ok({'status': 'already_deleted'})
        try:
            zone_id = self.get_zone_id(domain)
            result, error = self._request(
                'DELETE', '/v2.1/zones/{}/recordsets/{}'.format(zone_id, record_id))
            if error:
                return err(error)
            self._deleted_ids.add(record_id)
            return ok(result)
        except Exception as e:
            return err(e)

    def get_record(self, domain, length, sub_domain, record_type):
        """查记录，按线路分组并清理多 IP 的 recordset，只保留单 IP 的。"""
        self._deleted_ids = set()

        try:
            if sub_domain == '@':
                name = domain + "."
            else:
                name = sub_domain + '.' + domain + "."

            data, error = self._request('GET', '/v2.1/recordsets', query={
                'limit': length,
                'type': record_type,
                'name': name,
            })
            if error:
                return records_error(error)

            line_recordsets = {}
            for record in (data or {}).get('recordsets', []):
                if record.get('name') != name:
                    continue
                if record.get('type') != record_type:
                    continue
                line = HW_LINE_MAP.get(record.get('line'), record.get('line'))
                line_recordsets.setdefault(line, []).append(record)

            records = []
            for line, recordsets in line_recordsets.items():
                # 多 IP 的 recordset 无法与引擎的逐条模型对齐，删掉重建
                for record in recordsets:
                    ips = record.get('records') or []
                    if len(ips) != 1:
                        self.del_record(domain, record.get('id'))
                        continue
                    records.append({
                        'id': record.get('id'),
                        'recordid': record.get('id'),
                        'line': line,
                        'value': ips[0],
                        'type': record.get('type'),
                        'name': record.get('name'),
                        'ttl': record.get('ttl'),
                    })
            return records_response(records)
        except Exception as e:
            return records_error(e)

    def create_record(self, domain, sub_domain, value, record_type='A', line='默认', ttl=600):
        try:
            zone_id = self.get_zone_id(domain)
            if sub_domain == '@':
                name = domain + "."
            else:
                name = sub_domain + '.' + domain + "."

            result, error = self._request(
                'POST', '/v2.1/zones/{}/recordsets'.format(zone_id), body={
                    'name': name,
                    'type': record_type,
                    'line': HW_LINE_MAP.get(line, line),
                    'records': [value],
                    'ttl': ttl,
                })
            if error:
                return err(error)
            return ok(result)
        except Exception as e:
            return err(e)

    def change_record(self, domain, record_id, sub_domain, value,
                      record_type='A', line='默认', ttl=600):
        # 先直接改，失败再删后建
        try:
            zone_id = self.get_zone_id(domain)
            result, error = self._request(
                'PUT', '/v2.1/zones/{}/recordsets/{}'.format(zone_id, record_id), body={
                    'records': [value],
                    'ttl': ttl,
                })
            if not error:
                return ok(result)
        except Exception:
            pass

        deleted = self.del_record(domain, record_id)
        if deleted.get('code') != 0:
            return deleted
        return self.create_record(domain, sub_domain, value, record_type, line, ttl)

    def get_zone_id(self, domain):
        if self._zone_id is None:
            self._zone_id = {}
            data, error = self._request('GET', '/v2.1/zones', query={
                'type': 'public',
                'limit': 500,
            })
            if error:
                raise IOError(error)
            for zone in (data or {}).get('zones', []):
                self._zone_id[zone.get('name', '').rstrip('.')] = zone.get('id')
        key = domain.rstrip('.')
        if key not in self._zone_id:
            raise KeyError('未在该账号下找到域名 {}（区域 {}）'.format(domain, self.region))
        return self._zone_id[key]

    def line_format(self, line):
        return HW_LINE_MAP.get(line, line)


# ===========================================================================
# 青云解析适配器 —— QC-HMAC-SHA256 签名
# 模型差异：一条记录装多个 IP，同一 (name, view_id, type) 只有一条 domain_record_id；
# 引擎按 "<dr_id>:<rv_id>" 复合 id 对齐成一 IP 一记录
# ===========================================================================

QC_ENDPOINT = 'https://api.routewize.com'
QC_ALGORITHM = 'QC-HMAC-SHA256'

QC_LINE_MAP = make_line_map({
    '默认': 'default',
    '电信': 'cn_tx',
    '联通': 'cn_lt',
    '移动': 'cn_yd',
    '境外': 'hk_tw_mo_overseas',
})

# view_id 取值来自官方文档示例代码，官方未给正式取值表
VIEW_IDS = {
    '默认': 0,
    '电信': 2,
    '联通': 3,
    '移动': 4,
    '境外': 8,
}
# 0 会与 falsy 混淆，取值一律用 in 判断而不是 or 兜底
VIEW_LINES = {v: k for k, v in VIEW_IDS.items()}

MODE_ROUND_ROBIN = 2
AUTO_MERGE_OFF = 1


def canonical_resource(path, query=None):
    """CanonicalizedResource：路径 + 按 key 字母序编码的 query，签名与 URL 共用。"""
    if not query:
        return path
    pairs = '&'.join(
        '{}={}'.format(urllib.parse.quote(str(k), safe='-_.~'),
                       urllib.parse.quote(str(query[k]), safe='-_.~'))
        for k in sorted(query)
    )
    return '{}?{}'.format(path, pairs)


def qc_string_to_sign(method, date, resource):
    """StringToSign = Verb / Date / CanonicalizedResource"""
    return '{}\n{}\n{}'.format(method, date, resource)


def qingcloud_sign(secret_access_key, string_to_sign):
    """Signature = base64(hmac_sha256(secret_access_key, string_to_sign))"""
    digest = hmac.new(
        secret_access_key.encode('utf-8'),
        string_to_sign.encode('utf-8'),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode('utf-8')


def gmt_date(now=None):
    """RFC1123 GMT 日期串。"""
    return email.utils.format_datetime(now or datetime.now(timezone.utc), usegmt=True)


class QingCloudApi:
    def __init__(self, ACCESSID, SECRETKEY):
        self.access_key_id = ACCESSID
        self.secret_access_key = SECRETKEY
        self._zones = None
        self._zone_views = {}
        self._deleted_ids = set()

    def _authorization(self, method, resource, date):
        return '{} {}:{}'.format(
            QC_ALGORITHM, self.access_key_id,
            qingcloud_sign(self.secret_access_key, qc_string_to_sign(method, date, resource)))

    def _request(self, method, path, params=None):
        """调一次青云 DNS 接口，返回 (body, 错误信息或 None)。参数同时进 query 与 body。"""
        params = {k: v for k, v in (params or {}).items() if v is not None}
        resource = canonical_resource(path, params)
        date = gmt_date()

        headers = {
            'Date': date,
            'Authorization': self._authorization(method, resource, date),
        }
        body = None
        if params:
            body = json.dumps(params)
            headers['Content-Type'] = 'application/json'

        status, result = http_json(
            method, QC_ENDPOINT + resource, headers=headers, body=body)

        # 成功码不统一（200/201/204），一律按 2xx 判断；错误也可能以 2xx + code!=0 回来
        if 200 <= status < 300:
            if isinstance(result, dict) and result.get('code') not in (None, 0, '0'):
                return None, self._error_text(result, status)
            return result, None
        if isinstance(result, dict):
            return None, self._error_text(result, status)
        return None, 'HTTP {}: {}'.format(status, result)

    @staticmethod
    def _error_text(result, status):
        """错误信息：msg 与 message 两种键名都兜。"""
        message = result.get('message') or result.get('msg') or ''
        return '{}: {}'.format(result.get('code', status), message)

    def get_zones(self):
        """拉 zone 列表，返回 {去尾点的域名: 带尾点的 zone_name}。"""
        data, error = self._request('GET', '/v1/user/zones', {'limit': 100, 'offset': 0})
        if error:
            raise IOError('查询 zone 列表失败: {}'.format(error))
        zones = {}
        for zone in (data or {}).get('zones', []):
            name = zone.get('zone_name')
            if name:
                zones[name.rstrip('.')] = name
        return zones

    def get_zone_name(self, domain):
        if self._zones is None:
            self._zones = self.get_zones()
        zone_name = self._zones.get(domain.rstrip('.'))
        if not zone_name:
            raise KeyError('未在该账号下找到域名 {}'.format(domain))
        return zone_name

    def _ensure_view(self, zone_name, view_id):
        """确保 zone 启用了该解析线路，未启用则补上。"""
        if zone_name not in self._zone_views:
            data, error = self._request('GET', '/v1/zone/view/', {'zone_name': zone_name})
            if error:
                raise IOError('查询 zone 解析线路失败: {}'.format(error))
            views = list((data or {}).get('zone_views', []))
            self._zone_views[zone_name] = views
        else:
            views = self._zone_views[zone_name]

        if any(int(v.get('id', -1)) == int(view_id) for v in views):
            return

        merged = views + [{
            'id': view_id,
            'name': QC_LINE_MAP.get(VIEW_LINES.get(view_id, ''), str(view_id)),
        }]
        _, error = self._request('POST', '/v1/zone/view/', {
            'zone_name': zone_name,
            'zone_views': json.dumps(merged),
        })
        if error:
            raise IOError('启用 zone 解析线路失败: {}'.format(error))
        self._zone_views[zone_name] = merged

    @staticmethod
    def _record_name(zone_name, sub_domain):
        """子域名 → 带尾点的完整 domain_name。@ 表示 zone 本身。"""
        if sub_domain == '@' or not sub_domain:
            return _fqdn(zone_name)
        return _fqdn('{}.{}'.format(sub_domain, _strip_dot(zone_name)))

    @staticmethod
    def _split_id(record_id):
        """复合 id "<dr_id>:<rv_id>" → (dr_id, rv_id)。不含 : 时 rv_id 为 None。"""
        text = str(record_id)
        if ':' not in text:
            return text, None
        dr_id, _, rv_id = text.partition(':')
        return dr_id, rv_id

    def _describe_record(self, dr_id):
        """读回单条记录的完整内容。每次 change 必须重读，陈旧数据会冲掉同轮刚写的 IP。"""
        data, error = self._request('GET', '/v1/dr_id/{}'.format(dr_id))
        if error:
            return None, error
        return (data or {}).get('data') or {}, None

    @staticmethod
    def _values_of(record_data):
        """展平记录的值列表 → [{'id': rv_id, 'value': ip, 'weight': w}]"""
        values = []
        for group in record_data.get('record', []):
            weight = group.get('weight', 0)
            for item in group.get('data', []):
                values.append({
                    'id': item.get('record_value_id'),
                    'value': item.get('value'),
                    'weight': weight,
                })
        return values

    def _record_body(self, zone_name, name, view_id, record_type, ttl, values):
        return {
            'zone_name': zone_name,
            'domain_name': name,
            'view_id': view_id,
            'rd_type': record_type,
            'ttl': ttl,
            'mode': MODE_ROUND_ROBIN,
            'auto_merge': AUTO_MERGE_OFF,
            'record': [{'weight': 0, 'data': [{'value': v} for v in values]}],
        }

    def _find_record(self, zone_name, name, view_id, record_type):
        """查 (name, view_id, type) 对应的 domain_record_id，没有则返回 None。"""
        data, error = self._request('GET', '/v1/dns/host_info/', {
            'domain_name': name,
            'zone_name': zone_name,
        })
        if error:
            return None, error
        for record in (data or {}).get('records', []):
            if record.get('rd_type') != record_type:
                continue
            if int(record.get('view_id', 0)) != int(view_id):
                continue
            return record, None
        return None, None

    def get_record(self, domain, length, sub_domain, record_type):
        """查记录，把青云嵌套结构展平成引擎期望的「一 record 一 IP」。"""
        self._deleted_ids = set()
        try:
            zone_name = self.get_zone_name(domain)
            name = self._record_name(zone_name, sub_domain)

            data, error = self._request('GET', '/v1/dns/host_info/', {
                'domain_name': name,
                'zone_name': zone_name,
            })
            if error:
                # host 还不存在（错误码 26）是正常空态
                if str(error).startswith('26:'):
                    return records_response([])
                return records_error(error)

            records = []
            for record in (data or {}).get('records', []):
                if record.get('rd_type') != record_type:
                    continue
                dr_id = record.get('domain_record_id')
                view_id = int(record.get('view_id', 0))
                # 未知 view_id 保留原始数字，引擎按线路名匹配时自然不命中
                line = VIEW_LINES.get(view_id, str(view_id))
                for value in self._values_of(record):
                    records.append({
                        'id': '{}:{}'.format(dr_id, value['id']),
                        'line': line,
                        'value': value['value'],
                        'name': _strip_dot(record.get('domain_name', '')),
                        'type': record.get('rd_type'),
                        'ttl': record.get('ttl'),
                    })
            return records_response(records)
        except Exception as e:
            return records_error(e)
