"""One-click launcher for Spoken (auto HTTPS cert + LAN Android URLs)."""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from backend.cert_utils import ensure_self_signed_cert, get_lan_ips

ROOT_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT_DIR / ".env")


def main() -> None:
    host = os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0"
    port = int(os.getenv("PORT", "8443").strip() or "8443")
    enable_https = os.getenv("ENABLE_HTTPS", "true").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )

    ssl_kwargs = {}
    scheme = "http"
    if enable_https:
        cert_path, key_path = ensure_self_signed_cert(ROOT_DIR / "certs")
        ssl_kwargs = {
            "ssl_certfile": str(cert_path),
            "ssl_keyfile": str(key_path),
        }
        scheme = "https"

    lan_ips = get_lan_ips()
    print("\n" + "=" * 58)
    print("  Spoken · AI 英语口语练习已启动")
    print("=" * 58)
    print(f"  本机访问：{scheme}://localhost:{port}")
    for ip in lan_ips:
        print(f"  手机访问：{scheme}://{ip}:{port}")
    if enable_https:
        print("\n  [提示] 手机首次打开自签名 HTTPS 地址时，Chrome 会提示安全警告，")
        print("         点击「高级 -> 继续前往」即可正常授予麦克风权限并使用。")
    print("=" * 58 + "\n")

    uvicorn.run(
        "backend.main:app",
        host=host,
        port=port,
        reload=False,
        **ssl_kwargs,
    )


if __name__ == "__main__":
    main()
