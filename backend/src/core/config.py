"""Runtime configuration for the FinMind Vector RAG backend.

All values are read from environment variables (see .env.example) so the
same image works locally and inside Docker Compose without code changes.
"""

from functools import lru_cache
from datetime import date
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import SecretStr, Field, field_validator
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
ENV_FILES = (ENV_PATH.parent.parent / ".env", ENV_PATH)


class Settings(BaseSettings):
    # Read root defaults first; backend-specific values take precedence.
    model_config = SettingsConfigDict(env_file=ENV_FILES, extra="ignore")

    # Only this directory is exposed by the read-only admin job browser.
    admin_jobs_directory: Path = Path(__file__).resolve().parents[3] / 'outputs' / 'wbs16-jobs'
    admin_ingestion_directory: Path = Path(__file__).resolve().parents[3] / 'outputs' / 'admin-ingestion'
    # H80 uses frozen source versions and is disabled until they are configured.
    evaluation_corpus_id: UUID | None = None
    evaluation_index_id: UUID | None = None
    evaluation_graph_id: UUID | None = None
    evaluation_manifest_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    evaluation_reference_date: date | None = None
    evaluation_omniroute_key: SecretStr = SecretStr('')
    evaluation_request_interval_seconds: float = Field(default=5, ge=1, le=120, allow_inf_nan=False)
    admin_ingest_database_url: SecretStr | None = None
    # Shared admin state. SQLite is an explicit test/offline option only.
    admin_state_backend: Literal['postgres', 'sqlite'] = 'postgres'
    admin_state_database_url: SecretStr | None = None
    tesseract_cmd: str | None = None
    pdftoppm_cmd: str | None = None
    tessdata_prefix: str | None = None


    # PostgreSQL / pgvector (ADR01)
    database_url: str = "postgresql://finmind:finmind@localhost:5432/finmind"

    # Embedding model (ADR04). Defaults to the model named in the project
    # proposal (Section 9, ADR04). Override with a smaller model for offline
    # unit tests via the EMBEDDING_MODEL environment variable.
    embedding_model: str = "BAAI/bge-m3"
    # Pin the Hugging Face repository commit so every worker uses identical weights.
    embedding_model_revision: str = "5617a9f61b028005a4858fdac845db406aefb181"
    embedding_device: str = "cpu"
    embedding_dim: int = 1024
    embedding_batch_size: int = 8

    @property
    def embedding_model_ref(self) -> str:
        """Stable model identity stored with each vector index version.

        Uses the first 12 characters of the pinned commit: index_versions.embedding_model
        is varchar(50) and the full 40-character SHA does not fit (52 characters in total).
        """
        return f"{self.embedding_model}@{self.embedding_model_revision[:12]}"

    # Chunking (same window/overlap as the original browser demo)
    chunk_words: int = 130
    chunk_stride: int = 100

    default_top_k: int = 5

    # Existing research chat uses a pinned, read-only corpus. Fixture CLI stays separate.
    research_chat_live: bool = True
    research_retrieval_backend: Literal['dense', 'hybrid'] = 'hybrid'
    research_corpus_version_id: str = Field(default='33d33730-0f0a-5274-a7f8-8d32a6be07e8',
        pattern=r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
    research_retrieval_timeout_seconds: float = Field(default=120.0, gt=0, le=600, allow_inf_nan=False)
    research_warmup_enabled: bool = True
    # S5 05.1/07.2: Nhân's v2 intent classifier plus the Gemini fallback; false keeps the rules-only chat.
    intent_router_v2: bool = True
    research_warmup_timeout_seconds: float = Field(default=180.0, gt=0, le=600, allow_inf_nan=False)
    openai_model: str = 'gpt-6.1-terra'
    gemini_failover_timeout_seconds: int = Field(default=30, ge=1, le=120)
    gemini_api_key: SecretStr = SecretStr('')
    # Extra keys of this team, comma or newline separated (GEMINI_API_KEYS). Used for failover
    # rotation together with gemini_api_key; see b1_answering/providers/key_pool.py.
    gemini_api_keys: SecretStr = SecretStr('')
    # Encrypts keys added from the admin page (>= 16 chars). Not derived from the JWT secret on purpose.
    gemini_keys_secret: SecretStr = SecretStr('')
    b1_gemini_free_tier_confirmed: bool = False
    admin_news_generation_timeout_seconds: float = Field(default=20.0, ge=1, le=120)

    frontend_origin: str = "http://localhost:5173"

    # Folder holding data_pipeline's normalized financial JSON
    # (data/normalized/{SYMBOL}.json), read by POST /api/documents/import-symbol/{symbol}.
    # Default is relative to the backend's working directory (matches how the
    # other defaults above assume a local `cd backend && uvicorn ...` run);
    # docker-compose overrides this to the path where it mounts ../data.
    financial_data_dir: str = "../data/normalized"



    # Cấu hình Auth / JWT (Tự phát triển - Custom Auth)
    jwt_secret_key: SecretStr

    @field_validator('jwt_secret_key')
    @classmethod
    def validate_jwt_secret(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value().strip()
        if len(secret) < 32 or secret.lower().startswith(('replace-', 'change-me', 'your-secret')):
            raise ValueError('JWT_SECRET_KEY must be a generated secret of at least 32 characters')
        return value
    access_token_minutes: int = 15
    refresh_token_days: int = 7

    # Rate limiting & Account Lockout
    google_client_id: str = ""
    auth_max_failed_attempts: int = 5
    auth_lockout_minutes: int = 15
    chat_max_concurrent_turns: int = Field(default=3, ge=1, le=20)
    chat_rate_limit_per_minute: int = Field(default=30, ge=1, le=600)
    chat_daily_quota_per_user: int = Field(default=300, ge=1, le=10000)
    chat_session_creates_per_hour: int = Field(default=60, ge=1, le=1000)
    chat_max_sessions_per_user: int = Field(default=200, ge=1, le=2000)
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = ""
    frontend_url: str = "http://localhost:5173"

    # Hybrid Router live adapter control (Bước 12)
    hybrid_router_mode: Literal["mock", "shadow", "live"] = "mock"
    hybrid_router_index_id: str = ""  # UUID của index dùng cho LiveContentAdapter
    sprint4_graph_versions: str = ""  # Comma-separated READY graph versions for live retrieval.
    chat_ai_first_enabled: bool = True  # AI-first multi-source router & analyst synthesis for live web chat.

@lru_cache
def get_settings() -> Settings:
    return Settings()
