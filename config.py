"""
Configuration module for SwasthyaAI application.

Centralizes all configuration settings, environment variables, and constants.
"""

import os
from pathlib import Path
from typing import Optional, List

from dotenv import load_dotenv
from openai import OpenAI

# Load environment variables
load_dotenv()


class Settings:
    """Application settings and configuration."""
    
    # API Keys
    OPENAI_API_KEY: str = os.environ.get("OPENAI_API_KEY", "")
    SERPAPI_KEY: Optional[str] = os.environ.get("SERPAPI_KEY")
    
    # Paths
    LANCEDB_PATH: str = os.environ.get("LANCEDB_PATH", "./lancedb_store")
    
    # Model Configuration
    OPENAI_MODEL: str = os.environ.get("OPENAI_MODEL", "gpt-4.1")
    EMBEDDING_MODEL_NAME: str = os.environ.get(
        "EMBEDDING_MODEL", 
        "text-embedding-3-small"
    )
    
    # PDF Processing Defaults
    DEFAULT_CHUNK_SIZE: int = 1000
    DEFAULT_CHUNK_OVERLAP: int = 200
    MIN_PDF_TEXT_LENGTH: int = 50
    
    # RAG Configuration
    DEFAULT_TOP_K: int = 5
    EMBEDDING_BATCH_SIZE: int = 32
    LANCEDB_TABLE_NAME: str = "clinical_guidelines"
    
    # Search Configuration
    SEARCH_RESULTS_LIMIT: int = 5
    SEARCH_LANGUAGE: str = "hi"  # Hindi
    SEARCH_REGION: str = "in"  # India
    
    # Report Generation
    DEFAULT_LANGUAGE: str = "hi"
    DEFAULT_CONSENT_STATUS: str = "verified"
    TOKEN_CHAR_RATIO: int = 4  # Approximate: 1 token ≈ 4 characters
    
    # Voice Agent Configuration (Pipecat)
    HOST: str = os.environ.get("HOST", "localhost")
    PORT: int = int(os.environ.get("PORT", 8000))
    DEEPGRAM_API_KEY: Optional[str] = os.environ.get("DEEPGRAM_API_KEY")
    SARVAM_API_KEY: Optional[str] = os.environ.get("SARVAM_API_KEY")
    SARVAM_VOICE_ID: str = os.environ.get("SARVAM_VOICE_ID", "default_voice")
    WEBHOOK_URL: Optional[str] = os.environ.get("WEBHOOK_URL")

    # Vobiz Configuration
    VOBIZ_AUTH_ID: Optional[str] = os.environ.get("VOBIZ_AUTH_ID")
    VOBIZ_AUTH_TOKEN: Optional[str] = os.environ.get("VOBIZ_AUTH_TOKEN")
    VOBIZ_PHONE_NUMBER: Optional[str] = os.environ.get("VOBIZ_PHONE_NUMBER")
    
    # Exotel Configuration
    EXOTEL_ACCOUNT_SID: Optional[str] = os.environ.get("EXOTEL_ACCOUNT_SID")
    EXOTEL_AUTH_TOKEN: Optional[str] = os.environ.get("EXOTEL_AUTH_TOKEN")
    EXOTEL_API_BASE: str = os.environ.get("EXOTEL_API_BASE", "https://api.exotel.com/v1/Accounts")
    EXOTEL_INBOUND_NUMBER: Optional[str] = os.environ.get("EXOTEL_INBOUND_NUMBER")
    
    def __init__(self):
        """Validate required settings on initialization."""
        if not self.OPENAI_API_KEY:
            raise RuntimeError("OPENAI_API_KEY must be set")
    
    @property
    def openai_client(self) -> OpenAI:
        """Lazy load OpenAI client."""
        if not hasattr(self, "_openai_client"):
            self._openai_client = OpenAI(api_key=self.OPENAI_API_KEY)
        return self._openai_client
    
    def create_embeddings(self, texts: List[str], batch_size: int = None) -> List[List[float]]:
        """
        Create embeddings using OpenAI API.
        
        Args:
            texts: List of texts to embed
            batch_size: Batch size for processing (OpenAI handles batching internally)
            
        Returns:
            List of embedding vectors (each is a list of floats)
        """
        batch_size = batch_size or self.EMBEDDING_BATCH_SIZE
        
        # OpenAI embeddings API can handle up to 2048 inputs per request
        # We'll batch them to respect the limit
        all_embeddings = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i:i + batch_size]
            response = self.openai_client.embeddings.create(
                model=self.EMBEDDING_MODEL_NAME,
                input=batch
            )
            batch_embeddings = [item.embedding for item in response.data]
            all_embeddings.extend(batch_embeddings)
        
        return all_embeddings
    
    def create_embedding(self, text: str) -> List[float]:
        """
        Create a single embedding using OpenAI API.
        
        Args:
            text: Text to embed
            
        Returns:
            Embedding vector (list of floats)
        """
        response = self.openai_client.embeddings.create(
            model=self.EMBEDDING_MODEL_NAME,
            input=text
        )
        return response.data[0].embedding


# Global settings instance
settings = Settings()

