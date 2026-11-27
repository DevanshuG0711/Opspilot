import sys
import time

import httpx


def main(total: int = 20, delay: float = 0.2, url: str = "http://127.0.0.1:8001/orders") -> None:
    ok = 0
    failed = 0
    with httpx.Client(timeout=5) as client:
        for _ in range(total):
            try:
                response = client.post(url)
                if response.status_code < 400:
                    ok += 1
                else:
                    failed += 1
            except httpx.HTTPError:
                failed += 1
            time.sleep(delay)
    print(f"sent={total} ok={ok} failed={failed} error_rate={failed / total:.0%}")


if __name__ == "__main__":
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    main(count)
