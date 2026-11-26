# Keycloak device sign-in and access tokens

These commands use `jq` and assume Keycloak is serving HTTPS on port `8443` with
an `mkcert` certificate. See [Start local Keycloak](./SETUP.md#start-local-keycloak-macos).
In the `brsma` realm, use a public `brsma-cli` client with
**OAuth 2.0 Device Authorization Grant** enabled.

Assign `accounts:write` as an optional scope on `brsma-cli` and restrict it to a
role granted only to authorized users. In a single-tenant development realm,
that scope can map the `brsma-api` audience and an isolated development UUID to
the `tenant_id` claim. If you request only `openid` to diagnose sign-in, that
token cannot create accounts.

## Get an access token with curl

For account creation, request a fresh sign-in link with `accounts:write`:

```bash
OIDC_URL="https://localhost:8443/realms/brsma/protocol/openid-connect"
CA_CERT="$(mkcert -CAROOT)/rootCA.pem"

DEVICE_RESPONSE=$(curl -sS --cacert "$CA_CERT" "$OIDC_URL/auth/device" \
  --data-urlencode 'client_id=brsma-cli' \
  --data-urlencode 'scope=openid accounts:write')

printf '%s\n' "$DEVICE_RESPONSE" | jq -r '.verification_uri_complete // .error'
```

Open the printed link, sign in as a `brsma` realm user, and wait for Keycloak to
confirm approval. Then exchange the device code in the **same terminal**:

```bash
DEVICE_CODE=$(printf '%s\n' "$DEVICE_RESPONSE" | jq -er '.device_code')

TOKEN_RESPONSE=$(curl -sS --cacert "$CA_CERT" "$OIDC_URL/token" \
  --data-urlencode 'grant_type=urn:ietf:params:oauth:grant-type:device_code' \
  --data-urlencode 'client_id=brsma-cli' \
  --data-urlencode "device_code=$DEVICE_CODE")

API_TOKEN=$(printf '%s\n' "$TOKEN_RESPONSE" | jq -r '.access_token // empty')
REFRESH_TOKEN=$(printf '%s\n' "$TOKEN_RESPONSE" | jq -r '.refresh_token // empty')
printf '%s\n' "$TOKEN_RESPONSE" |
  jq -r 'if .access_token then "Access token received" else .error end'
unset TOKEN_RESPONSE
```

Do not print either token or save it in `api.env`.

- `authorization_pending`: finish approving the current link before retrying
  the exchange.
- `invalid_grant` or `expired_token`: request a fresh link, approve the new
  request, and exchange its new device code. Do not reuse the old link.

For local development only, `brsma-cli` can use a 24-hour access token:
set **Clients > brsma-cli > Advanced > Access Token Lifespan** to **1 day**
and **Realm settings > Sessions > SSO Session Max** to **25 hours**. The longer
session maximum gives a fresh session enough time for a full 24-hour token.
Existing tokens keep their original expiration. To verify a new token's
lifetime without printing the token, run
`printf '%s\n' "$TOKEN_RESPONSE" | jq '.expires_in'` before `unset TOKEN_RESPONSE`.

## Refresh an access token without signing in again

If Keycloak returned a refresh token, use it from the same terminal while the
Keycloak session is still valid:

```bash
if [ -n "${REFRESH_TOKEN:-}" ]; then
  TOKEN_RESPONSE=$(printf '%s' "$REFRESH_TOKEN" |
    curl -sS --cacert "$CA_CERT" "$OIDC_URL/token" \
      --data-urlencode 'grant_type=refresh_token' \
      --data-urlencode 'client_id=brsma-cli' \
      --data-urlencode 'refresh_token@-')

  if API_TOKEN=$(printf '%s\n' "$TOKEN_RESPONSE" | jq -er '.access_token // empty'); then
    NEW_REFRESH_TOKEN=$(printf '%s\n' "$TOKEN_RESPONSE" | jq -r '.refresh_token // empty')
    REFRESH_TOKEN="${NEW_REFRESH_TOKEN:-$REFRESH_TOKEN}"
    echo "Access token refreshed"
    unset NEW_REFRESH_TOKEN
  else
    printf '%s\n' "$TOKEN_RESPONSE" | jq -r '.error // "No access token returned"'
  fi
  unset TOKEN_RESPONSE
else
  echo "No refresh token in this terminal. Start a new device sign-in."
fi
```

Refreshing does not add missing scopes or fix incorrect claims. After changing
client scopes, start a new device sign-in to request them. If refreshing returns
`invalid_grant`, sign in again. Prefer keeping access tokens short-lived; the
Keycloak session's idle and maximum lifetimes control how long you can refresh
without signing in again.
