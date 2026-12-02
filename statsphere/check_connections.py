import argparse
import sys
import time

from statsphere.config import settings
from statsphere.connections import cassandra_conn, chroma_conn, dgraph_conn, llm_client, mongo_conn

CHECKS = [
    ("Cassandra", lambda: f"{settings.cassandra_hosts[0]}:{settings.cassandra_port}", cassandra_conn.server_version, cassandra_conn.close),
    ("MongoDB", lambda: settings.mongo_uri, mongo_conn.server_version, mongo_conn.close),
    ("Dgraph", lambda: settings.dgraph_host, dgraph_conn.server_version, dgraph_conn.close),
    ("ChromaDB", lambda: f"{settings.chroma_host}:{settings.chroma_port}", chroma_conn.server_version, chroma_conn.close),
    ("Ollama", lambda: settings.llm_base_url, llm_client.server_version, lambda: None),
]


def try_check(fn, close, retries: int, delay: float):
    last_error = None
    for attempt in range(1, retries + 1):
        try:
            return fn(), None
        except Exception as error:
            last_error = error
            close()
            if attempt < retries:
                time.sleep(delay)
    return None, last_error


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the connection to every StatSphere engine.")
    parser.add_argument("--retries", type=int, default=1, help="attempts per engine before giving up")
    parser.add_argument("--delay", type=float, default=10.0, help="seconds between attempts")
    args = parser.parse_args()

    failures = 0
    print(f"{'Engine':<10} {'Status':<6} {'Version':<12} Address")
    print("-" * 60)
    for name, address, fn, close in CHECKS:
        version, error = try_check(fn, close, args.retries, args.delay)
        if error is None:
            print(f"{name:<10} {'OK':<6} {version:<12} {address()}")
        else:
            failures += 1
            print(f"{name:<10} {'FAIL':<6} {'-':<12} {address()}")
            print(f"           {type(error).__name__}: {str(error).splitlines()[0][:200]}")
        close()

    try:
        if llm_client.model_available():
            print(f"\nLLM model {settings.llm_model} is available.")
        else:
            failures += 1
            print(f"\nLLM model {settings.llm_model} is missing. Run: docker compose exec ollama ollama pull {settings.llm_model}")
    except Exception:
        pass

    print("\nAll engines are ready." if failures == 0 else f"\n{failures} check(s) failed.")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
