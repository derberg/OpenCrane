# Authentication and authorization

The OpenCrane HTTP transport supports two independent layers of access control:

- Authentication controls who can connect. OpenCrane implements it with OAuth 2.1 through the Model Context Protocol (MCP) Python software development kit (SDK). The `auth.type` key selects the mode.
- Authorization controls which sources a caller can retrieve. A mapping from each OAuth scope to a list of source names sets the policy. For the tools that apply it, see [Security notes](#security-notes).

The standard input/output (stdio) transport is always unauthenticated. For the sources that a stdio caller gets, see [Access control over the stdio transport](#access-control-over-the-stdio-transport).

## Choose an authentication mode

The `auth:` block sets the authentication mode. Place it at the top level of the `.opencrane/config.yaml` file.

> [!CAUTION]
> With the default `type: none`, OpenCrane has no authentication. Anyone who can reach the HTTP port can read every source. Before you expose the server on a network, set another type, or index only sources that anyone may read. `default_sources` limits every built-in tool that returns chunks. Custom MCP tools must filter their own output. See [Add custom MCP tools](../README.md#add-custom-mcp-tools).

The following example sets the default mode:

```yaml
# .opencrane/config.yaml
auth:
  type: none          # none | local | oauth | custom  (default: none)
```

The following table lists the values of `type`:

| `type` | Authentication mode |
|--------|---------------------|
| `none` | No authentication. The server accepts every request. This is the default. |
| `local` | Self-hosted OAuth 2.1 authorization server with a browser login form. |
| `oauth` | External identity provider (IdP). OpenCrane acts as an OAuth resource server. |
| `custom` | A `token_verifier` or `auth_provider` hook that you supply in `OpenCraneConfig`. |

---

## Set up the `local` mode with a browser login

In the `local` mode, OpenCrane runs its own OAuth 2.1 authorization server, so you do not need an external identity provider. When an MCP client connects, OpenCrane redirects it to a browser login form. The user signs in once, and the client stores the access token for later requests.

OpenCrane keeps the access tokens that it issues in memory. The tokens do not expire, and OpenCrane issues no refresh tokens. A server restart invalidates every token, so users sign in again. With several server replicas, a token works only on the replica that issued it.

### Choose the login method

The `local.method` key sets what the user enters on the login form. With `token`, the default, the user pastes an access token. With `password`, the user enters a username and a password. The following example sets the login method:

```yaml
auth:
  type: local
  local:
    method: token             # token (default) | password
    scopes: [docs:internal]   # optional; granted to every token this server issues
```

The optional `local.scopes` list sets the scopes of every access token that the login form issues. All users who sign in get the same scopes. Without `local.scopes`, tokens carry no scopes, so `scope_sources` never matches and every caller gets `default_sources`. For both keys, see [Restrict sources by scope](#restrict-sources-by-scope).

### Set the environment variables

OpenCrane reads the credentials from environment variables only, never from the `.opencrane/config.yaml` file. The following table lists the variables:

| Variable | Required for | Description |
|----------|-------------|-------------|
| `PUBLIC_URL` | Always | The server's public base URL, for example `https://docs-mcp.example.com`. OpenCrane uses it as the OAuth issuer URL. It must use HTTPS, as OAuth 2.1 requires. For development, OpenCrane also accepts `http://localhost` and `http://127.0.0.1`. |
| `OPENCRANE_ACCESS_TOKEN` | `method: token` | One or more accepted tokens, separated by commas. |
| `OPENCRANE_LOGIN_USER` | `method: password` | The accepted username. |
| `OPENCRANE_LOGIN_PASS` | `method: password` | The accepted password. |

The following Docker Compose file sets the variables for `method: token`. The comments show the variables for `method: password`:

```yaml
# docker-compose.yml
services:
  docs-mcp:
    image: {OPENCRANE_IMAGE}
    environment:
      PUBLIC_URL: https://docs-mcp.example.com
      OPENCRANE_ACCESS_TOKEN: ${OPENCRANE_ACCESS_TOKEN:?set me}
      # For method: password, set these instead:
      # OPENCRANE_LOGIN_USER: admin
      # OPENCRANE_LOGIN_PASS: ${OPENCRANE_LOGIN_PASS:?set me}
```

### Connect a client

To add the server to Claude Code, run the following command:

```bash
claude mcp add --transport http docs https://docs-mcp.example.com/mcp
```

The client finds that it has no access token and opens the OpenCrane login form in the browser. After the user signs in, the client stores the access token.

---

## Set up the `oauth` mode with an external identity provider

In the `oauth` mode, OpenCrane acts as an OAuth 2.1 resource server, and an external identity provider (IdP) issues the tokens. For example, the IdP can be one of the following:

- Keycloak
- Auth0
- Microsoft Entra ID

OpenCrane accepts JSON Web Tokens (JWT) signed with RS256 or ES256. For each bearer token, OpenCrane checks the following:

- Signature, against the IdP's JSON Web Key Set (JWKS), which OpenCrane finds through the OpenID Connect (OIDC) discovery document of the issuer
- Issuer, in the `iss` claim
- Audience, in the `aud` claim
- Expiry, in the `exp` claim

### Install the `auth` extra

The `oauth` mode needs the `auth` extra, which adds `pyjwt[crypto]` for JWT validation. Without the extra, the `oauth` mode raises an error at startup. To install it, run the following command:

```bash
pip install 'opencrane[auth]'
```

### Connect OpenCrane to the identity provider

The `oidc` block sets the identity provider that issues the tokens. The following example configures the `oauth` mode with authorization by scope:

```yaml
auth:
  type: oauth
  oidc:
    issuer: https://login.example.com/realms/docs   # IdP issuer URL (JWKS discovered from here)
    audience: opencrane-docs                         # Expected `aud` claim; reject tokens not for this resource
    scope_claim: scope                               # JWT claim to read scopes from (default: scope)
    advertised_scopes: [openid]                      # Published as scopes_supported; advertised, never enforced
  scope_sources:
    "docs:public":   [public-docs]
    "docs:internal": [product-a, product-b]
  default_sources: [public-docs]
```

The following table describes the `oidc` fields:

| Field | Required | Description |
|-------|----------|-------------|
| `oidc.issuer` | Yes | The external IdP's issuer URL. |
| `oidc.audience` | Yes, unless `oidc.verify_audience` is `false` | The resource identifier, as a string or a list of strings. Each token's `aud` claim must include one of the values. |
| `oidc.scope_claim` | No | The name of the JWT claim that holds the scopes, as a space-separated string or a list. The default is `scope`. |
| `oidc.verify_audience` | No | Enforces the `aud` check. The default is `true`. See [Disable audience validation](#disable-audience-validation). |
| `oidc.advertised_scopes` | No | Scope names that OpenCrane publishes but never requires. See [Advertise scopes to clients](#advertise-scopes-to-clients). |

For `scope_sources` and `default_sources`, see [Restrict sources by scope](#restrict-sources-by-scope). The `oauth` mode also needs the `PUBLIC_URL` environment variable, as the `local` mode does. The exception is `allow_anonymous: true`, described in [Make authentication optional](#make-authentication-optional).

### Advertise scopes to clients

Some MCP clients request a scope only when the server lists one as `scopes_supported` in its protected-resource metadata, which Request for Comments (RFC) 9728 defines. A client that requests no scope gets no refresh token from an IdP that issues refresh tokens only for the `offline_access` scope. The user then signs in again every time the access token expires.

To publish scopes as `scopes_supported`, list the scopes that a client should request in `oidc.advertised_scopes`. For an example with `openid`, see [Connect OpenCrane to the identity provider](#connect-opencrane-to-the-identity-provider).

A client that needs a refresh token then requests the advertised scope, and adds `offline_access` when the IdP's metadata lists it. OpenCrane does not reject a token that lacks an advertised scope. Tokens issued before you advertised the scope keep working.

Do not list `offline_access` in `advertised_scopes`. The MCP authorization specification says that a protected resource should not advertise it, because a refresh token serves the client session, not the resource.

### Disable audience validation

By default, OpenCrane requires the token's `aud` claim to match `oidc.audience`. This check protects against confused-deputy attacks: a token issued for another service cannot be replayed against this one.

Some IdPs cannot put the audience into the token. For example, Ory Hydra ignores the RFC 8707 `resource` parameter that MCP clients, such as Claude Code, send on the authorization request. Ory Hydra then issues access tokens with an empty `aud`, and OpenCrane rejects every request as `invalid_token`.

> [!CAUTION]
> With `verify_audience: false`, OpenCrane accepts any token that this identity provider issued, including tokens issued for other services. Use it only when the identity provider cannot set the audience. In a custom middleware, reject tokens whose `azp` (authorized party) or `client_id` claim is not your MCP client.

If your IdP cannot set the audience, set `verify_audience: false`. OpenCrane then skips only the audience check and logs a `WARNING` at startup:

```yaml
auth:
  type: oauth
  oidc:
    issuer: https://login.example.com
    verify_audience: false   # The IdP cannot set aud, for example Ory Hydra
```

For the middleware check, see [Authorize requests with custom middleware](#authorize-requests-with-custom-middleware).

### Make authentication optional

By default, the `oauth` mode requires a valid bearer token on every request. A request without a token gets `401`.

> [!CAUTION]
> With `allow_anonymous: true`, anyone can read the sources in `default_sources` without a token. Set `default_sources`, and list only public documentation in it. Without `scope_sources` and `default_sources`, anyone can read every source. OpenCrane still starts, and logs a `WARNING` that names the endpoint. For both keys, see [Restrict sources by scope](#restrict-sources-by-scope).

To make the token optional, set `allow_anonymous: true`:

```yaml
auth:
  type: oauth
  allow_anonymous: true
  oidc:
    issuer: https://login.example.com/realms/docs
    audience: opencrane-docs
  scope_sources:
    "docs:internal": [product-a, product-b]
  default_sources: [public-docs]
```

The following table shows how OpenCrane handles each request when `allow_anonymous` is `true`:

| Request | Result |
|---------|--------|
| With a valid bearer token | Authorized by its scopes, as usual. |
| Without a token, or with an invalid token | Allowed through as an anonymous caller with no scopes. The request resolves to `default_sources`. |

One endpoint then serves public documentation without a login and gives authenticated callers their scoped access. A caller whose token has expired or is invalid gets the anonymous results, and the client does not ask the user to sign in again.

In this mode, `PUBLIC_URL` is not required, and the server publishes no OAuth discovery metadata, so clients cannot find the IdP on their own. Give each authenticated client a token from your IdP, or configure the client with your IdP's authorization endpoint.

---

## Supply your own authentication with the `custom` mode

To use your own authentication code, set `auth.type: custom` in `.opencrane/config.yaml`. Then set `token_verifier` or `auth_provider` on the `Config` class in `.opencrane/extensions.py`. If you set both, OpenCrane uses `auth_provider`.

> [!IMPORTANT]
> If neither hook is set, OpenCrane refuses to start, and the error names both hooks. This also happens when OpenCrane does not load `.opencrane/extensions.py`, for example because the `extensions:` key is missing. To serve the endpoint without authentication, set `type: none` instead.

OpenCrane loads `.opencrane/extensions.py` only when `.opencrane/config.yaml` sets `extensions: extensions.py`. The class in the file must be named `Config`. Instead of the `extensions:` key, the `opencrane serve --config` flag or the `OPENCRANE_CONFIG` environment variable can name your class as `{MODULE}:{CLASS}`.

### Add a token verifier

Set `token_verifier` to an instance of a class that implements the `TokenVerifier` protocol of the MCP SDK (`mcp.server.auth.provider.TokenVerifier`). OpenCrane then runs as a resource server. This hook requires the `PUBLIC_URL` environment variable. The following example sets the hook:

```python
# .opencrane/extensions.py
from opencrane import OpenCraneConfig
from my_package.auth import MyTokenVerifier

class Config(OpenCraneConfig):
    token_verifier = MyTokenVerifier()
```

Your verifier must check that the token was issued for this server. OpenCrane does not compare the `resource` value of the returned `AccessToken` with `PUBLIC_URL`.

### Add an authorization server provider

Set `auth_provider` to an instance of a class that implements the `OAuthAuthorizationServerProvider` protocol of the MCP SDK. OpenCrane adds the OAuth authorization server routes and connects them to your provider. This hook also requires the `PUBLIC_URL` environment variable. The following example sets the hook:

```python
# .opencrane/extensions.py
from opencrane import OpenCraneConfig
from my_package.auth import MyAuthProvider

class Config(OpenCraneConfig):
    auth_provider = MyAuthProvider()
```

The `load_access_token` method of your provider must check that the token was issued for this server.

---

## Restrict sources by scope

The `scope_sources` key maps an OAuth scope name to the list of sources that the scope grants access to. The `default_sources` key sets the sources for callers that match no scope. Both keys are optional. `default_sources` works in every mode, including `none`. `scope_sources` works in every mode whose tokens carry scopes:

- `oauth`
- `custom`
- `local`, when `local.scopes` is set

The following example maps two scopes and sets the sources for callers that match neither:

```yaml
auth:
  type: oauth
  oidc:
    issuer: {ISSUER_URL}
    audience: {AUDIENCE}
  scope_sources:
    "docs:public":   [public-docs]
    "docs:internal": [product-a, product-b]
  default_sources: [public-docs]
```

Source names in `scope_sources` and `default_sources` must match names in the `sources:` block of the same `.opencrane/config.yaml` file. OpenCrane rejects unknown names at startup.

### How OpenCrane resolves the allowed sources

If neither `scope_sources` nor `default_sources` is set, every caller can access all sources. If only `default_sources` is set, every caller gets `default_sources`.

When either key is set, OpenCrane resolves the sources for each request in the following order:

1. OpenCrane reads the caller's scopes from the access token.
2. It combines the sources of all scopes that match a key in `scope_sources`.
3. If no scope matches, OpenCrane uses `default_sources`. If `default_sources` is also absent, the caller gets no results.
4. When the client passes the `source_names` parameter, OpenCrane keeps only the names that are also allowed. The client can narrow the set but never expand it.
5. An empty resulting set returns zero results.

The same allowed set decides which source names the tool list shows to the caller. For what the caller sees, see [Keep source names private](#keep-source-names-private).

---

## Keep source names private

On an endpoint with a source policy, the source names stay private to the callers who may read them. A source policy is a `scope_sources` or `default_sources` key, or a middleware that calls `set_allowed_sources`. OpenCrane applies the following rules:

- The tool list names only the caller's sources. This rule covers the topics in the `search_docs` description and the `source_names` enum. OpenCrane builds the list again for each `tools/list` request, with the source policy of that request. The response has `cacheScope: private` and `ttlMs: 0`, so a client or proxy must not share one caller's list with another caller.
- A source that the caller may not read gets the same answer as a source that does not exist. The answer never confirms that a source name exists.
- An empty answer does not read as missing documentation when the policy hides a source from the caller. Instead of `No results found.`, the tool answers with the following note:

  ```text
  No results. You may not have access to every documentation source, so a missing topic can be an access restriction rather than missing documentation.
  ```

The note also follows the answer in the following cases:

- A `search_docs` request names a source that the policy removes, and the other sources return results. The results come first, then the note in its own content block.
- A lookup tool such as `get_section` finds nothing for the ID that the caller passes. The not-found text comes first, then the note in its own content block.

A caller who may read every configured source gets no note. Without a source policy, every caller reads every source. The tools then list every source and answer an empty search with `No results found.`.

If the source policy fails with an error during a `tools/list` request, the tool list names no sources. Over the stdio transport, a `.opencrane/config.yaml` file that OpenCrane cannot parse does not count as such an error. The stdio caller then gets all sources. See [Access control over the stdio transport](#access-control-over-the-stdio-transport).

### Add your own text to the note

To tell callers how to get access, set `access_hint` on the endpoint's `auth:` entry. OpenCrane adds the text after the note. Without `access_hint`, the note ends after its own sentence. The following example adds a hint to the authenticated endpoint of a deployment:

```yaml
# .opencrane/config.yaml
auth:
  public:
    type: none
    default_sources: [handbook]
    access_hint: Sign in through the /mcp/private endpoint to read the internal documentation.
  private:
    type: oauth
    oidc:
      issuer: {ISSUER_URL}
      audience: {AUDIENCE}
    access_hint: To request access to more sources, ask the documentation team at {ACCESS_REQUEST_URL}.
```

The value must be a string. A flat `auth:` block takes `access_hint` in the same way. In a named `auth:` map, set `access_hint` inside each endpoint. A top-level `access_hint` next to named endpoints stops OpenCrane at startup. Do not name private sources in `access_hint`, because every caller of the endpoint reads it.

### Limits of the per-caller tool list

MCP clients keep the tool list for the whole session. A caller who gets access to a new source during a session can search that source at once. The tool list shows its name only after the client reconnects.

The middleware must call `set_allowed_sources` on every request to the endpoint, `tools/list` included. A middleware that sets the sources only for tool calls makes the tool list fall back to the endpoint's `scope_sources` and `default_sources` policy. Without either key, that tool list names every source. Set `default_sources` on the endpoint as a fallback.

---

## Authorize requests with custom middleware

If `scope_sources` cannot express your authorization logic, write a middleware. For example, the allowed sources might come from one of the following:

- An external service
- A custom header
- A JWT claim

Write the middleware as an Asynchronous Server Gateway Interface (ASGI) application that wraps the OpenCrane application. Add it to the `middleware` list of your `Config` class, which OpenCrane loads as described in [Supply your own authentication with the `custom` mode](#supply-your-own-authentication-with-the-custom-mode). Each entry in the list is a callable `(app) -> asgi_app`. Typically, the entry is a class that stores the wrapped application and implements `async __call__(self, scope, receive, send)`.

OpenCrane runs the entries on every HTTP request, before it validates the token and before the tool handler. The first entry in the list runs first. A middleware declares the permitted source names for the request by calling `set_allowed_sources(...)`.

> [!CAUTION]
> `set_allowed_sources` replaces the source policy of the endpoint that serves the request, including an open endpoint. The following example grants `product-a` and `product-b` to every caller, including callers without a token on a `type: none` endpoint. Check the request path and the caller's token before you grant sources.

The following minimal example grants a fixed set of sources to every caller:

```python
# .opencrane/extensions.py
from opencrane import OpenCraneConfig
from opencrane.mcp.auth.runtime import set_allowed_sources

class SourceAuthorizer:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            set_allowed_sources(["product-a", "product-b"])   # pass [] to permit no sources
        await self.app(scope, receive, send)

class Config(OpenCraneConfig):
    middleware = [SourceAuthorizer]
```

A source set from `set_allowed_sources` replaces the endpoint's `scope_sources` and `default_sources` policy. The client's `source_names` can only narrow that set, and an empty set returns zero results. If no middleware sets a source set, the endpoint's policy applies. The same source set decides which source names the tool list shows to the caller. See [Keep source names private](#keep-source-names-private).

### Resolve sources from an external permissions service

A common pattern has the following steps:

1. Read the caller's bearer token.
2. Ask an external service which sources the caller can see.
3. Cache the answer for each token.

With this pattern, you keep your authorization logic out of OpenCrane. A missing token or a failed lookup sets no source set. The request then falls back to the endpoint's `scope_sources` and `default_sources` policy.

> [!CAUTION]
> Without `scope_sources` or `default_sources` on the endpoint, a request that the middleware does not resolve gets every source. This includes a failed lookup. It also includes every request when OpenCrane does not load your `Config` class. OpenCrane loads the class only through the `extensions:` key in `.opencrane/config.yaml` or the `--config` flag. Set `default_sources` on the endpoint before you rely on this middleware.

The following example implements this pattern:

```python
# .opencrane/extensions.py
import time
import httpx
from opencrane import OpenCraneConfig
from opencrane.mcp.auth.runtime import set_allowed_sources


class PermissionsAuthorizer:
    """Declare allowed sources from an external permissions API, cached per token."""

    API = "https://permissions.example.com/api/allowed-sources"
    TTL = 60  # seconds

    def __init__(self, app):
        self.app = app
        self._cache: dict[str, tuple[float, list[str]]] = {}

    def _bearer(self, headers) -> str | None:
        for name, value in headers:
            if name.lower() == b"authorization" and value[:7].lower() == b"bearer ":
                return value[7:].decode("latin-1").strip()
        return None

    async def _allowed(self, token: str) -> list[str] | None:
        cached = self._cache.get(token)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(self.API, headers={"Authorization": f"Bearer {token}"})
            if resp.status_code != 200:
                return None                      # do not cache failures
            names = list(resp.json().keys())
        except Exception:
            return None
        self._cache[token] = (time.monotonic() + self.TTL, names)
        return names

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            token = self._bearer(scope.get("headers") or [])
            if token:
                names = await self._allowed(token)
                if names is not None:
                    set_allowed_sources(names)   # authenticated caller: permitted sources
                # no token, or a failed lookup: override stays unset, scope_sources/default_sources policy applies
        await self.app(scope, receive, send)


class Config(OpenCraneConfig):
    middleware = [PermissionsAuthorizer]
```

Source names that the service returns must match the names in the `sources:` block of the same `.opencrane/config.yaml` file. A returned name with no matching source matches no chunks.

---

## Serve multiple endpoints with a named `auth:` map

By default, the `auth:` block is a single flat block and produces one MCP endpoint at `/mcp`. To serve several endpoints from one deployment, each with its own authentication, make `auth:` a map of named entries. Each key becomes an endpoint at `/mcp/{NAME}`. Each value is a full `auth:` block and takes the same keys as a flat block, except `allow_anonymous`.

> [!CAUTION]
> A `type: none` endpoint without `default_sources` serves every source to anyone, including sources meant for the authenticated endpoint. OpenCrane still starts, and logs a `WARNING` that names the endpoint. Always set `default_sources` on an open endpoint.

The following example serves an open endpoint and an authenticated endpoint:

```yaml
# .opencrane/config.yaml
auth:
  public:              # served at /mcp/public
    type: none         # open, no login
    default_sources:
      - handbook
      - glossary
  private:             # served at /mcp/private; the 401 challenge lets MCP clients find the IdP
    type: oauth        # requires a valid token
    oidc:
      issuer: https://idp.example.com
      audience: https://docs.example.com/mcp/private
```

This configuration runs one process that serves both `/mcp/public` and `/mcp/private`. A common split is an open endpoint for public documentation and an authenticated endpoint for the content that only signed-in users can see.

Each endpoint reads `scope_sources` and `default_sources` from its own entry. A custom middleware runs on every endpoint. To authorize a request for one endpoint, the middleware can read the request path, such as `/mcp/private`.

For a `type: oauth` endpoint, OpenCrane publishes the protected-resource metadata (RFC 9728) and the `WWW-Authenticate` challenge under the endpoint path. The OAuth resource identifier is `PUBLIC_URL` followed by the endpoint path, for example `https://docs.example.com/mcp/private`. Set `oidc.audience` to that same value.

The following rules and limits apply to named endpoints:

- A missing `auth:` block still means a single endpoint at `/mcp`. So does a flat block with a top-level `type:` or any other single-block key, such as `scope_sources`. A single-block key next to a named endpoint stops OpenCrane at startup. So does a key that OpenCrane does not know and that holds a mapping, inside a flat block.
- Endpoint names can contain letters, digits, `-`, and `_`. A name must not match a reserved single-block key. Otherwise, OpenCrane reads the block as a single flat endpoint. The reserved keys are the following:
  - `type`
  - `allow_anonymous`
  - `scope_sources`
  - `default_sources`
  - `oidc`
  - `local`
  - `access_hint`
  - `skills`
- Named endpoints do not support `allow_anonymous`. If you set it on a named `oauth` entry, OpenCrane refuses to start. On other types, OpenCrane ignores it. For open access, add a `type: none` endpoint.
- A deployment can expose at most one authenticated endpoint, together with any number of `type: none` endpoints. An authenticated endpoint is a `local`, `oauth`, or `custom` endpoint. With two authenticated endpoints, OpenCrane refuses to start.
- Each endpoint lists to each caller only the sources that the caller may read on that endpoint. The list covers the topics and the `source_names` enum of `search_docs`. A `type: none` endpoint with `default_sources` never lists other sources, even when a middleware grants more. See [Keep source names private](#keep-source-names-private).
- All endpoints share one readiness probe at `/health`.

---

## Choose the skills of an endpoint

A project can [serve skills to agents](../README.md#serve-skills-to-agents). The `skills` key of an `auth:` entry names the skills that the endpoint serves. Every name must also be in the top-level `skills:` block, or in the `OPENCRANE_SKILLS_DIR` folder when you [serve skills from a package](../README.md#serve-skills-from-a-package). The following table shows what an endpoint serves:

| Endpoint | Without the `skills` key | With the `skills` key |
|---|---|---|
| `local`, `oauth`, or `custom` | All listed skills | Only the named skills |
| `none`, or `oauth` with `allow_anonymous: true` | No skills, and a `WARNING` in the log | Only the named skills |

The following example serves one skill to anyone and all skills to signed-in callers who may read `product-a`:

```yaml
# .opencrane/config.yaml
skills:
  write-docs:
  internal-release:
    sources: [product-a]      # hidden from callers who may not read product-a
auth:
  public:
    type: none
    default_sources: [handbook]
    skills: [write-docs]
  private:
    type: oauth
    oidc:
      issuer: https://idp.example.com
      audience: https://docs.example.com/mcp/private
    scope_sources:
      "docs:internal": [handbook, product-a]
```

A caller sees a skill with `sources` only when the source policy allows all of these sources. A request for a hidden skill gets the same answer as a request for a skill that does not exist. A skill without `sources` is visible to every caller of the endpoint, so set `sources` on a skill that describes private content.

---

## Access control over the stdio transport

The stdio transport is always unauthenticated. OAuth applies only to the HTTP transport. When you run `opencrane serve --transport stdio`, the server trusts the process environment for credentials, as the MCP specification says. OpenCrane does not run the `middleware` list on the stdio transport.

A stdio caller has no scopes, so the policy of the root endpoint at `/mcp` determines which sources the caller gets. The following rules apply:

- With a flat `auth:` block, the caller gets `default_sources`, and the tool list names only those sources. If neither `scope_sources` nor `default_sources` is set, the caller gets all sources.
- A named `auth:` map has no root endpoint, so the caller gets no results.
- If `.opencrane/config.yaml` contains invalid YAML, OpenCrane logs one `ERROR` that names the file and the parse problem. Until you fix the file, OpenCrane does not apply `default_sources`, and the caller gets all sources. The HTTP transport does not start with such a file.

---

## Security notes

The following notes summarize the security behavior of the HTTP transport:

- By default, the HTTP server listens on all network interfaces. To listen on one interface only, set `MCP_HTTP_HOST`, for example to `127.0.0.1`.
- The HTTP server does not check the `Host` header, so DNS-rebinding protection is off. To turn it on, set `MCP_ALLOWED_HOSTS` to a comma-separated list of the hosts that clients use, for example `docs-mcp.example.com` or `localhost:*`. OpenCrane then rejects requests for other hosts.
- In the `local` mode, `PUBLIC_URL` must use HTTPS outside local development. Credentials come only from environment variables, and token matching uses a constant-time comparison.
- The `oauth` mode rejects tokens that were not issued for `oidc.audience`, which prevents confused-deputy attacks. The exception is `oidc.verify_audience: false`.
- Every built-in tool that returns chunks applies the source policy. For an ID from a source outside the policy, the tool returns the same answer as for an ID that does not exist.
- The tool list names only the sources that the caller may read. A source name outside the caller's policy gets the same answer as a name that does not exist. See [Keep source names private](#keep-source-names-private).
- An open endpoint without `default_sources`, or `allow_anonymous: true` without a source policy, gives anyone every source. OpenCrane starts, and logs a `WARNING` that names the endpoint.
- An endpoint that accepts anonymous callers serves no skills until its `auth:` entry names them. See [Choose the skills of an endpoint](#choose-the-skills-of-an-endpoint).
- Misconfigured authentication fails closed. OpenCrane raises an error at startup and refuses to serve in the following cases:
  - A missing `PUBLIC_URL`
  - Unknown source names
  - A missing `opencrane[auth]` extra
  - `allow_anonymous` on a named `oauth` endpoint
  - More than one authenticated endpoint
  - Invalid YAML in `.opencrane/config.yaml`
  - A `custom` endpoint without a `token_verifier` or `auth_provider` hook
  - An extensions file that the `extensions:` key or `--config` names, but that does not exist
  - A `Config` class that fails to load
  - A skill that is not valid, or that an endpoint names but the `skills:` block or the `OPENCRANE_SKILLS_DIR` folder does not contain
- The error message names the problem and the setting to change.
- Without an `auth:` block, or with `type: none`, OpenCrane starts without authentication. OpenCrane also starts without authentication when `.opencrane/config.yaml` does not exist.
- Without an `extensions:` key or `--config`, OpenCrane does not load your `Config` class and logs no warning. The middleware does not run, and a `custom` endpoint refuses to start.
