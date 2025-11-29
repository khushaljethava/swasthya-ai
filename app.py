"""
FastAPI application entry point for SwasthyaAI.

This module creates a LangGraph Supervisor orchestrating multiple clinical agents:
- diagnosis_agent
- rag_agent (LanceDB + embeddings)
- google_search_agent (SerpAPI / Google Custom Search)
- eval_agent
- clinical_rules_agent
- risk_scoring_agent
- differential_diagnosis_agent
- triage_decision_agent
- recommendation_agent
- report_formatting_agent

Endpoints:
- POST /analyze_transcript: Analyze patient transcript and generate clinical report
- POST /upload_pdf: Upload PDF documents for RAG knowledge base
"""

from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from api import router
from api.voice_routes import voice_router, close_global_session, ws_exotel_endpoint
from api.vobiz_routes import vobiz_router, ws_vobiz_endpoint
from api.admin_routes import admin_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifespan: startup and shutdown events."""
    # Startup: Global session will be created on first use
    yield
    # Shutdown: Close global aiohttp session
    await close_global_session()


# Initialize FastAPI app with lifespan management
app = FastAPI(
    title="SwasthyaAI - Supervisor Orchestrator",
    description="Clinical AI system for patient transcript analysis and diagnosis with voice agent capabilities",
    lifespan=lifespan
)

# Add CORS middleware
# Note: CORS does NOT affect server-to-server webhooks (Vobiz → your server)
# CORS only affects browser-based requests. This is configured for frontend access.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allow all origins (adjust for production)
    allow_credentials=True,
    allow_methods=["*"],  # Allow all HTTP methods
    allow_headers=["*"],  # Allow all headers
)

# Include API routes
app.include_router(router)
app.include_router(voice_router)
app.include_router(vobiz_router)
app.include_router(admin_router)

# WebSocket endpoint for Vobiz
@app.websocket("/ws/vobiz/{stream_id}")
async def ws_vobiz_root(stream_id: str, websocket: WebSocket):
    """WebSocket endpoint for Vobiz."""
    await ws_vobiz_endpoint(stream_id, websocket)

# WebSocket endpoint for Exotel
@app.websocket("/ws/exotel/{stream_id}")
async def ws_exotel_root(stream_id: str, websocket: WebSocket):
    """WebSocket endpoint for Exotel."""
    await ws_exotel_endpoint(stream_id, websocket)

