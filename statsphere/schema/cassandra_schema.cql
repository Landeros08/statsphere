CREATE TABLE IF NOT EXISTS events_by_match (
  match_id text,
  period int,
  event_index int,
  event_id uuid,
  minute int,
  second int,
  event_type text,
  team_id text,
  team_name text,
  player_id text,
  player_name text,
  location_x float,
  location_y float,
  outcome text,
  xg float,
  details map<text, text>,
  emitted_at timestamp,
  PRIMARY KEY ((match_id), period, event_index)
) WITH CLUSTERING ORDER BY (period ASC, event_index ASC);

CREATE TABLE IF NOT EXISTS events_by_match_type (
  match_id text,
  event_type text,
  period int,
  event_index int,
  minute int,
  team_id text,
  player_id text,
  player_name text,
  location_x float,
  location_y float,
  end_x float,
  end_y float,
  outcome text,
  xg float,
  PRIMARY KEY ((match_id, event_type), period, event_index)
) WITH CLUSTERING ORDER BY (period ASC, event_index ASC);

CREATE TABLE IF NOT EXISTS events_by_player_season (
  player_id text,
  season_id text,
  match_date date,
  match_id text,
  event_index int,
  minute int,
  event_type text,
  outcome text,
  xg float,
  opponent text,
  PRIMARY KEY ((player_id, season_id), match_date, match_id, event_index)
) WITH CLUSTERING ORDER BY (match_date DESC, match_id ASC, event_index ASC);

CREATE TABLE IF NOT EXISTS match_state (
  match_id text PRIMARY KEY,
  home_team text,
  away_team text,
  home_score int,
  away_score int,
  period int,
  minute int,
  second int,
  status text,
  replay_speed int,
  last_event_index int,
  updated_at timestamp
);

CREATE TABLE IF NOT EXISTS team_stats_by_match (
  match_id text,
  team_id text,
  stat_name text,
  value counter,
  PRIMARY KEY ((match_id), team_id, stat_name)
);

CREATE TABLE IF NOT EXISTS scoreboard_by_date (
  match_date date,
  kickoff timestamp,
  match_id text,
  home_team text,
  away_team text,
  home_score int,
  away_score int,
  minute int,
  status text,
  PRIMARY KEY ((match_date), kickoff, match_id)
) WITH CLUSTERING ORDER BY (kickoff ASC, match_id ASC);

CREATE TABLE IF NOT EXISTS odds_by_match_market (
  match_id text,
  market text,
  match_minute int,
  selection text,
  odds decimal,
  implied_prob float,
  is_simulated boolean,
  emitted_at timestamp,
  PRIMARY KEY ((match_id, market), match_minute, selection)
) WITH CLUSTERING ORDER BY (match_minute ASC, selection ASC);

CREATE TABLE IF NOT EXISTS odds_latest_by_match (
  match_id text,
  market text,
  selection text,
  odds decimal,
  match_minute int,
  updated_at timestamp,
  PRIMARY KEY ((match_id), market, selection)
);

CREATE TABLE IF NOT EXISTS predictions_by_match (
  match_id text,
  hour_bucket timestamp,
  placed_at timestamp,
  slip_id text,
  user_id text,
  username text,
  market text,
  selection text,
  odds decimal,
  stake decimal,
  PRIMARY KEY ((match_id, hour_bucket), placed_at, slip_id)
) WITH CLUSTERING ORDER BY (placed_at DESC, slip_id ASC);

CREATE TABLE IF NOT EXISTS user_activity_by_day (
  user_id text,
  activity_date date,
  activity_ts timestamp,
  activity_id timeuuid,
  activity_type text,
  entity_type text,
  entity_id text,
  device text,
  details map<text, text>,
  PRIMARY KEY ((user_id, activity_date), activity_ts, activity_id)
) WITH CLUSTERING ORDER BY (activity_ts DESC, activity_id ASC);
