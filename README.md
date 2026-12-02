# StatSphere

Football analytics and social prediction platform built on Cassandra, MongoDB, Dgraph and ChromaDB.

Team: Alejandro Landeros Lopez, Santiago Ferrer Hernandez. Non-relational Databases, ITESO.

## Prerequisites

- Docker Desktop with Docker Compose v2
- Python 3.12
- Git
- At least 8 GB of free RAM for the containers, 16 GB recommended

## Installation

Windows, cmd:

```
git clone <repository-url> statsphere
cd statsphere
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

macOS or Linux:

```
git clone <repository-url> statsphere
cd statsphere
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## Start the databases

```
docker compose up -d
docker compose exec ollama ollama pull llama3.2:3b
```

Cassandra needs about one minute to start. Check the state with `docker compose ps` until `statsphere-cassandra` shows `healthy`.

| Service | Address |
|---|---|
| Cassandra | localhost:9042 |
| MongoDB | localhost:27018 |
| Dgraph gRPC and HTTP | localhost:9080 and localhost:8080 |
| Ratel, Dgraph UI | http://localhost:8002 |
| ChromaDB | localhost:8000 |
| Ollama | localhost:11434 |

MongoDB is published on port 27018 so it does not collide with a local MongoDB service on 27017.

## Check the connections

```
python -m statsphere.check_connections --retries 6 --delay 10
```

Every engine must show `OK` and the LLM model must be available.

## Create the schemas

```
python -m statsphere.schema.create_all
```

This creates, in one run:

- Cassandra: the `statsphere` keyspace and its 10 tables
- MongoDB: 7 collections with `$jsonSchema` validators and their indexes
- Dgraph: the predicates, indexes and 6 types
- ChromaDB: 3 collections with cosine distance

The script can run many times without errors. Useful options:

```
python -m statsphere.schema.create_all --describe
python -m statsphere.schema.create_all --reset
python -m statsphere.schema.create_all --only mongodb dgraph
```

`--describe` only prints what exists, `--reset` deletes every schema and its data before creating it again, and `--only` works on the chosen engines.

## Stop the databases

```
docker compose stop
```

`docker compose down -v` also deletes all the data volumes.

## Project structure

```
docker-compose.yml        databases and LLM
requirements.txt          Python dependencies
.env.example              every environment variable
statsphere/
  config.py               reads the environment variables
  check_connections.py    checks the five engines
  connections/            one connection module per engine
  schema/                 schema files and the create_all script
```
