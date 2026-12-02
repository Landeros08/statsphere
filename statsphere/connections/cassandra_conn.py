from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile
from cassandra.policies import DCAwareRoundRobinPolicy

from statsphere.config import settings

_cluster = None
_session = None


def get_cluster() -> Cluster:
    global _cluster
    if _cluster is None:
        profile = ExecutionProfile(
            load_balancing_policy=DCAwareRoundRobinPolicy(local_dc=settings.cassandra_dc),
            request_timeout=30,
        )
        _cluster = Cluster(
            contact_points=settings.cassandra_hosts,
            port=settings.cassandra_port,
            execution_profiles={EXEC_PROFILE_DEFAULT: profile},
            connect_timeout=10,
        )
    return _cluster


def get_session(use_keyspace: bool = True):
    global _session
    if _session is None:
        _session = get_cluster().connect()
    if use_keyspace:
        _session.set_keyspace(settings.cassandra_keyspace)
    return _session


def server_version() -> str:
    row = get_session(use_keyspace=False).execute("SELECT release_version FROM system.local").one()
    return row.release_version


def close() -> None:
    global _cluster, _session
    if _cluster is not None:
        _cluster.shutdown()
    _cluster = None
    _session = None
