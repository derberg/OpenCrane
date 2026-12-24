"""Auth config model and parser for OpenCrane MCP server."""

from dataclasses import dataclass, field
from pathlib import Path


ALLOWED_TYPES = frozenset({"none", "local", "oauth", "custom"})
ALLOWED_LOCAL_METHODS = frozenset({"token", "password"})

# Keys that only appear inside a single (flat) auth block. Their presence at the
# top level of the ``auth`` mapping marks it as one endpoint's config rather than
# a map of named endpoints. Endpoint names must therefore avoid these words.
_FLAT_AUTH_KEYS = frozenset(
    {"type", "allow_anonymous", "scope_sources", "default_sources", "oidc", "local",
     "access_hint", "skills"}
)


class AuthConfigError(Exception):
    """Raised when the auth block in config.yaml is invalid."""


def load_mapping_data(mapping_file: Path) -> dict:
    """Read config.yaml for the auth layer, failing closed on a parse error.

    A missing file is not an error: it means no auth block, so ``{}`` comes
    back. A file that exists but cannot be parsed raises, because the auth
    block it may hold cannot be read and the server must not start open.

    Raises:
        AuthConfigError: When ``mapping_file`` exists but is not valid YAML.
    """
    if not mapping_file.exists():
        return {}
    import yaml

    try:
        return yaml.safe_load(mapping_file.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        raise AuthConfigError(
            f"cannot parse {mapping_file}: {exc}. The auth settings in this file "
            "cannot be read, so the server will not start. Fix the YAML syntax, or "
            "point MAPPING_FILE at a valid config.yaml"
        ) from exc


def _parse_audiences(raw) -> tuple[str, ...]:
    """Normalize ``oidc.audience`` (a string or list of strings) to a tuple.

    Accepting a list lets one MCP server trust tokens from several front-end
    OAuth clients (e.g. a local-CLI client and a web-app client) — with Dex each
    carries its own client_id as the ``aud`` claim, so the server must accept a
    set of audiences.

    Raises:
        AuthConfigError: If ``raw`` is not a non-empty string or a non-empty list
            of non-empty strings.
    """
    if isinstance(raw, str) and raw:
        return (raw,)
    if isinstance(raw, list) and raw and all(isinstance(a, str) and a for a in raw):
        return tuple(raw)
    raise AuthConfigError(
        "oauth requires oidc.audience to be a non-empty string or list of strings"
    )


def _parse_advertised_scopes(raw) -> tuple[str, ...]:
    """Normalize ``oidc.advertised_scopes`` (absent or a list of strings) to a tuple.

    Args:
        raw: The raw value from the ``oidc:`` block, or None when unset.

    Returns:
        The scopes to publish as ``scopes_supported``, empty when unset.

    Raises:
        AuthConfigError: If ``raw`` is not a list of non-empty strings.
    """
    if raw is None:
        return ()
    if isinstance(raw, list) and all(isinstance(s, str) and s for s in raw):
        return tuple(raw)
    raise AuthConfigError("oidc.advertised_scopes must be a list of non-empty strings")


@dataclass(frozen=True)
class AuthConfig:
    """Parsed and validated auth configuration."""

    type: str = "none"
    oidc_issuer: str | None = None
    oidc_audiences: tuple[str, ...] = ()
    oidc_verify_audience: bool = True
    oidc_advertised_scopes: tuple[str, ...] = ()
    scope_claim: str = "scope"
    scope_sources: dict[str, tuple[str, ...]] = field(default_factory=dict)
    default_sources: tuple[str, ...] = ()
    local_method: str = "token"
    local_scopes: tuple[str, ...] = ()
    allow_anonymous: bool = False
    # Text the tools add after the access note when a source policy may have
    # hidden the answer, for example who grants access. Empty adds nothing.
    access_hint: str = ""
    # Names of the project skills that the endpoint serves. ``None`` means the
    # default: all of them, or none when the endpoint accepts anonymous callers.
    skills: tuple[str, ...] | None = None


def _parse_skill_names(raw) -> tuple[str, ...] | None:
    """Normalize ``skills`` (absent or a list of names) to a tuple.

    Raises:
        AuthConfigError: If ``raw`` is set and is not a list of strings.
    """
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(name, str) for name in raw):
        raise AuthConfigError("skills in an auth entry must be a list of skill names")
    return tuple(raw)


def _parse_access_hint(raw) -> str:
    """Normalize ``access_hint`` (absent or a string) to a stripped string.

    Raises:
        AuthConfigError: If ``raw`` is set and is not a string.
    """
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise AuthConfigError(f"access_hint must be a string, got {type(raw).__name__}")
    return raw.strip()


def parse_auth_config(data: dict, known_sources: set[str]) -> AuthConfig:
    """Parse and validate a single flat ``auth:`` block from config.yaml.

    Kept for backward compatibility and single-endpoint callers. Multi-endpoint
    callers should use :func:`parse_auth_endpoints`.

    Args:
        data: The full parsed config.yaml as a dict.
        known_sources: The set of known source names. When non-empty, any
            source referenced in scope_sources or default_sources that is not
            in this set raises AuthConfigError.

    Returns:
        A frozen AuthConfig instance.

    Raises:
        AuthConfigError: On any validation failure (fail-closed).
    """
    return _parse_auth_entry(data.get("auth") or {}, known_sources)


def parse_auth_endpoints(data: dict, known_sources: set[str]) -> dict[str, AuthConfig]:
    """Parse ``auth`` into a map of endpoint name -> :class:`AuthConfig`.

    Three shapes are supported:

    * **No ``auth`` block (or empty):** ``{"": AuthConfig(type="none")}`` — one
      open endpoint at the root MCP path.
    * **Flat block** (contains any single-block key such as ``type``,
      ``scope_sources``, ``default_sources``, ``oidc`` …): ``{"": <parsed>}`` —
      one endpoint at the root MCP path (unchanged legacy behavior).
    * **Named map** (e.g. ``{public: {...}, private: {...}}``): one entry per
      name, each becoming an endpoint served at ``<root>/<name>``.

    The ``""`` key denotes the root MCP endpoint (single-endpoint modes).
    Endpoint names must not collide with the reserved single-block keys
    (``type``, ``allow_anonymous``, ``scope_sources``, ``default_sources``,
    ``oidc``, ``local``, ``access_hint``, ``skills``); such a name makes the block
    parse as flat instead.

    Raises:
        AuthConfigError: On any validation failure, including invalid endpoint
            names or non-mapping entries (fail-closed).
    """
    auth = data.get("auth") or {}
    if not auth:
        return {"": AuthConfig()}
    if _FLAT_AUTH_KEYS & set(auth):
        # A mapping under an unknown key is a misspelled key or a named endpoint.
        # Reading the block as flat would drop it, and a dropped endpoint can
        # leave an open root endpoint that serves every source, so stop instead.
        unknown = sorted(
            str(k) for k, v in auth.items() if k not in _FLAT_AUTH_KEYS and isinstance(v, dict)
        )
        if unknown:
            flat = ", ".join(sorted(_FLAT_AUTH_KEYS & set(auth)))
            raise AuthConfigError(
                f"auth has single-endpoint keys ({flat}) and unknown keys ({', '.join(unknown)}). "
                "Fix or remove a misspelled key. For named endpoints, move the "
                "single-endpoint keys into each named endpoint"
            )
        return {"": _parse_auth_entry(auth, known_sources)}

    endpoints: dict[str, AuthConfig] = {}
    for name, entry in auth.items():
        if not isinstance(name, str) or not name or not all(
            c.isalnum() or c in "-_" for c in name
        ):
            raise AuthConfigError(
                f"invalid auth endpoint name {name!r}: use letters, digits, '-' or '_'"
            )
        if not isinstance(entry, dict):
            raise AuthConfigError(
                f"auth endpoint {name!r} must be a mapping, got {type(entry).__name__}"
            )
        endpoints[name] = _parse_auth_entry(entry, known_sources)
    return endpoints


def _parse_auth_entry(auth: dict, known_sources: set[str]) -> AuthConfig:
    """Parse and validate one auth block dict into an :class:`AuthConfig`."""
    auth_type = auth.get("type", "none")
    if auth_type not in ALLOWED_TYPES:
        raise AuthConfigError(f"unknown auth type: {auth_type!r}. Allowed: {sorted(ALLOWED_TYPES)}")

    # When true (oauth mode only), a bearer token is validated if present but not
    # required: anonymous callers are allowed and fall through to default_sources.
    allow_anonymous = bool(auth.get("allow_anonymous", False))

    # --- scope_sources ---
    raw_scope_sources = auth.get("scope_sources", {})
    if not isinstance(raw_scope_sources, dict):
        raise AuthConfigError(
            f"scope_sources must be a dict[str, list], got {type(raw_scope_sources).__name__}"
        )
    scope_sources: dict[str, tuple[str, ...]] = {}
    for scope, sources in raw_scope_sources.items():
        if not isinstance(sources, list):
            raise AuthConfigError(
                f"scope_sources[{scope!r}] must be a list of strings, got {type(sources).__name__}"
            )
        for src_name in sources:
            if known_sources and src_name not in known_sources:
                raise AuthConfigError(
                    f"unknown source {src_name!r} in scope_sources (known: {sorted(known_sources)})"
                )
        scope_sources[scope] = tuple(sources)

    # --- default_sources ---
    raw_default_sources = auth.get("default_sources", [])
    if not isinstance(raw_default_sources, list):
        raise AuthConfigError(
            f"default_sources must be a list, got {type(raw_default_sources).__name__}"
        )
    for src_name in raw_default_sources:
        if known_sources and src_name not in known_sources:
            raise AuthConfigError(
                f"unknown source {src_name!r} in default_sources (known: {sorted(known_sources)})"
            )
    default_sources = tuple(raw_default_sources)

    # --- oauth-specific ---
    oidc_issuer: str | None = None
    oidc_audiences: tuple[str, ...] = ()
    oidc_verify_audience = True
    oidc_advertised_scopes: tuple[str, ...] = ()
    scope_claim = "scope"

    if auth_type == "oauth":
        oidc_raw = auth.get("oidc")
        if oidc_raw is not None and not isinstance(oidc_raw, dict):
            raise AuthConfigError("oauth requires oidc to be a mapping")
        oidc_block = oidc_raw or {}
        oidc_issuer = oidc_block.get("issuer")
        if not oidc_issuer:
            raise AuthConfigError("oauth requires oidc.issuer to be set")
        # verify_audience gates the confused-deputy (aud-binding) defense. It
        # defaults to True. Set it to False only for IdPs that cannot stamp the
        # token audience — e.g. Ory Hydra ignores the RFC 8707 `resource`
        # parameter and issues tokens with an empty `aud`. When disabled,
        # oidc.audience becomes optional.
        oidc_verify_audience = bool(oidc_block.get("verify_audience", True))
        raw_audience = oidc_block.get("audience")
        if oidc_verify_audience:
            oidc_audiences = _parse_audiences(raw_audience)
        elif raw_audience is not None:
            oidc_audiences = _parse_audiences(raw_audience)
        scope_claim = oidc_block.get("scope_claim", "scope")  # OIDC-only: read from oidc: block
        # advertised_scopes lands in the RFC 9728 protected-resource metadata as
        # scopes_supported. It is advertised only, never enforced: a client reads
        # it to decide what to ask the IdP for, and some clients send no scope at
        # all when the resource advertises none. Enforcing it instead would reject
        # every token issued before the scope existed.
        oidc_advertised_scopes = _parse_advertised_scopes(oidc_block.get("advertised_scopes"))

    # --- local-specific ---
    local_method = "token"
    local_scopes: tuple[str, ...] = ()

    if auth_type == "local":
        local_block = auth.get("local") or {}
        if not isinstance(local_block, dict):
            raise AuthConfigError(f"auth.local must be a mapping, got {type(local_block).__name__}")
        local_method = local_block.get("method", "token")
        if local_method not in ALLOWED_LOCAL_METHODS:
            raise AuthConfigError(
                f"local.method must be one of {sorted(ALLOWED_LOCAL_METHODS)}, got {local_method!r}"
            )
        raw_scopes = local_block.get("scopes", [])
        local_scopes = tuple(raw_scopes)

    return AuthConfig(
        type=auth_type,
        oidc_issuer=oidc_issuer,
        oidc_audiences=oidc_audiences,
        oidc_verify_audience=oidc_verify_audience,
        oidc_advertised_scopes=oidc_advertised_scopes,
        scope_claim=scope_claim,
        scope_sources=scope_sources,
        default_sources=default_sources,
        local_method=local_method,
        local_scopes=local_scopes,
        allow_anonymous=allow_anonymous,
        access_hint=_parse_access_hint(auth.get("access_hint")),
        skills=_parse_skill_names(auth.get("skills")),
    )
