"""Select and build the HTTP server auth kwargs from a parsed :class:`AuthConfig`.

This is the single seam between OpenCrane's auth configuration and the MCP SDK's
HTTP app: :func:`build_fastmcp_auth` maps an :class:`AuthConfig` to the keyword
arguments that get splatted into ``streamable_http_app(...)``.

* ``type == "none"``: return ``{}`` — the app is open, no auth routes are mounted.
* ``type == "custom"``: load ``OpenCraneConfig`` via ``load_config(None)`` and read
  ``auth_provider`` / ``token_verifier``.  If ``auth_provider`` is set, wire a
  self-hosted authorization server (requires ``PUBLIC_URL``).  If ``token_verifier``
  is set, wire a resource server (requires ``PUBLIC_URL``).  If neither is set,
  raise :class:`AuthConfigError` (fail-closed: nothing would authenticate).
* ``type == "local"``: build the self-hosted :class:`OpenCraneAuthProvider` and the
  matching :class:`AuthSettings`. Requires ``PUBLIC_URL`` (fail-closed).
* ``type == "oauth"``: OpenCrane is an OAuth 2.0 resource server delegating token
  issuance to an external IdP. Build a :class:`JwtTokenVerifier` and the matching
  :class:`AuthSettings` (``issuer_url`` = the external IdP, ``resource_server_url`` =
  this server's ``PUBLIC_URL``). Requires ``PUBLIC_URL`` (fail-closed).

``build_app`` checks ``"auth_server_provider" in kwargs`` to decide whether to mount
the ``/login`` route.
"""

from __future__ import annotations

import logging
import os
import time

from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions

from opencrane.mcp.auth.config_model import AuthConfig, AuthConfigError
from opencrane.mcp.auth.local_provider import OpenCraneAuthProvider
from opencrane.mcp.auth.oauth_verifier import build_token_verifier

logger = logging.getLogger(__name__)


def build_fastmcp_auth(auth_config: AuthConfig, resource_url_suffix: str = "") -> dict:
    """Return the ``streamable_http_app(...)`` kwargs implementing ``auth_config`` (fail-closed).

    Args:
        auth_config: The parsed auth configuration.
        resource_url_suffix: Path appended to ``PUBLIC_URL`` to form the OAuth
            resource-server identifier for this endpoint (e.g. ``/mcp/private``).
            Empty for a single root endpoint (the resource is ``PUBLIC_URL``
            itself). Only meaningful for ``oauth`` mode; named multi-endpoint
            deployments pass the endpoint's mount path so its RFC 9728 protected-
            resource metadata and ``WWW-Authenticate`` challenge are scoped to it.

    Returns:
        A dict of kwargs to splat into ``streamable_http_app(...)``. Empty for open modes.

    Raises:
        AuthConfigError: For ``local`` or ``oauth`` mode when ``PUBLIC_URL`` is
            unset, for ``custom`` mode when no hook is set, or for ``oauth`` mode when the ``opencrane[auth]`` extra is
            not installed.
    """
    if auth_config.type == "none":
        return {}

    if auth_config.type == "custom":
        from opencrane.cli import load_config
        oc = load_config(None)
        if oc.auth_provider is not None:
            public_url = (os.environ.get("PUBLIC_URL") or "").strip()
            if not public_url:
                raise AuthConfigError(
                    "custom auth with auth_provider requires PUBLIC_URL to be set to "
                    "this server's public base URL (used as the OAuth issuer)"
                )
            return {
                "auth_server_provider": oc.auth_provider,
                "auth": AuthSettings(
                    issuer_url=public_url,
                    resource_server_url=public_url,
                    validate_token_resource=False,
                    client_registration_options=ClientRegistrationOptions(enabled=True),
                ),
            }
        if oc.token_verifier is not None:
            public_url = (os.environ.get("PUBLIC_URL") or "").strip()
            if not public_url:
                raise AuthConfigError(
                    "custom auth with token_verifier requires PUBLIC_URL to be set to "
                    "this server's public base URL (used as the OAuth resource-server identifier)"
                )
            return {
                "token_verifier": oc.token_verifier,
                "auth": AuthSettings(
                    issuer_url=public_url,
                    resource_server_url=public_url,
                    validate_token_resource=False,
                ),
            }
        # Neither hook set: the config asked for auth that nothing provides.
        raise AuthConfigError(
            "auth.type is 'custom' but the loaded Config class sets neither "
            "token_verifier nor auth_provider, so the endpoint would run "
            "unauthenticated. Set one of them in the extensions file that "
            "config.yaml names (extensions: extensions.py) or that --config / "
            "OPENCRANE_CONFIG points at, or use 'type: none' for an open endpoint"
        )

    if auth_config.type == "local":
        public_url = (os.environ.get("PUBLIC_URL") or "").strip()
        if not public_url:
            raise AuthConfigError(
                "local auth requires PUBLIC_URL to be set to this server's public "
                "base URL (used as the OAuth issuer)"
            )
        provider = OpenCraneAuthProvider(
            method=auth_config.local_method,
            scopes=auth_config.local_scopes,
            now=time.time,
        )
        return {
            "auth_server_provider": provider,
            "auth": AuthSettings(
                issuer_url=public_url,
                resource_server_url=public_url,
                validate_token_resource=False,
                client_registration_options=ClientRegistrationOptions(enabled=True),
            ),
        }

    # type == "oauth": resource-server mode — validate external-IdP JWTs.
    if auth_config.allow_anonymous:
        # Optional auth: the endpoint stays open (no RequireAuthMiddleware) and
        # OpenCrane installs OptionalAuthMiddleware (see http_server) to validate
        # a bearer token when one is present. Anonymous callers are allowed and
        # fall through to default_sources.
        logger.info(
            "MCP HTTP auth mode: oauth (allow_anonymous) — token validated if "
            "present, not required"
        )
        return {}

    public_url = (os.environ.get("PUBLIC_URL") or "").strip()
    if not public_url:
        raise AuthConfigError(
            "oauth auth requires PUBLIC_URL to be set to this server's public "
            "base URL (used as the OAuth resource-server identifier)"
        )
    resource_server_url = (
        public_url.rstrip("/") + resource_url_suffix if resource_url_suffix else public_url
    )
    return {
        "token_verifier": build_token_verifier(auth_config),
        "auth": AuthSettings(
            # issuer_url is the external IdP; resource_server_url is THIS endpoint.
            issuer_url=auth_config.oidc_issuer,
            resource_server_url=resource_server_url,
            validate_token_resource=False,
            # No transport-level required_scopes: Layer-2 scope->sources handles
            # content authorization; requiring scopes here would over-restrict.
            required_scopes=None,
        ),
    }
