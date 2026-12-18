# this handles 
# 1 cors settings
# 2 Environement Variables
# 3 Logging Rate limiting
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
import os

# Load .env file if it exists (local development)
# In Cloud Run, environment variables are set via deployment config
load_dotenv()

# === Infisical Secrets Manager ===
# If INFISICAL_CLIENT_ID/SECRET/PROJECT_ID are set, pull secrets from Infisical and
# inject them into os.environ (taking priority over .env). Otherwise, fall back to
# whatever's already in .env / the local environment so local dev keeps working
# without an Infisical account.
_INFISICAL_CLIENT_ID = os.getenv("INFISICAL_CLIENT_ID")
_INFISICAL_CLIENT_SECRET = os.getenv("INFISICAL_CLIENT_SECRET")
_INFISICAL_PROJECT_ID = os.getenv("INFISICAL_PROJECT_ID")
_INFISICAL_ENVIRONMENT = os.getenv("INFISICAL_ENVIRONMENT", "dev")
_INFISICAL_SITE_URL = os.getenv("INFISICAL_SITE_URL", "https://app.infisical.com")

if _INFISICAL_CLIENT_ID and _INFISICAL_CLIENT_SECRET and _INFISICAL_PROJECT_ID:
    try:
        from infisical_sdk import InfisicalSDKClient

        _infisical_client = InfisicalSDKClient(host=_INFISICAL_SITE_URL)
        _infisical_client.auth.universal_auth.login(_INFISICAL_CLIENT_ID, _INFISICAL_CLIENT_SECRET)
        _infisical_secrets = _infisical_client.secrets.list_secrets(
            project_id=_INFISICAL_PROJECT_ID,
            environment_slug=_INFISICAL_ENVIRONMENT,
            secret_path="/",
        )
        for _secret in _infisical_secrets.secrets:
            os.environ[_secret.secretKey] = _secret.secretValue
        print(f"🔐 Infisical: loaded {len(_infisical_secrets.secrets)} secrets from '{_INFISICAL_ENVIRONMENT}'")
    except Exception as e:
        print(f"⚠️  Infisical fetch failed ({e}), falling back to local .env")
else:
    print("ℹ️  Infisical not configured (INFISICAL_CLIENT_ID/SECRET/PROJECT_ID unset), using local .env")

# === Environment Variables ===
# Support multiple OpenAI keys for rate-limit distribution.
# Set OPENAI_API_KEY_2, OPENAI_API_KEY_3, etc. in Cloud Run env vars.
# The client will round-robin across all available keys.
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
_extra_keys = [
    os.getenv(f"OPENAI_API_KEY_{i}") for i in range(2, 6)
    if os.getenv(f"OPENAI_API_KEY_{i}")
]
OPENAI_API_KEYS: list[str] = [k for k in [OPENAI_API_KEY] + _extra_keys if k]
EMBED_MODEL = os.getenv("EMBED_MODEL", "text-embedding-ada-002")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
UPLOAD_DIR = os.getenv("UPLOAD_DIR", "uploads")
INDEX_DIR = os.getenv("INDEX_DIR", "index_store")
PARSED_DOC_DIR = os.getenv("PARSED_DOC_DIR", "parsed_docs")
DATABASE_URL = os.getenv("DATABASE_URL")
ENV = os.getenv("ENV", "development")
JWT_SECRET = os.getenv("JWT_SECRET")
CLERK_SECRET_KEY = os.getenv("CLERK_SECRET_KEY")

# === Supabase Configuration ===
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY")
SUPABASE_STORAGE_BUCKET = os.getenv("SUPABASE_STORAGE_BUCKET", "documents")
SUPABASE_USER_BUCKET = os.getenv("SUPABASE_USER_BUCKET", "user-assets")

# === Email Configuration ===
RESEND_API_KEY = os.getenv("EMAIL_SERVICE", "").strip()
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USERNAME = os.getenv("EMAIL_USERNAME")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
EMAIL_FROM = os.getenv("EMAIL_FROM", EMAIL_USERNAME)
EMAIL_FROM_NAME = os.getenv("EMAIL_FROM_NAME", "AI Pilot")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")

# === Environment Variable Validation ===
def validate_required_env_vars():
    """Validate that all required environment variables are set.

    This function checks for critical environment variables needed for the app to function.
    Call this during app startup, not at module import time, to allow health checks to work.
    """
    missing_vars = []

    if not OPENAI_API_KEY:
        missing_vars.append("OPENAI_API_KEY")
    if not DATABASE_URL:
        missing_vars.append("DATABASE_URL")
    if not JWT_SECRET:
        missing_vars.append("JWT_SECRET")
    if not SUPABASE_URL:
        missing_vars.append("SUPABASE_URL")
    if not SUPABASE_SERVICE_KEY:
        missing_vars.append("SUPABASE_SERVICE_KEY")

    if missing_vars:
        error_msg = (
            f"❌ Missing required environment variables: {', '.join(missing_vars)}\n\n"
            f"For local development:\n"
            f"  - Check your .env file in Backend/ directory\n"
            f"  - Ensure all variables are set correctly\n\n"
            f"For Cloud Run deployment:\n"
            f"  - Set environment variables in Cloud Run console\n"
            f"  - Or use: gcloud run services update SERVICE_NAME --set-env-vars='KEY=VALUE'\n"
            f"  - Or add them to cloudbuild.yaml deployment step\n"
        )
        raise ValueError(error_msg)

# IMPORTANT: Don't validate at import time!
# This allows the app to start and respond to health checks even if env vars are temporarily missing
# Validation will happen during app startup event in main.py

# Optional debug print (only shows first 5 chars for security)
print(f"🔧 Environment: {ENV}")
print(f"🔑 OpenAI Key: {'✅ Set' if OPENAI_API_KEY else '❌ NOT SET'}")
print(f"🗄️  Database: {'✅ Set' if DATABASE_URL else '❌ NOT SET'}")
print(f"🔐 JWT Secret: {'✅ Set' if JWT_SECRET else '❌ NOT SET'}")
print(f"☁️  Supabase: {'✅ Set' if SUPABASE_URL and SUPABASE_SERVICE_KEY else '❌ NOT SET'}")

# === CORS Setup ===
def add_cors(app: FastAPI):
    # "allow_origins=['*']" + "allow_credentials=True" is rejected by browsers.
    # Always list explicit origins when credentials are enabled.
    origins = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "https://aipilot-x8jj.vercel.app"
    ]
    if FRONTEND_URL and FRONTEND_URL not in origins:
        origins.append(FRONTEND_URL)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    
# making env nicer