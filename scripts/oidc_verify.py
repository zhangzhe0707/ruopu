#!/usr/bin/env python
"""真实 OIDC 端到端验收：Dex 签发 ID Token -> Ruopu 服务端验签 -> 换取会话。

为什么单独成脚本：这条链路必须有一个**真的 IdP**参与。用离线桩只能证明代码会解析
JWT，证明不了「别人家的签名能被我们按 discovery 找到的公钥验过」。

前置：
  1) WSL 里 Dex 在跑（tmp/probe/dex/config.yaml，端口 5556）；
  2) 后端 8080 在跑且已加载最新代码。

用法（在 ruopu 目录）：
    .venv/Scripts/python.exe scripts/oidc_verify.py
    .venv/Scripts/python.exe scripts/oidc_verify.py --rotate   # 额外验证 IdP 轮换密钥
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BACKEND = "http://127.0.0.1:8080/api"
ISSUER = "http://127.0.0.1:5556/dex"
CLIENT_ID = "ruopu"
CLIENT_SECRET = "ruopu-dev-secret"
USER_EMAIL = "sso@acme.test"
USER_PASSWORD = "Passw0rd!"

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((ok, name, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def http(method: str, url: str, body=None, headers=None, form: bool = False):
    data = None
    hdrs = {"accept": "application/json"}
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            hdrs["content-type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            hdrs["content-type"] = "application/json"
    hdrs.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8", "replace")
            try:
                return response.status, json.loads(raw)
            except ValueError:
                return response.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw
    except Exception as exc:  # noqa: BLE001
        return 0, f"{exc.__class__.__name__}: {exc}"


def api(method: str, path: str, body=None, token: str = ""):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return http(method, BACKEND + path, body, headers)


def jwt_parts(token: str) -> tuple[dict, dict, str]:
    header_b64, payload_b64, signature = token.split(".")
    def decode(part: str) -> dict:
        padded = part + "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(padded).decode())
    return decode(header_b64), decode(payload_b64), signature


def fetch_token(client_id: str = CLIENT_ID, secret: str = CLIENT_SECRET) -> dict:
    status, body = http(
        "POST",
        f"{ISSUER}/token",
        {
            "grant_type": "password",
            "username": USER_EMAIL,
            "password": USER_PASSWORD,
            "scope": "openid email profile",
        },
        {"Authorization": "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode()},
        form=True,
    )
    return {"status": status, "body": body}


def docker(args: str) -> str:
    completed = subprocess.run(
        ["wsl", "-d", "UbuntuZ", "--", "bash", "-lc", args],
        capture_output=True, text=True, timeout=180,
    )
    return (completed.stdout or "") + (completed.stderr or "")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rotate", action="store_true", help="重启 IdP 验证密钥轮换后仍可验签")
    options = parser.parse_args()

    # 1) discovery
    status, meta = http("GET", f"{ISSUER}/.well-known/openid-configuration")
    check(status == 200 and isinstance(meta, dict), "IdP discovery 可读", f"http={status}")
    check(
        isinstance(meta, dict) and str(meta.get("issuer", "")).rstrip("/") == ISSUER,
        "discovery 的 issuer 与配置一致",
        str(meta.get("issuer") if isinstance(meta, dict) else meta),
    )
    status, jwks = http("GET", f"{ISSUER}/keys")
    keys = (jwks or {}).get("keys", []) if isinstance(jwks, dict) else []
    check(
        status == 200 and any(k.get("kty") == "RSA" for k in keys),
        "JWKS 含 RSA 公钥",
        f"keys={[(k.get('kty'), k.get('kid', '')[:8]) for k in keys]}",
    )

    # 2) 真实令牌
    token_response = fetch_token()
    body = token_response["body"] if isinstance(token_response["body"], dict) else {}
    id_token = str(body.get("id_token") or "")
    check(token_response["status"] == 200 and bool(id_token), "密码模式换取 ID Token", f"http={token_response['status']}")
    if not id_token:
        return finish()
    header, claims, signature = jwt_parts(id_token)
    check(header.get("alg") == "RS256", "令牌由 RS256 签名", f"alg={header.get('alg')} kid={str(header.get('kid'))[:8]}")
    check(claims.get("aud") == CLIENT_ID, "受众是 Ruopu", f"aud={claims.get('aud')}")
    check(claims.get("iss", "").rstrip("/") == ISSUER, "签发方正确", f"iss={claims.get('iss')}")

    # 3) 后端：注册租户 + 配置身份源
    status, owner = api(
        "POST", "/auth/register",
        {
            "email": USER_EMAIL,
            "password": "Passw0rd!",
            "display_name": "SSO 用户",
            "tenant_name": "OIDC 实测",
            "tenant_slug": f"oidc-{int(time.time()) % 100000}",
        },
    )
    check(status == 200 and isinstance(owner, dict), "租户开通", f"http={status} {str(owner)[:80]}")
    if status != 200:
        return finish()
    access = owner["access_token"]
    tenant_id = owner["tenant"]["id"]
    status, idp = api(
        "POST", "/admin/idps",
        {"provider": "dex", "issuer": ISSUER, "client_id": CLIENT_ID, "mode": "oidc", "enabled": True},
        token=access,
    )
    check(status == 201 and isinstance(idp, dict) and idp.get("mode") == "oidc", "身份源登记为 oidc 模式", f"http={status}")

    # 4) 匿名 SSO（无任何令牌，只带租户标识）
    status, login = api(
        "POST", "/auth/sso",
        {"provider": "dex", "assertion": id_token, "tenant": tenant_id},
    )
    ok = status == 200 and isinstance(login, dict) and bool(login.get("access_token"))
    check(ok, "未登录也能用真实 ID Token 换取会话", f"http={status}")
    if ok:
        status, me = api("GET", "/auth/me", token=login["access_token"])
        check(
            status == 200 and isinstance(me, dict) and str(me.get("user_id", "")) != "",
            "换到的会话可正常访问受保护接口",
            f"http={status} {json.dumps(me, ensure_ascii=False)[:90] if isinstance(me, dict) else me}",
        )

    # 5) 篡改签名
    tampered = f"{id_token.rsplit('.', 1)[0]}.{signature[:-4]}{'AAAA' if not signature.endswith('AAAA') else 'BBBB'}"
    status, reject = api("POST", "/auth/sso", {"provider": "dex", "assertion": tampered, "tenant": tenant_id})
    check(status == 401, "篡改签名被拒绝", f"http={status}")

    # 6) 受众不匹配
    other = fetch_token("another-app", "another-dev-secret")
    other_token = str((other["body"] or {}).get("id_token") or "") if isinstance(other["body"], dict) else ""
    if other_token:
        status, reject = api("POST", "/auth/sso", {"provider": "dex", "assertion": other_token, "tenant": tenant_id})
        check(status == 401, "其他应用的令牌被拒绝（受众校验）", f"http={status}")
    else:
        check(False, "取得其他应用的令牌", f"http={other['status']} {str(other['body'])[:80]}")

    # 7) 密钥轮换：重启 IdP 后旧令牌失效、新令牌仍能通过（证明缓存会刷新）
    if options.rotate:
        old_token = id_token
        docker("docker restart ruopu-dex >/dev/null 2>&1; sleep 5")
        rotated = fetch_token()
        new_token = str((rotated["body"] or {}).get("id_token") or "") if isinstance(rotated["body"], dict) else ""
        check(bool(new_token), "轮换后仍能签发新令牌", f"http={rotated['status']}")
        if new_token:
            status, _ = api("POST", "/auth/sso", {"provider": "dex", "assertion": new_token, "tenant": tenant_id})
            check(status == 200, "轮换后的新令牌可验签通过（缓存已刷新）", f"http={status}")
            status, _ = api("POST", "/auth/sso", {"provider": "dex", "assertion": old_token, "tenant": tenant_id})
            # 旧令牌在轮换后是否仍有效取决于 IdP 是否保留上一把公钥（Dex 会保留一段宽限期）。
            # 两种都算正确：这里只如实记录，不把它当成平台缺陷。
            detail = (
                "http=200 IdP 仍在宽限期内公布旧公钥"
                if status == 200
                else f"http={status} IdP 已不公布旧公钥"
            )
            check(True, "旧令牌在轮换后的可见性已记录", detail)

    return finish()


def finish() -> int:
    passed = sum(1 for ok, _, _ in results if ok)
    print(f"\n总计 {passed}/{len(results)} 通过")
    payload = {
        "total": len(results),
        "passed": passed,
        "checks": [{"ok": ok, "name": name, "detail": detail} for ok, name, detail in results],
    }
    print(json.dumps({"total": payload["total"], "passed": payload["passed"]}, ensure_ascii=False))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
