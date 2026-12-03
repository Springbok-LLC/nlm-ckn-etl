import ipaddress
import json
import os
import random

import structlog
from arango import ArangoClient

_events = structlog.get_logger(__name__)

# Seconds a single request may take before python-arango gives up (its
# default is 60).  Creating the "indexed" ArangoSearch view indexes every
# linked collection before the call returns: 55.7s in v1.8.0-rc.11, over 60s
# (ReadTimeout) in v1.8.0-rc.12, and it grows with the graph.
REQUEST_TIMEOUT = 600


def is_loopback_host(host):
    """Return whether ``host`` is ``localhost`` (any case) or a loopback IP
    literal.  Any other hostname is not loopback; it is never resolved.
    """
    if host.lower() == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    # ``::ffff:127.0.0.1`` is not ``is_loopback`` before Python 3.13
    return addr.is_loopback or bool(
        getattr(addr, "ipv4_mapped", None) and addr.ipv4_mapped.is_loopback
    )


def arango_scheme(host):
    """Return ``ARANGO_DB_SCHEME`` if set, else ``http`` only for loopback.

    The local container serves plain HTTP; any other host defaults to
    ``https`` so root credentials never cross the network in clear.  An
    explicit value is stripped, lowercased, and rejected unless it is
    ``http`` or ``https``, so a typo cannot silently downgrade the
    connection (see ``flows/_common.py``).
    """
    scheme = os.getenv("ARANGO_DB_SCHEME", "").strip().lower()
    if not scheme:
        return "http" if is_loopback_host(host) else "https"
    if scheme not in ("http", "https"):
        raise ValueError(
            f"ARANGO_DB_SCHEME must be http or https, not "
            f"{os.environ['ARANGO_DB_SCHEME']!r}"
        )
    return scheme


def arango_url(scheme, host, port):
    """Return the ArangoDB base URL, bracketing an IPv6 literal ``host``."""
    if ":" in host:
        host = f"[{host}]"
    return f"{scheme}://{host}:{port}"


def _client():
    """Build an ArangoDB client from the environment at call time.

    Connection settings are read from ``ARANGO_DB_SCHEME``/``ARANGO_DB_HOST``/
    ``ARANGO_DB_PORT`` on each call rather than at import, so callers that
    assign the port dynamically (e.g. the Prefect pipeline) connect to the
    live endpoint.  The pipeline always sets the scheme (see
    ``flows/_common.py``); see ``arango_scheme`` for the standalone default.
    """
    host = os.getenv("ARANGO_DB_HOST", "localhost")
    port = os.getenv("ARANGO_DB_PORT", "8529")
    return ArangoClient(
        hosts=arango_url(arango_scheme(host), host, port),
        request_timeout=REQUEST_TIMEOUT,
    )


def _sys_db():
    """Return a handle to the ``_system`` database using the current env."""
    return _client().db(
        "_system", username="root", password=os.getenv("ARANGO_DB_PASSWORD", "")
    )


def create_or_get_database(database_name):
    """Create or get an ArangoDB database.

    Parameters
    ----------
    database_name : str
        Name of the database to create or get

    Returns
    -------
    db : arango.database.StandardDatabase
        Database
    """
    # Create database, if needed
    sys_db = _sys_db()
    if not sys_db.has_database(database_name):
        sys_db.create_database(database_name)
        _events.info("database_created", database=database_name)

    # Connect to database
    db = _client().db(
        database_name, username="root", password=os.getenv("ARANGO_DB_PASSWORD", "")
    )

    return db


def delete_database(database_name):
    """Delete an ArangoDB database.

    Parameters
    ----------
    database_name : str
        Name of the database to delete

    Returns
    -------
    None
    """
    # Delete database, if needed
    sys_db = _sys_db()
    if sys_db.has_database(database_name):
        sys_db.delete_database(database_name)
        _events.warning("database_dropped", database=database_name)


def create_or_get_graph(db, graph_name):
    """Create or get an ArangoDB database graph.

    Parameters
    ----------
    db : arango.database.StandardDatabase
        Database
    graph_name : str
        Name of the graph to create or get

    Returns
    -------
    graph : arango.graph.Graph
        Database graph
    """
    # Create, or get the graph
    if not db.has_graph(graph_name):
        graph = db.create_graph(graph_name)
        _events.info("graph_created", database=db.name, graph=graph_name)
    else:
        graph = db.graph(graph_name)

    return graph


def delete_graph(db, graph_name):
    """Delete an ArangoDB database graph.

    Parameters
    ----------
    db : arango.database.StandardDatabase
        Database
    graph_name : str
        Name of the graph to delete

    Returns
    -------
    None
    """
    # Delete the graph
    if db.has_graph(graph_name):
        db.delete_graph(graph_name)
        _events.warning("graph_dropped", database=db.name, graph=graph_name)


def create_or_get_vertex_collection(graph, vertex_name):
    """Create, or get an ArangoDB database graph vertex collection.

    Parameters
    ----------
    graph : arango.graph.Graph
        Graph
    vertex_name : str
        Name of the vertex collection to create or get

    Returns
    -------
    collection : arango.collection.VertexCollection
        Graph vertex collection
    """
    # Create, or get the vertex collection
    if not graph.has_vertex_collection(vertex_name):
        collection = graph.create_vertex_collection(vertex_name)
        _events.debug(
            "vertex_collection_created", graph=graph.name, collection=vertex_name
        )
    else:
        collection = graph.vertex_collection(vertex_name)

    return collection


def delete_vertex_collection(graph, vertex_name):
    """Delete an ArangoDB database graph vertex collection.

    Parameters
    ----------
    graph : arango.graph.Graph
        Graph
    vertex_name : str
        Name of the vertex collection to delete

    Returns
    -------
    None
    """
    # Delete the vertex collection
    if graph.has_vertex_collection(vertex_name):
        graph.delete_vertex_collection(vertex_name)
        _events.warning(
            "vertex_collection_deleted", graph=graph.name, collection=vertex_name
        )


def create_or_get_edge_collection(graph, from_vertex_name, to_vertex_name):
    """Create, or get an ArangoDB database edge collection from and
    to the specified vertices.

    Parameters
    ----------
    graph : arango.graph.Graph
        Graph
    from_vertex : str
        Name of the vertex collection from which the edge originates
    to_vertex : str
        Name of the vertex collection to which the edge terminates

    Returns
    -------
    collection : arango.collection.EdgeCollection
        Graph edge collection
    collection_name : str
        Name of the edge collection
    """
    # Create, or get the edge collection
    collection_name = f"{from_vertex_name}-{to_vertex_name}"
    if not graph.has_edge_definition(collection_name):
        collection = graph.create_edge_definition(
            edge_collection=collection_name,
            from_vertex_collections=[f"{from_vertex_name}"],
            to_vertex_collections=[f"{to_vertex_name}"],
        )
        _events.debug(
            "edge_definition_created", graph=graph.name, collection=collection_name
        )
    else:
        collection = graph.edge_collection(collection_name)

    return collection, collection_name


def delete_edge_collection(graph, edge_name):
    """Delete an ArangoDB database graph edge definition and collection.

    Parameters
    ----------
    graph : arango.graph.Graph
        Graph
    edge_name : str
        Name of the edge definition and collection to delete

    Returns
    -------
    None
    """
    # Delete the collection
    if graph.has_edge_definition(edge_name):
        graph.delete_edge_definition(edge_name)
        _events.warning(
            "edge_definition_deleted", graph=graph.name, collection=edge_name
        )


def print_summary(database_name):
    """Log the document count of each vertex and edge collection in the named
    database, then the totals.

    Parameters
    ----------
    database_name : str
        Name of the database to summarize

    Returns
    -------
    summary : dict
        Dictionary with "vertex" and "edge" keys, each mapping collection
        names to document counts (sorted alphabetically)
    """
    db = create_or_get_database(database_name)
    vertex_collections = []
    edge_collections = []
    for collection in db.collections():
        if collection["system"]:
            continue
        if collection["type"] == "edge":
            edge_collections.append(collection["name"])
        else:
            vertex_collections.append(collection["name"])

    counts = {}
    for kind, names in (("vertex", vertex_collections), ("edge", edge_collections)):
        counts[kind] = {}
        for name in sorted(names):
            count = db.collection(name).count()
            counts[kind][name] = count
            _events.info(
                "collection_counted",
                database=database_name,
                collection=name,
                kind=kind,
                records_out=count,
            )
    vertex_counts, edge_counts = counts["vertex"], counts["edge"]
    _events.info(
        "database_summary",
        database=database_name,
        vertex_total=sum(vertex_counts.values()),
        edge_total=sum(edge_counts.values()),
    )

    return {"vertex": vertex_counts, "edge": edge_counts}


# Analyzers a search tier may name: those create_analyzers creates, plus
# the ArangoDB built-ins
SEARCH_ANALYZERS = {
    "identity",
    "text_en",
    "n-gram",
    "text_en_no_stem",
    "norm-lower",
    "wildcard-lower",
}


def create_analyzers(database_name):
    """Create n-gram, text, norm, and wildcard analyzers in the named database.

    Parameters
    ----------
    database_name : str
        Name of the database in which to create the analyzers

    Returns
    -------
    None
    """
    db = create_or_get_database(database_name)
    db.create_analyzer(
        name="n-gram",
        analyzer_type="ngram",
        properties={
            "min": 3,
            "max": 4,
            "preserveOriginal": True,
            "streamType": "utf8",
            "startMarker": "",
            "endMarker": "",
        },
        features=["frequency", "position", "norm"],
    )
    db.create_analyzer(
        name="text_en_no_stem",
        analyzer_type="text",
        properties={
            "locale": "en",
            "case": "lower",
            "accent": False,
            "stemming": False,
            "edgeNgram": {
                "min": 3,
                "max": 12,
                "preserveOriginal": True,
            },
        },
        features=["frequency", "position", "norm"],
    )
    # Lowercase without tokenizing, so that a whole identifier such as
    # "UBERON:0002405" is matched regardless of the case typed
    db.create_analyzer(
        name="norm-lower",
        analyzer_type="norm",
        properties={
            "locale": "en",
            "case": "lower",
            "accent": False,
        },
        features=["frequency", "position", "norm"],
    )
    # Index n-grams of the lowercased whole value, so that LIKE matches a
    # prefix or substring of a field regardless of the case typed
    db.create_analyzer(
        name="wildcard-lower",
        analyzer_type="wildcard",
        properties={
            "ngramSize": 3,
            "analyzer": {
                "type": "norm",
                "properties": {
                    "locale": "en",
                    "case": "lower",
                    "accent": False,
                },
            },
        },
        features=["frequency", "position", "norm"],
    )


def delete_analyzers(database_name):
    """Delete n-gram, text, norm, and wildcard analyzers in the named database.

    Parameters
    ----------
    database_name : str
        Name of the database in which to delete the analyzer

    Returns
    -------
    None
    """
    db = create_or_get_database(database_name)
    db.delete_analyzer(f"{database_name}::n-gram", ignore_missing=True)
    db.delete_analyzer(f"{database_name}::text_en_no_stem", ignore_missing=True)
    db.delete_analyzer(f"{database_name}::norm-lower", ignore_missing=True)
    db.delete_analyzer(f"{database_name}::wildcard-lower", ignore_missing=True)


def _field_links(vertex_name, collection_map, search_tiers):
    """Link each searched field of a vertex collection with the analyzers
    of its search tier; fields whose tier is null are not linked.

    Raises ValueError for a field with no search_tier, an unknown tier,
    a tier naming an analyzer not in SEARCH_ANALYZERS, or a field listed
    twice with different tiers.
    """
    fields, tiers = {}, {}
    for d in collection_map["individual_fields"]:
        field = d["field_to_display"]
        if "search_tier" not in d:
            raise ValueError(f"{vertex_name}.{field} has no search_tier")
        tier = d["search_tier"]
        if tiers.setdefault(field, tier) != tier:
            raise ValueError(f"{vertex_name}.{field} has conflicting search tiers")
        if tier is None:
            continue
        if tier not in search_tiers:
            raise ValueError(f"{vertex_name}.{field} has unknown search_tier {tier!r}")
        unknown = set(search_tiers[tier]) - SEARCH_ANALYZERS
        if unknown:
            raise ValueError(
                f"{vertex_name}.{field} search_tier {tier!r} names unknown"
                f" analyzers {sorted(unknown)}"
            )
        fields[field] = {"analyzers": list(search_tiers[tier])}
    return fields


def create_view(database_name, collection_maps_name):
    """Create views in the Evidence and Knowledge graphs in the
    specified database based on the specified collection_maps JSON
    file. Each field is linked with the analyzers its search_tier
    names in the file's search_tiers.

    Parameters
    ----------
    database_name : str
        Name of the database in which to create the views
    collection_maps_name : str
        Name of the JSON file containing a mapping for each vertex
        collection

    Returns
    -------
    None
    """
    # Populate the view properties from the collections map
    with open(collection_maps_name, "r") as fp:
        collection_maps = json.load(fp)
    properties = {
        "writebufferSizeMax": 33554432,
        "id": "74447522",
        "storedValues": [],
        "consolidationPolicy": {
            "type": "tier",
            "segmentsBytesFloor": 2097152,
            "segmentsBytesMax": 5368709120,
            "segmentsMax": 10,
            "segmentsMin": 1,
            "minScore": 0,
        },
        "writebufferActive": 0,
        "links": {},
        "commitIntervalMsec": 1000,
        "consolidationIntervalMsec": 1000,
        "globallyUniqueId": "h1D09A664A5DB/74447522",
        "cleanupIntervalStep": 2,
        "primarySort": [],
        "primarySortCompression": "lz4",
        "writebufferIdle": 64,
    }
    for collection_map in collection_maps["maps"]:
        vertex_name = collection_map[0]
        # TODO: Restructure collection_maps to separate vertices and edges
        if vertex_name in ["edges", "TEST_DOCUMENT_COLLECTION", "TEST_EDGE_COLLECTION"]:
            continue
        properties["links"][vertex_name] = {}
        properties["links"][vertex_name]["analyzers"] = ["identity"]
        properties["links"][vertex_name]["fields"] = _field_links(
            vertex_name, collection_map[1], collection_maps["search_tiers"]
        )
        # Identifier forms of each vertex, matched without regard to case
        properties["links"][vertex_name]["fields"]["_search"] = {
            "analyzers": ["norm-lower"]
        }
        properties["links"][vertex_name]["includeAllFields"] = False
        properties["links"][vertex_name]["storeValues"] = "none"
        properties["links"][vertex_name]["trackListPositions"] = False

    db = create_or_get_database(database_name)
    if database_name == "Cell-KN-Phenotypes":
        # No GO, HsapDv or PATO: excluded from the induced phenotype graph
        # itself (InducedSubgraphFinder.IGNORED_VERTEX_COLLECTIONS), so they
        # are never populated here either (Springbok-LLC/nlm-ckn-etl#119,
        # #155).
        keys = list(properties["links"].keys())
        for key in keys:
            if key not in [
                "BGS",
                "BMC",
                "CHEMBL",
                "CL",
                "CS",
                "CSD",
                "GS",
                "MONDO",
                "NCBITaxon",
                "PUB",
                "PR",
                "RS",
                "UBERON",
            ]:
                del properties["links"][key]

    existing_collections = {c["name"] for c in db.collections()}
    missing = [
        k for k in list(properties["links"].keys()) if k not in existing_collections
    ]
    for key in missing:
        _events.warning("view_link_skipped", collection=key, database=database_name)
        del properties["links"][key]

    db.create_view(
        name="indexed",
        view_type="arangosearch",
        properties=properties,
    )


def delete_view(database_name):
    """Delete views in the Evidence and Knowledge graphs in the
    specified database.

    Parameters
    ----------
    database_name : str
        Name of the database in which to create the views

    Returns
    -------
    None
    """
    db = create_or_get_database(database_name)
    db.delete_view("indexed")


def print_vertex_examples(database_name, graph_name):
    """Log one randomly chosen document of each vertex collection, at DEBUG.

    Parameters
    ----------
    database_name : str
        Name of the database to sample
    graph_name : str
        Name of the graph to create or get

    Returns
    -------
    None
    """
    # Get the database and graph
    db = create_or_get_database(database_name)
    graph = create_or_get_graph(db, graph_name)

    # Collect relevant vertex names
    vertex_names = []
    for collection in db.collections():
        if collection["type"] != "document" or collection["name"][0] == "_":
            continue
        vertex_names.append(collection["name"])

    # Select one vertex randomly
    random.seed(a=0, version=2)
    for vertex_name in sorted(vertex_names):
        vertex_collection = create_or_get_vertex_collection(graph, vertex_name)
        vertex_keys = list(vertex_collection.keys())
        vertex_key = vertex_keys[random.randint(0, vertex_collection.count() - 1)]
        vertex = vertex_collection.get(vertex_key)
        _events.debug("vertex_example", collection=vertex_name, document=vertex)
