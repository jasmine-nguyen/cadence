"""The Cognito login claims the app's server reads (`sub`, `email`, `email_verified`)."""


def login_claims(sub: str, email: str, verified: str = "true") -> dict:
    return {"sub": sub, "email": email, "email_verified": verified}
