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

## Load the data

```
python -m statsphere.loading.load_all --reset
```

This loads the whole dataset into the four databases, with the same IDs in all of them:

- Downloads the 34 Bundesliga 2023/24 matches of Bayer Leverkusen from StatsBomb Open Data into `data/raw/`
- Reads the pre-match odds from `data/odds/D1_2324.csv` (football-data.co.uk)
- Loads the first 24 matches as already played: events, live stats, odds history, final stats and match reports
- Loads the last 10 matches as scheduled, ready to be replayed
- Creates 200 demo users with follows, bet slips, likes, comments and activity
- Embeds match reports, player profiles and analyst notes into ChromaDB

The first run takes a few minutes because it downloads about 115 MB of StatsBomb files and the 80 MB embedding model. At the end it prints how many records each database has and checks that the same user and match IDs exist in all four.

`--reset` deletes the data and the schemas before loading. Other options: `--finished 24`, `--users 200`, `--seed 2023` and `--skip-download`.

## Replay a match

List the matches and their status:

```
python -m statsphere.replay.control list
```

Replay one of the 10 scheduled matches in this terminal, so you can watch the score change minute by minute:

```
python -m statsphere.replay.replay_engine <match_id> --speed 60
```

Speeds are 1, 10 and 60. At x60 a match takes about a minute and a half. From a second terminal you can control it:

```
python -m statsphere.replay.control pause <match_id>
python -m statsphere.replay.control resume <match_id>
python -m statsphere.replay.control speed <match_id> --speed 10
python -m statsphere.replay.control stop <match_id>
python -m statsphere.replay.control status <match_id>
```

`stop` writes the remaining events at once and ends the match. `control start <match_id> --speed 60` launches the replay in the background and writes its log to `data/replay_logs/`. If a replay process dies halfway, run the engine again with `--resume` and it continues from the last event saved in Cassandra.

When the replay ends, the Match Finalizer runs automatically. It reads the final score and stats from Cassandra, saves them in MongoDB, settles every pending bet slip on the match, updates balances and player stats, marks the outcomes in Dgraph and writes the match report and player profiles into ChromaDB. If Dgraph or ChromaDB fail, the step is saved in `sync_outbox` and can be retried with:

```
python -m statsphere.sync.outbox_worker --once
```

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
  loading/                download, catalog, history, demo users and texts
  replay/                 replay engine, finalizer, odds model, settlement and match reports
  sync/                   sync_outbox retries
data/
  odds/D1_2324.csv        pre-match odds from football-data.co.uk
```
