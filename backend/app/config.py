from pathlib import Path
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    google_api_key: str | None = None
    chat_model: str = "gemini-3.5-flash"
    embedding_model: str = "gemini-embedding-2-preview"
    data_dir: Path = Path("data")
    chunk_size: int = Field(default=1000, gt=0)
    chunk_overlap: int = Field(default=200, ge=0)
    search_k: int = Field(default=5, ge=1)
    max_upload_mb: int = Field(default=20, ge=1)
    retrieval_candidates: int = Field(default=10, ge=1)
    bm25_weight: float = Field(default=0.5, ge=0, le=1)

    @model_validator(mode="after")
    def overlap_less_than_chunk(self) -> Self:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP должен быть меньше CHUNK_SIZE")
        return self

    @property
    def chroma_dir(self) -> Path:
        return self.data_dir / "chroma"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def checkpoints_path(self) -> Path:
        return self.data_dir / "checkpoints.sqlite"
