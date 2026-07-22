"""Unit tests for weather_api.dask.shutdown_dask_client."""

from unittest.mock import MagicMock

from weather_api.dask import shutdown_dask_client


def test_closes_client_and_owned_cluster():
    client = MagicMock()
    cluster = MagicMock()
    client.cluster = cluster
    shutdown_dask_client(client)
    client.close.assert_called_once()
    cluster.close.assert_called_once()


def test_no_cluster_only_closes_client():
    client = MagicMock()
    client.cluster = None
    shutdown_dask_client(client)
    client.close.assert_called_once()


def test_missing_cluster_attr_is_safe():
    # An object without a `.cluster` attribute must not raise.
    class Bare:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    bare = Bare()
    shutdown_dask_client(bare)
    assert bare.closed
