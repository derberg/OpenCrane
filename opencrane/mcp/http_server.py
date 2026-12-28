"""
HTTP MCP Server for OpenCrane.

Uses the MCP SDK's Streamable HTTP transport in stateless mode, so clients can
call tools immediately without an initialization handshake. The tool handlers and
hand-built JSON schemas from ``opencrane.mcp.server`` are shared with the stdio
transport.

Authentication is selected from the ``auth`` block in config.yaml: ``none`` leaves
the app open, ``local`` mounts a self-hosted OAuth authorization server (with a
``/login`` form) and wraps the MCP endpoint in a 401 challenge.
"""
import asyncio
import contextlib
import json
import os
import logging
import sys
from pathlib import Path
from collections.abc import AsyncIterator

from starlette.responses import JSONResponse, HTMLResponse, RedirectResponse
from starlette.routing import Route
from mcp.server.auth.provider import ProviderTokenVerifier
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import Tool

from opencrane.mcp import schema_viewer
from opencrane.mcp.services.embedding_settings import EmbeddingSettingsMismatch

logger = logging.getLogger(__name__)

_services_ready = False
_milvus_stats = None
# Seconds between attempts to initialize services that failed at startup, for
# example because the Milvus server was not up yet or the collection was missing.
_INIT_RETRY_SECONDS = 5.0


async def init_services():
    """Initialize services so they're ready for requests."""
    global _services_ready, _milvus_stats

    logger.info("Initializing services...")

    try:
        logger.info("   Loading embedding model...")
        from opencrane.mcp.server import get_embeddings_service
        get_embeddings_service()
        logger.info("   Embedding model loaded")

        logger.info("   Connecting to Milvus...")
        from opencrane.mcp.server import get_milvus_service
        milvus = get_milvus_service()
        logger.info("   Milvus connected")

        logger.info("   Loading collection...")
        _milvus_stats = milvus.get_collection_stats()
        row_count = _milvus_stats.get("row_count", 0)
        logger.info(f"   Collection loaded: {row_count} vectors")

        _services_ready = True
        logger.info("All services ready")

    except EmbeddingSettingsMismatch as e:
        # Serving would return poor results without any error, so stop the
        # server instead of reporting "not ready" forever.
        logger.error(f"Failed to initialize services: {e}")
        raise
    except Exception as e:
        logger.error(f"Failed to initialize services: {e}")
        _services_ready = False


class _McpEndpoint:
    """One MCP endpoint: its tools, its authentication and its HTTP routes.

    Tools are registered once at startup, when no caller is known, so the
    ``search_docs`` topics and ``source_names`` enum are rebuilt on every
    ``tools/list`` request. The project middleware and the auth middleware run
    before the request reaches the SDK, so ``resolve_allowed_sources`` sees the
    same caller here as in the tool call. The list is the caller's sources
    within the endpoint-wide limit from :func:`_advertised_source_keys`.
    """

    def __init__(self, path, *, lifespan, endpoint_source_keys=None, auth_kwargs=None):
        from opencrane.mcp.server import create_mcp_server

        self._path = path
        self._endpoint_source_keys = endpoint_source_keys
        self._auth_kwargs = auth_kwargs or {}
        self._auth_server_provider = self._auth_kwargs.get("auth_server_provider")
        self._tools: dict = {}
        self._routes: list[Route] = []
        self._server = create_mcp_server(
            self.list_tools, self.call_tool, validate_input=False, lifespan=lifespan
        )

    def add_tool(self, tool: Tool, handler) -> None:
        self._tools[tool.name] = (tool, handler)

    def add_skills(self, skills) -> None:
        from opencrane.mcp.skills import add_skills

        add_skills(self._server, skills, schema_viewer.extensions())

    def add_route(self, path, handler, methods) -> None:
        """Serve an HTTP route next to the MCP endpoint, without authentication."""
        self._routes.append(Route(path, handler, methods=methods))

    async def list_tools(self) -> list[Tool]:
        from opencrane.mcp import server as s

        keys = s._caller_source_keys()
        if self._endpoint_source_keys is not None:
            limit = self._endpoint_source_keys
            if keys is None:
                keys = limit
            else:
                caller = set(keys)
                keys = [k for k in limit if k in caller]
        return [
            s._build_search_tool(keys) if name == "search_docs" else tool
            for name, (tool, _handler) in self._tools.items()
        ]

    async def call_tool(self, name: str, arguments: dict) -> list:
        if name not in self._tools:
            raise ValueError(f"Unknown tool: {name}")
        return await self._tools[name][1](arguments)

    @property
    def session_manager(self):
        """The SDK session manager. It exists after :meth:`streamable_http_app`."""
        return self._server.session_manager

    def streamable_http_app(self):
        """Build the Starlette app that serves this endpoint.

        Raises:
            AuthConfigError: When authentication is configured but nothing
                verifies tokens. The SDK would serve such an endpoint openly.
        """
        from opencrane.mcp.auth.config_model import AuthConfigError

        auth_kwargs = dict(self._auth_kwargs)
        if self._auth_server_provider is not None:
            auth_kwargs["token_verifier"] = ProviderTokenVerifier(self._auth_server_provider)
        if auth_kwargs and auth_kwargs.get("token_verifier") is None:
            raise AuthConfigError(
                f"authentication is configured for {self._path}, but no token verifier is "
                "set, so the endpoint would accept every request"
            )
        return self._server.streamable_http_app(
            streamable_http_path=self._path,
            stateless_http=True,
            transport_security=_transport_security(),
            custom_starlette_routes=self._routes,
            **auth_kwargs,
        )


def _register(mcp, name, description, input_schema, handler):
    """Register a tool handler with its hand-built schema."""
    from opencrane.mcp import server as s

    builtin = name in s.BUILTIN_TOOL_NAMES
    build = s._builtin_tool if builtin else Tool
    mcp.add_tool(build(name=name, description=description, input_schema=input_schema), handler)


async def health_handler(_request):
    """Readiness probe reflecting whether the instance can actually serve a query.

    Until services finish loading, report ``initializing`` (503). Once ready,
    delegate to the honest ``compute_health`` check: ``unhealthy`` fails the
    probe (503); ``degraded`` still serves, so it stays 200.
    """
    if not _services_ready:
        return JSONResponse(
            {"status": "initializing", "services": "loading"},
            status_code=503,
        )

    from opencrane.mcp.server import compute_health
    payload = await compute_health()
    status_code = 503 if payload["status"] == "unhealthy" else 200
    return JSONResponse(payload, status_code=status_code)


def _advertised_source_keys(auth_config):
    """The most source names an endpoint may list in its ``search_docs`` tool.

    An open endpoint (``type: none``) that restricts anonymous callers to a fixed
    ``default_sources`` set lists at most those, so a public endpoint does not
    expose the names of private topics served on another endpoint. For every
    other endpoint this returns ``None`` (no endpoint-wide limit), and
    :class:`_McpEndpoint` narrows the list to each caller's own sources
    on every ``tools/list`` request.
    """
    if auth_config.type == "none" and auth_config.default_sources:
        from opencrane.mcp.server import _get_source_keys

        permitted = set(auth_config.default_sources)
        return [key for key in _get_source_keys() if key in permitted]
    return None


def _register_tools(mcp, source_keys=None):
    """Register the same tool set the stdio transport advertises via list_tools().

    ``source_keys`` scopes the ``search_docs`` topics and ``source_names`` enum to
    a single endpoint's sources; ``None`` advertises all.
    """
    from opencrane.mcp import server as s

    search_tool = s._build_search_tool(source_keys)
    _register(mcp, "search_docs", search_tool.description,
              search_tool.input_schema, s.search_docs)
    _register(mcp, "health", s.HEALTH_TOOL_DESCRIPTION,
              s.HEALTH_TOOL_SCHEMA, s.health_check)

    if s._has_list_item_chunks():
        _register(mcp, "get_list_members", s.GET_LIST_MEMBERS_TOOL_DESCRIPTION,
                  s.GET_LIST_MEMBERS_TOOL_SCHEMA, s.get_list_members)

    if s._has_table_row_chunks():
        _register(mcp, "get_table_members", s.GET_TABLE_MEMBERS_TOOL_DESCRIPTION,
                  s.GET_TABLE_MEMBERS_TOOL_SCHEMA, s.get_table_members)

    if s._has_yaml_chunks():
        _register(mcp, "get_yaml_definition", s.GET_YAML_DEFINITION_TOOL_DESCRIPTION,
                  s.GET_YAML_DEFINITION_TOOL_SCHEMA, s.get_yaml_definition)

    has_prose_navigation = s._has_prose_navigation()
    if has_prose_navigation:
        _register(mcp, "get_section", s.GET_SECTION_TOOL_DESCRIPTION,
                  s.GET_SECTION_TOOL_SCHEMA, s.get_section)

    if (s._has_yaml_chunks() or s._has_list_item_chunks() or s._has_table_row_chunks()
            or has_prose_navigation):
        _register(mcp, "get_metadata_schema", s.GET_METADATA_SCHEMA_TOOL_DESCRIPTION,
                  s.GET_METADATA_SCHEMA_TOOL_SCHEMA, s.get_metadata_schema)

    if schema_viewer.available():
        mcp.add_tool(schema_viewer.tool(), schema_viewer.show_schema)

    # Project-defined tools (OpenCraneConfig.extra_tools); a name colliding with
    # a built-in raises here, so the server fails at startup.
    for tool, handler in s.load_extra_tools().values():
        _register(mcp, tool.name, tool.description, tool.input_schema, handler)


def _load_auth_config():
    """Read the ``auth`` block from config.yaml the same way runtime.py does.

    Reads the path in ``MAPPING_FILE`` (default ``.opencrane/config.yaml``); a
    missing file is treated as empty config (open app), and an unparseable one
    raises :class:`AuthConfigError` so the server does not start unprotected.
    """
    from opencrane.mcp.auth.config_model import load_mapping_data, parse_auth_config
    from opencrane.mcp.server import _get_source_keys

    mapping_file = Path(os.environ.get("MAPPING_FILE", ".opencrane/config.yaml"))
    data = load_mapping_data(mapping_file)

    return parse_auth_config(data, set(_get_source_keys()))


def _load_auth_endpoints():
    """Read the ``auth`` block as a map of endpoint name -> AuthConfig.

    Same file-reading contract as :func:`_load_auth_config`, but returns the
    multi-endpoint view (``{"": cfg}`` for absent/flat auth, one entry per name
    for a named map).
    """
    from opencrane.mcp.auth.config_model import load_mapping_data, parse_auth_endpoints
    from opencrane.mcp.server import _get_source_keys

    mapping_file = Path(os.environ.get("MAPPING_FILE", ".opencrane/config.yaml"))
    data = load_mapping_data(mapping_file)

    return parse_auth_endpoints(data, set(_get_source_keys()))


class _EndpointRoutingMiddleware:
    """Record which named endpoint serves each request (multi-endpoint mode).

    Reads the request path and sets the current endpoint name via
    ``set_current_endpoint`` so the search path resolves that endpoint's own
    access policy. Matches the longest ``/mcp/<name>`` prefix; anything else
    (``/health``, well-known metadata, unmatched) resolves to the root ``""``.
    """

    def __init__(self, app, endpoint_names):
        self.app = app
        # Longest names first so e.g. "team-a" is preferred over a shorter prefix.
        self._names = sorted((n for n in endpoint_names if n), key=len, reverse=True)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            from opencrane.mcp.auth.runtime import set_current_endpoint

            path = scope.get("path", "")
            name = ""
            for candidate in self._names:
                if path == f"/mcp/{candidate}" or path.startswith(f"/mcp/{candidate}/"):
                    name = candidate
                    break
            set_current_endpoint(name)
        await self.app(scope, receive, send)


async def _retry_init_until_ready() -> None:
    """Retry ``init_services`` every ``_INIT_RETRY_SECONDS`` until the services are ready.

    A settings mismatch found on a retry is logged by ``init_services`` and
    retried like any other failure, so ``/health`` keeps reporting not ready.
    """
    while not _services_ready:
        await asyncio.sleep(_INIT_RETRY_SECONDS)
        try:
            await init_services()
        except EmbeddingSettingsMismatch:
            pass


def _combined_lifespan(mcps):
    """Lifespan that initializes services and runs every endpoint's session manager.

    A settings mismatch at startup stops the app. Any other failure leaves the
    services not ready, and a background task retries until they are.
    """

    @contextlib.asynccontextmanager
    async def _life(_app):
        await init_services()
        retry = None if _services_ready else asyncio.create_task(_retry_init_until_ready())
        try:
            async with contextlib.AsyncExitStack() as stack:
                for mcp in mcps:
                    await stack.enter_async_context(mcp.session_manager.run())
                yield
        finally:
            if retry is not None:
                retry.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await retry

    return _life


def _build_multi_endpoint_app(endpoints):
    """Compose one ASGI app serving each named endpoint at ``/mcp/<name>``.

    Each endpoint gets its own SDK server (its own auth wiring, so a
    ``type: oauth`` endpoint issues a 401 challenge while a ``type: none`` one
    stays open). Their routes and middleware are merged into a single Starlette
    app. The SDK emits absolute route paths (including RFC 9728 well-known
    metadata), so merging keeps every path consistent, whereas mounting would
    double the prefix. A combined lifespan runs each endpoint's session manager,
    and ``_EndpointRoutingMiddleware`` tags each request with its endpoint name.
    """
    from starlette.applications import Starlette

    from opencrane.mcp.auth.config_model import AuthConfigError

    mcps = []
    routes = []
    middleware = []
    authenticated = []  # endpoints whose auth is a GLOBAL (app-level) middleware
    for name, cfg in endpoints.items():
        if cfg.type == "oauth" and cfg.allow_anonymous:
            raise AuthConfigError(
                f"auth endpoint {name!r}: allow_anonymous is not supported for named "
                "endpoints — use a 'type: none' endpoint for open access and a strict "
                "'type: oauth' endpoint for authenticated access"
            )
        path = f"/mcp/{name}"
        mcp, _ = _build_mcp(cfg, path, _noop_lifespan, resource_url_suffix=path)
        sub_app = mcp.streamable_http_app()
        _advertise_scopes(sub_app.routes, cfg.oidc_advertised_scopes)
        routes.extend(sub_app.routes)
        # An authenticating endpoint (oauth resource server, or local/custom self-
        # hosted auth) contributes app-level AuthenticationMiddleware; the 401 gate
        # itself is per-route. Such endpoints also register fixed auth routes.
        if sub_app.user_middleware:
            authenticated.append(name)
            middleware.extend(sub_app.user_middleware)
        mcps.append(mcp)

    # The SDK attaches authentication as GLOBAL middleware that Starlette runs on
    # every route; it cannot be scoped per-endpoint once routes are merged. With two
    # such endpoints the last-declared verifier would reject the others' valid tokens,
    # and self-hosted modes would also collide on their fixed auth routes. So only one
    # authenticated endpoint (oauth/local/custom) is supported per deployment.
    if len(authenticated) > 1:
        raise AuthConfigError(
            f"multiple authenticated endpoints {authenticated} each need per-request "
            "authentication, which cannot be isolated when endpoints share one deployment "
            "— expose at most one authenticated endpoint (e.g. one 'type: oauth') and pair "
            "it with 'type: none' endpoints for open access"
        )

    # Single open readiness probe, shared across endpoints.
    routes.append(Route("/health", health_handler, methods=["GET"]))

    parent = Starlette(
        routes=routes,
        middleware=middleware,
        lifespan=_combined_lifespan(mcps),
    )
    return _EndpointRoutingMiddleware(parent, list(endpoints))


def _register_login_route(mcp, provider, method):
    """Mount the ``/login`` GET (form) + POST (credential submit) custom route."""
    from opencrane.mcp.auth.local_provider import render_login_form

    async def _login(request):
        if request.method == "GET":
            request_id = request.query_params.get("request_id", "")
            return HTMLResponse(render_login_form(request_id, method))

        form = await request.form()
        request_id = form.get("request_id", "")
        if method == "token":
            submitted = form.get("token", "")
        else:
            submitted = (form.get("username", ""), form.get("password", ""))
        try:
            redirect_url = provider.complete_login(request_id, submitted)
        except ValueError as exc:
            return HTMLResponse(
                render_login_form(request_id, method, error=str(exc)),
                status_code=401,
            )
        return RedirectResponse(redirect_url, status_code=302)

    mcp.add_route("/login", _login, methods=["GET", "POST"])


@contextlib.asynccontextmanager
async def _noop_lifespan(_server) -> AsyncIterator[None]:
    """SDK server lifespan that does nothing.

    The SDK runs it once per endpoint. Services are shared between endpoints, so
    the ASGI app's lifespan (:func:`_combined_lifespan`) initializes them instead.
    """
    yield


def _transport_security() -> TransportSecuritySettings:
    """Host allow-list for the Streamable HTTP transport.

    The MCP SDK auto-enables DNS-rebinding protection with a localhost-only
    allow-list whenever its host setting is loopback (its default). Behind a real
    hostname or reverse proxy (Docker, Cloud Run, ...) that rejects every request
    with ``421 Invalid Host header``. The HTTP transport exists to be reached
    remotely, so disable the check by default and let operators opt back in with
    ``MCP_ALLOWED_HOSTS`` (comma-separated ``host[:port]`` patterns).
    """
    hosts = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if hosts:
        origins = [f"https://{h}" for h in hosts] + [f"http://{h}" for h in hosts]
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=hosts,
            allowed_origins=origins,
        )
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


def _build_mcp(auth_config, streamable_http_path, life, resource_url_suffix=""):
    """Construct the server with tools + auth for one endpoint.

    Returns ``(mcp, auth_kwargs)``. ``auth_kwargs`` lets callers tell whether a
    self-hosted auth provider (``/login``) was mounted. ``streamable_http_path``
    is where this endpoint's MCP transport is served; ``resource_url_suffix`` is
    passed through to the OAuth wiring so the resource identifier matches the path.
    """
    from opencrane.mcp.auth.wiring import build_fastmcp_auth
    from opencrane.mcp.skills import endpoint_skills

    auth_kwargs = build_fastmcp_auth(auth_config, resource_url_suffix=resource_url_suffix)
    logger.info(f"MCP HTTP auth mode ({streamable_http_path}): {auth_config.type}")

    source_keys = _advertised_source_keys(auth_config)
    mcp = _McpEndpoint(
        streamable_http_path,
        lifespan=life,
        endpoint_source_keys=source_keys,
        auth_kwargs=auth_kwargs,
    )
    _register_tools(mcp, source_keys=source_keys)
    mcp.add_skills(endpoint_skills(auth_config, streamable_http_path))

    if "auth_server_provider" in auth_kwargs:
        _register_login_route(
            mcp, auth_kwargs["auth_server_provider"], auth_config.local_method
        )

    return mcp, auth_kwargs


def build_app() -> _McpEndpoint:
    """Build the MCP endpoint with the OpenCrane tools registered and a /health route.

    The auth mode is read from config.yaml and passed to the SDK's HTTP app.
    In ``local`` mode a self-hosted OAuth authorization server plus a ``/login`` form
    are mounted and the MCP endpoint is wrapped in a 401 challenge.

    This is the single-endpoint app served at ``/mcp`` (the default, and the shape
    for a legacy flat ``auth:`` block). Multi-endpoint deployments compose several
    per-endpoint apps in :func:`build_asgi_app` instead.
    """
    auth_config = _load_auth_config()
    mcp, _ = _build_mcp(auth_config, "/mcp", _noop_lifespan)

    # Open, unauthenticated readiness probe — uses the honest compute_health check.
    mcp.add_route("/health", health_handler, methods=["GET"])

    return mcp


_PROTECTED_RESOURCE_PREFIX = "/.well-known/oauth-protected-resource"


def _advertise_scopes(routes, scopes) -> None:
    """Publish ``scopes_supported`` in the protected-resource metadata, in place.

    The SDK builds that metadata from ``AuthSettings.required_scopes``, which it
    also hands to ``RequireAuthMiddleware`` as the scopes every request must
    carry. Advertising through that field would therefore reject every token
    lacking the scope, so this rewrites the metadata response instead and leaves
    enforcement alone. The endpoint stays the source of truth for every other
    field: only ``scopes_supported`` is added.

    Advertising matters because some MCP clients take the scope they request
    from this document alone. A client that finds none sends no ``scope`` at
    all, and an IdP that issues refresh tokens only for ``offline_access`` then
    never issues one, so the user signs in again whenever the access token
    expires.

    Args:
        routes: The route list to patch, modified in place.
        scopes: Scope names to advertise. Empty leaves the routes untouched.
    """
    if not scopes:
        return

    for route in routes:
        if getattr(route, "path", "").startswith(_PROTECTED_RESOURCE_PREFIX):
            route.app = _ScopesSupported(route.app, tuple(scopes))


class _ScopesSupported:
    """ASGI wrapper adding ``scopes_supported`` to a JSON metadata response.

    The route it wraps is an ASGI app rather than a request handler, because
    the SDK wraps the metadata endpoint in CORS middleware. So this buffers the
    response, rewrites the JSON body, and corrects ``content-length``. Anything
    that is not a JSON body — a CORS preflight, an error page — passes through.
    """

    def __init__(self, app, scopes: tuple[str, ...]):
        self.app = app
        self.scopes = scopes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start: dict | None = None
        chunks: list[bytes] = []

        async def capture(message):
            nonlocal start
            if message["type"] == "http.response.start":
                start = message
                return  # hold it back: the body decides the final content-length
            if message["type"] != "http.response.body":
                await send(message)
                return
            chunks.append(message.get("body", b""))
            if message.get("more_body"):
                return
            await self._flush(start, b"".join(chunks), send)

        await self.app(scope, receive, capture)

    async def _flush(self, start, body: bytes, send) -> None:
        """Send the buffered response, with the scopes added when it is JSON."""
        try:
            payload = json.loads(body)
            payload["scopes_supported"] = list(self.scopes)
            body = json.dumps(payload).encode()
        except (TypeError, ValueError):
            pass  # not a JSON object: leave the response exactly as it was
        headers = [
            (key, value)
            for key, value in start["headers"]
            if key.lower() != b"content-length"
        ]
        headers.append((b"content-length", str(len(body)).encode()))
        await send({**start, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def _warn_open_endpoints(endpoints) -> None:
    """Log a warning for each anonymous endpoint that serves every source.

    An endpoint is anonymous when it is a named ``type: none`` endpoint or uses
    ``oauth`` with ``allow_anonymous: true``. Without ``scope_sources`` or
    ``default_sources`` its policy allows every source, so anyone who can reach
    the endpoint reads every indexed source. That can be intended, so the server
    still starts.
    """
    for name, cfg in endpoints.items():
        anonymous = (cfg.type == "oauth" and cfg.allow_anonymous) or (
            name != "" and cfg.type == "none"
        )
        if anonymous and not cfg.scope_sources and not cfg.default_sources:
            path = f"/mcp/{name}" if name else "/mcp"
            logger.warning(
                f"auth endpoint {path} accepts anonymous callers and sets neither "
                "scope_sources nor default_sources, so it serves every indexed source "
                "to anyone. Set default_sources to the sources that anyone may read"
            )


def _missing_extensions_file() -> Path | None:
    """Return the extensions file that the configuration names but that does not exist.

    The file comes from a path in ``OPENCRANE_CONFIG`` (``--config``) or from the
    ``extensions`` key in ``.opencrane/config.yaml``. ``load_config`` falls back to
    the base Config class when that file is missing, which would drop its
    middleware and auth hooks without a word. Returns ``None`` when no file is
    named, the value is a ``module:Class`` import path, or the file exists.

    Raises:
        AuthConfigError: When ``.opencrane/config.yaml`` cannot be parsed. The CLI
            reads the ``extensions`` key from that file even when ``MAPPING_FILE``
            points elsewhere, and would otherwise drop the key without a word.
    """
    config_arg = os.environ.get("OPENCRANE_CONFIG")
    if config_arg:
        if ":" in config_arg:
            return None
        path = Path(config_arg)
    else:
        from opencrane.mcp.auth.config_model import load_mapping_data

        extensions = load_mapping_data(Path(".opencrane/config.yaml")).get("extensions")
        if not extensions:
            return None
        path = Path(".opencrane") / extensions
    return None if path.exists() else path


def build_asgi_app():
    """Build the ASGI app for the configured MCP endpoint(s).

    A single root endpoint (absent or flat ``auth:`` block) is served at ``/mcp``,
    exactly as before: for ``oauth`` mode with ``allow_anonymous: true`` the app is
    left open (no ``RequireAuthMiddleware``) and wrapped in
    :class:`OptionalAuthMiddleware`, which validates a bearer token if present but
    never rejects a tokenless request.

    A named ``auth`` map produces one endpoint per name at ``/mcp/<name>``, composed
    by :func:`_build_multi_endpoint_app`.

    In both shapes, project-supplied ASGI middleware from ``OpenCraneConfig.middleware``
    is applied as the outermost layers.

    Raises:
        AuthConfigError: When the auth configuration cannot be read or is
            invalid, or when the project Config class is named but missing or
            fails to load (fail-closed).
    """
    endpoints = _load_auth_endpoints()
    if set(endpoints) == {""}:
        mcp = build_app()
        asgi_app = mcp.streamable_http_app()
        # Initialize services at startup, so /health turns ready without an MCP
        # request and an embedding settings mismatch stops the server.
        asgi_app.router.lifespan_context = _combined_lifespan([mcp])
        auth_config = endpoints[""]
        _advertise_scopes(asgi_app.routes, auth_config.oidc_advertised_scopes)
        if auth_config.type == "oauth" and auth_config.allow_anonymous:
            from opencrane.mcp.auth.oauth_verifier import build_token_verifier
            from opencrane.mcp.auth.optional_auth import OptionalAuthMiddleware

            asgi_app = OptionalAuthMiddleware(asgi_app, build_token_verifier(auth_config))
    else:
        asgi_app = _build_multi_endpoint_app(endpoints)
    _warn_open_endpoints(endpoints)

    # Apply project-supplied ASGI middleware as the OUTERMOST layers, so they run
    # first and can call set_allowed_sources() before the tool executes. The first
    # entry becomes the outermost wrapper. A missing/empty list is a no-op. A Config
    # class that is named but missing, or fails to load, stops the server: it may
    # hold the authorization middleware, so starting without it would fail open.
    from opencrane.mcp.auth.config_model import AuthConfigError

    missing = _missing_extensions_file()
    if missing is not None:
        raise AuthConfigError(
            f"the extensions file {missing} does not exist, so the middleware and auth "
            "hooks it defines cannot load and the server will not start. Create the "
            "file, or fix the extensions key in config.yaml or the --config / "
            "OPENCRANE_CONFIG value"
        )
    try:
        from opencrane.cli import load_config

        middleware = getattr(load_config(None), "middleware", []) or []
    except Exception as exc:
        raise AuthConfigError(
            f"cannot load the project Config class: {exc}. The server will not start "
            "without the middleware that the Config class may define. Fix the "
            "extensions file that config.yaml names, or the --config / "
            "OPENCRANE_CONFIG value"
        ) from exc
    for mw in reversed(middleware):
        asgi_app = mw(asgi_app)

    return asgi_app


# Module-level Starlette ASGI app served by main().
app = build_asgi_app()


async def main():
    import uvicorn
    port = int(os.environ.get("MCP_HTTP_PORT", 8000))
    host = os.environ.get("MCP_HTTP_HOST", "0.0.0.0")
    logger.info(f"Starting MCP HTTP server on http://{host}:{port}")
    for name in _load_auth_endpoints():
        mcp_path = "/mcp" if name == "" else f"/mcp/{name}"
        logger.info(f"  MCP endpoint:  http://{host}:{port}{mcp_path}")
    logger.info(f"  Health check:  http://{host}:{port}/health")
    config = uvicorn.Config(app, host=host, port=port)
    server = uvicorn.Server(config)
    await server.serve()
    # A failed startup (for example an embedding settings mismatch raised by the
    # lifespan) makes serve() return without starting; exit non-zero for it.
    if not server.started:
        logger.error("MCP HTTP server failed to start")
        sys.exit(1)
