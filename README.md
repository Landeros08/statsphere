# StatSphere

Football analytics and social prediction platform built on Cassandra, MongoDB, Dgraph and ChromaDB.

Team: Alejandro Landeros Lopez, Santiago Ferrer Hernandez. Non-relational Databases, ITESO.

## Prerequisites

- Docker Desktop with Docker Compose v2
- Python 3.11 or 3.12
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

With Python 3.11 use `py -3.11` instead of `py -3.12`. In PowerShell, if `activate` fails with "running scripts is disabled on this system", allow scripts for the current window only and run it again:

```
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.venv\Scripts\activate
```

macOS or Linux:

```
git clone <repository-url> statsphere
cd statsphere
python3.12 -m venv .venv   # or python3.11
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

## Run the API

```
python -m statsphere.api
```

The REST API starts on `http://localhost:8085` (variables `API_HOST` and `API_PORT`). Open that address in the browser to see every route. Some examples:

```
curl http://localhost:8085/matches?status=scheduled
curl http://localhost:8085/teams/904
curl -X POST http://localhost:8085/sessions -H "Content-Type: application/json" -d "{\"username\": \"alex_lnd\"}"
```

| Area | Routes | Requirements |
|---|---|---|
| Accounts | `/users`, `/sessions`, `/users/{id}`, `/users/{id}/preferences`, `/users/{id}/activity` | FR-01 to FR-06 |
| Catalog | `/competitions`, `/matches`, `/matches/{id}`, `/teams/{id}`, `/players/{id}`, `/search` | FR-07 to FR-12 |
| Live Match Center | `/admin/matches/{id}/replay/{action}`, `/matches/{id}/live`, `/events`, `/stats`, `/shots`, `/odds`, `/odds/{market}/history`, `/players/{id}/events`, `/scoreboard` | FR-13 to FR-22 |
| Predictions | `/betslips`, `/users/{id}/slips`, `/users/{id}/slips/active`, `/users/{id}/dashboard`, `/matches/{id}/predictions/feed`, `/leaderboard`, `/admin/matches/{id}/exposure` | FR-23 to FR-30 |
| Social | `/users/{id}/follow/{target}`, `/network`, `/suggestions`, `/feed`, `/network/picks`, `/network/leaderboard`, `/path/{target}`, `/predictions/{slip}/likes`, `/comments`, `/social` | FR-31 to FR-38 |

### Web client

With the API running, open **http://localhost:8085/ui/** in the browser. The page is plain HTML, CSS and JavaScript in `frontend/` (no build step) and only calls the REST API. Every panel shows which database answers it and the CQL, MQL, DQL or Chroma call behind it, and the **Query log** button lists every request with the engines it touched.

| Tab | What it shows | Engines |
|---|---|---|
| Overview | Health of the four engines, architecture diagram, dataset counts, today's scoreboard | all |
| Matches | Match document with odds and line-ups, live center (replay control, key events, counter stats, shot map, odds movement, paged timeline), prediction feed, network picks, exposure, similar matches | MongoDB, Cassandra, Dgraph, ChromaDB |
| My predictions | Login and register, profile, `$facet` dashboard, today's activity, slip history, likes and comments | MongoDB, Cassandra, Dgraph |
| Social graph | Follow graph you can walk node by node, shortest path, suggestions, feed, network leaderboard | Dgraph |
| AI analyst | RAG answers with their sources and distances, semantic search | ChromaDB, Ollama |
| Admin | Global leaderboard, bookmaker exposure, add analyst notes, API address | MongoDB, ChromaDB |

Click a price on a scheduled match to build a bet slip. Placing it writes to MongoDB, Cassandra and Dgraph at once.

### AI analyst, RAG with ChromaDB and Ollama

| Method | Route | Requirement |
|---|---|---|
| POST | `/ask` with `question` and optional `match_id`, `team_id`, `player_id`, `user_id` | FR-39 |
| GET | `/search/semantic?q=&team_id=&competition_id=&from=&to=` | FR-40 |
| GET | `/matches/{id}/similar` | FR-41 |
| POST | `/admin/notes` with `text`, `team_id` and `kind` | FR-42 |

`/ask` searches the three Chroma collections, keeps the passages with a cosine distance up to `RAG_MAX_DISTANCE`, sends them to `llama3.2:3b` in Ollama and returns the answer with its sources. When no passage is close enough it answers "I could not find information about that in the StatSphere data." without calling the model. The first answer can take up to a minute while Ollama loads the model.

To tune `RAG_MAX_DISTANCE`, run:

```
python -m statsphere.rag_check
```

It prints the distance of 10 football questions and 3 unrelated ones and suggests a value. You can also ask one question from the terminal:

```
python -m statsphere.rag_check "Who scored for Bayer Leverkusen against Bayern Munich?"
```

Writes that copy data to another database (a new user, a bet slip, a follow) go through `sync_outbox` when that database fails. Run `python -m statsphere.sync.outbox_worker` in another terminal to retry them every 30 seconds.

## Use the console client

With the API running, open another terminal (activate the virtual environment again) and use the client:

```
python -m client.cli --help
python -m client.cli register my_user my_user@mail.com --name "My Name"
python -m client.cli login alex_lnd
python -m client.cli matches --status scheduled
python -m client.cli match 3895302
python -m client.cli bet --stake 20 3895302:1X2:HOME 3895309:OU_2_5:OVER
python -m client.cli replay start 3895302 --speed 60
python -m client.cli live 3895302
python -m client.cli events 3895302 --type goals
python -m client.cli dashboard
python -m client.cli follow santi_fh
python -m client.cli picks 3895302
python -m client.cli ask "Who scored for Bayer Leverkusen against Bayern Munich?"
```

`login` and `register` save the user in `.statsphere_session.json`, so the other commands act as that user until `logout`. Every requirement has a command; `--help` lists all of them.

## Run the tests

The tests run against the Docker stack and the loaded data, so start the databases, load the data and keep Ollama with the model downloaded. The suite replays two scheduled matches, so it needs at least 5 scheduled matches. For a clean run, reload first:

```
python -m statsphere.loading.load_all --reset --skip-download
pytest tests -v --junitxml=tests/results/junit.xml
```

There is one test per requirement, named `test_frXX_...`, grouped by area in `test_accounts.py`, `test_catalog.py`, `test_live.py`, `test_predictions.py`, `test_social.py` and `test_ai.py`. The run takes a few minutes because FR-13 replays a match at speed 60 and FR-39 asks the model 10 questions. The API does not need to be running, the tests call it in process. The results are saved in `tests/results/`:

| File | Content |
|---|---|
| `junit.xml` | full pytest report |
| `results.csv` | requirement, test, PASS or FAIL and seconds |
| `rag_answers.txt` | the answers and sources of the FR-39 questions |

## Collect the optimization evidence

```
python -m statsphere.evidence
```

It runs `explain` with `executionStats` on the main MongoDB queries, query tracing on two Cassandra queries and measures the latency of the 2-hop Dgraph query. The output is printed and saved in `tests/results/evidence.txt`.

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
  rag_check.py            tunes the RAG distance limit and asks test questions
  connections/            one connection module per engine
  schema/                 schema files and the create_all script
  loading/                download, catalog, history, demo users and texts
  replay/                 replay engine, finalizer, odds model, settlement and match reports
  queries/                CQL, MQL and DQL queries, one module per database
  services/               business rules and cross-database writes
  api/                    Falcon REST API and its routes
  sync/                   sync_outbox retries
  evidence.py             explain, tracing and latency evidence
frontend/                 web client served by the API at /ui (index.html, app.js, styles.css)
client/
  cli.py                  console client that calls the API
tests/
  conftest.py             fixtures, replays used by the tests and the results file
  helpers.py              API client and helper functions
  test_*.py               one test per functional requirement
  results/                junit.xml, results.csv, rag_answers.txt and evidence.txt
data/
  odds/D1_2324.csv        pre-match odds from football-data.co.uk
```
