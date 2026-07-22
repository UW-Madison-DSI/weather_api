"""Connect to an existing Dask scheduler, or create a local cluster if none is running."""

import logging

from dask.distributed import Client, LocalCluster, TimeoutError

logger = logging.getLogger(__name__)


def is_dask_cluster_running(
    scheduler_tcp: str = "tcp://localhost", scheduler_port: int = 8786, timeout: str = "2s"
) -> Client | None:
    """
    Checks if a Dask cluster is running at the specified address.

    Returns a connected Client object if a cluster is found, otherwise None.
    """
    scheduler_address = f"{scheduler_tcp}:{scheduler_port}"
    try:
        client = Client(scheduler_address, timeout=timeout)
        logger.info(f"Connected to existing Dask cluster at {scheduler_address}")
        return client
    except (OSError, TimeoutError, RuntimeError):
        logger.info(f"No Dask cluster found running at {scheduler_address}")
        return None


def create_dask_cluster(scheduler_port: int = 8786, **kwargs) -> Client:
    """
    Create Dask cluster on specified port
    """
    logger.info("Creating a new LocalCluster")
    cluster = LocalCluster(scheduler_port=scheduler_port, **kwargs)
    client = Client(cluster)
    logger.info(f"New cluster created on port: {scheduler_port}")
    return client


def get_new_or_existing_dask_client(
    scheduler_tcp: str = "tcp://localhost",
    scheduler_port: int = 8786,
    timeout: str = "2s",
    **kwargs,
) -> Client:
    """
    Get Dask Cluster either new or existing on specified port.
    """
    client = is_dask_cluster_running(
        scheduler_tcp=scheduler_tcp, scheduler_port=scheduler_port, timeout=timeout
    )
    if client:
        logging.info(f"using existing dask cluster on {scheduler_port=}")
    if not client:
        logging.info(f"creating new dask cluster on {scheduler_port=}")
        client = create_dask_cluster(scheduler_port=scheduler_port, **kwargs)

    logging.info(f"dask cluster dashboard: {client.dashboard_link}")
    return client


def shutdown_dask_client(client: Client) -> None:
    """Close ``client`` and, if it owns a ``LocalCluster``, shut the cluster down too.

    ``Client(cluster)`` sets ``client.cluster``; the address-connect path leaves it
    ``None``, so a shared/remote cluster is never torn down. Closing only the client
    leaves a LocalCluster's nanny/workers/IOLoop to be reaped during interpreter
    shutdown, which prints the harmless ``Error in sys.excepthook:`` noise.
    """
    cluster = getattr(client, "cluster", None)
    client.close()
    if cluster is not None:
        cluster.close()
