import argparse
import sys

from statsphere.config import settings
from statsphere.schema import cassandra_schema, chroma_collections, dgraph_schema, mongo_schema

ENGINES = {
    "cassandra": cassandra_schema,
    "mongodb": mongo_schema,
    "dgraph": dgraph_schema,
    "chroma": chroma_collections,
}


def print_cassandra() -> bool:
    print(f"\nCassandra keyspace {settings.cassandra_keyspace}")
    ok = True
    for table, exists, pk, ck in cassandra_schema.describe():
        ok = ok and exists
        status = "OK" if exists else "MISSING"
        print(f"  {status:<8} {table:<26} PK ({pk})  CK ({ck})")
    return ok


def print_mongodb() -> bool:
    print(f"\nMongoDB database {settings.mongo_db}")
    ok = True
    for name, exists, has_validator, indexes in mongo_schema.describe():
        ok = ok and exists and has_validator
        status = "OK" if exists and has_validator else "MISSING"
        validator = "validator" if has_validator else "no validator"
        print(f"  {status:<8} {name:<14} {validator:<13} indexes: {', '.join(indexes) or '-'}")
    return ok


def print_dgraph() -> bool:
    info = dgraph_schema.describe()
    print("\nDgraph schema")
    print(f"  predicates: {info['predicates']}, indexed: {info['indexed']}")
    print(f"  @upsert:  {', '.join(info['upsert'])}")
    print(f"  @reverse: {', '.join(info['reverse'])}")
    print(f"  @count:   {', '.join(info['count'])}")
    print(f"  types:    {', '.join(info['types'])}")
    if info["missing_types"]:
        print(f"  MISSING types: {', '.join(info['missing_types'])}")
    return not info["missing_types"]


def print_chroma() -> bool:
    print("\nChromaDB collections")
    ok = True
    for name, exists, space, count in chroma_collections.describe():
        ok = ok and exists and space == "cosine"
        status = "OK" if exists and space == "cosine" else "MISSING"
        print(f"  {status:<8} {name:<16} space: {space:<7} records: {count}")
    return ok


PRINTERS = {
    "cassandra": print_cassandra,
    "mongodb": print_mongodb,
    "dgraph": print_dgraph,
    "chroma": print_chroma,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the StatSphere schema in every engine.")
    parser.add_argument("--reset", action="store_true", help="drop every schema and its data before creating it again")
    parser.add_argument("--only", choices=list(ENGINES), nargs="+", help="work only on these engines")
    parser.add_argument("--describe", action="store_true", help="only print what exists, without creating anything")
    args = parser.parse_args()

    selected = args.only or list(ENGINES)

    if not args.describe:
        for name in selected:
            module = ENGINES[name]
            if args.reset:
                print(f"Dropping {name} schema...")
                module.drop()
            print(f"Creating {name} schema...")
            module.create()

    all_ok = True
    for name in selected:
        all_ok = PRINTERS[name]() and all_ok

    print("\nSchema is ready in every engine." if all_ok else "\nSome structures are missing.")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
