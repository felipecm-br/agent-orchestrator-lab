"""Validação criptográfica de JWT (Amazon Cognito JWKS / RS256 ou HS256 em dev/testes).

Garante que `tenant_id`, `user_id` e `roles` venham SEMPRE de um token assinado —
nunca do JSON body nem de headers forjados por clientes externos.
"""

from __future__ import annotations

from typing import Any

import jwt
from jwt import InvalidTokenError, PyJWKClient

from acme_hub.models import AuthContext


class AuthVerificationError(ValueError):
    """Erro disparado quando o JWT é inválido, expirado ou não tem claims obrigatórias."""


class JWTAuthVerifier:
    """Valida Bearer JWT via Cognito JWKS (RS256) ou segredo simétrico (HS256 para testes)."""

    def __init__(
        self,
        *,
        cognito_region: str = "us-east-1",
        cognito_user_pool_id: str | None = None,
        audience: str | None = None,
        hs256_secret: str | None = None,
        jwks_client: Any | None = None,
    ) -> None:
        self.cognito_region = cognito_region
        self.cognito_user_pool_id = cognito_user_pool_id
        self.audience = audience
        self.hs256_secret = hs256_secret
        self._jwks_client = jwks_client

    @property
    def issuer(self) -> str | None:
        if not self.cognito_user_pool_id:
            return None
        return (
            f"https://cognito-idp.{self.cognito_region}.amazonaws.com/"
            f"{self.cognito_user_pool_id}"
        )

    @property
    def jwks_client(self) -> PyJWKClient:
        if self._jwks_client is None:
            if not self.issuer:
                raise AuthVerificationError("Cognito user pool não configurado.")
            self._jwks_client = PyJWKClient(f"{self.issuer}/.well-known/jwks.json")
        return self._jwks_client

    def verify_bearer(self, token: str, *, session_id: str) -> AuthContext:
        raw = token.removeprefix("Bearer ").strip()
        if not raw:
            raise AuthVerificationError("Bearer token ausente.")

        try:
            if self.hs256_secret:
                decode_kwargs: dict[str, Any] = {"algorithms": ["HS256"]}
                if self.audience:
                    decode_kwargs["audience"] = self.audience
                else:
                    decode_kwargs["options"] = {"verify_aud": False}
                claims = jwt.decode(raw, self.hs256_secret, **decode_kwargs)
            elif self.cognito_user_pool_id:
                signing_key = self.jwks_client.get_signing_key_from_jwt(raw).key
                decode_kwargs = {
                    "algorithms": ["RS256"],
                    "issuer": self.issuer,
                }
                if self.audience:
                    decode_kwargs["audience"] = self.audience
                else:
                    decode_kwargs["options"] = {"verify_aud": False}
                claims = jwt.decode(raw, signing_key, **decode_kwargs)
            else:
                raise AuthVerificationError(
                    "Configure COGNITO_USER_POOL_ID ou JWT_HS256_SECRET para ACME_AUTH_MODE=jwt."
                )
        except InvalidTokenError as exc:
            raise AuthVerificationError(f"JWT inválido: {exc}") from exc

        tenant_id = claims.get("custom:tenant_id") or claims.get("tenant_id")
        user_id = claims.get("sub")
        raw_roles = claims.get("cognito:groups") or claims.get("roles") or []

        if not tenant_id or not user_id:
            raise AuthVerificationError("Claims obrigatórias 'tenant_id' e 'sub' ausentes no JWT.")

        roles = [str(r) for r in raw_roles] if isinstance(raw_roles, list) else [str(raw_roles)]
        return AuthContext(
            tenant_id=str(tenant_id),
            user_id=str(user_id),
            session_id=session_id,
            roles=roles,
        )
