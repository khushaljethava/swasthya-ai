"""Vobiz integration routes for Pipecat."""

import os
import uuid
import json
import base64
import asyncio
from datetime import datetime
from typing import Dict, Any, Optional, Tuple

import aiohttp
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Request, HTTPException, Query, BackgroundTasks, Body
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.frames.frames import TTSSpeakFrame, StartInterruptionFrame, EndFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineTask, PipelineParams
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.serializers.plivo import PlivoFrameSerializer
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.transcriptions.language import Language

# Try to import latency observer (optional)
try:
    from pipecat.observers.loggers.user_bot_latency_log_observer import UserBotLatencyLogObserver
    LATENCY_OBSERVER_AVAILABLE = True
except ImportError:
    LATENCY_OBSERVER_AVAILABLE = False
    UserBotLatencyLogObserver = None

from config import settings
from api.voice_routes import get_global_session, load_prompt_from_file, send_call_webhook
from api.routes import ANALYZE_TRANSCRIPT_RESULTS, format_patient_issues_for_prompt

vobiz_router = APIRouter(prefix="/vobiz", tags=["vobiz"])

# In-memory store for Vobiz calls
VOBIZ_CALLS: Dict[str, Dict[str, Any]] = {}
# In-memory store for agent config (persist to file in prod)
AGENT_CONFIG: Dict[str, str] = {}
CONFIG_FILE = "agent_config.json"

def load_agent_config():
    """Load agent config from file."""
    global AGENT_CONFIG
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                AGENT_CONFIG = json.load(f)
        except Exception as e:
            logger.error(f"Failed to load agent config: {e}")

def save_agent_config():
    """Save agent config to file."""
    try:
        with open(CONFIG_FILE, "w") as f:
            json.dump(AGENT_CONFIG, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to save agent config: {e}")

# Load config on startup
load_agent_config()

def get_websocket_url(request: Request, stream_id: str) -> str:
    """Construct WebSocket URL for Vobiz Stream."""
    # Try to derive from request first (more reliable for dynamic URLs like ngrok)
    try:
        # Get the base URL from the request
        base_url = str(request.base_url)
        # Convert http/https to ws/wss
        if base_url.startswith("https://"):
            ws_base = base_url.replace("https://", "wss://", 1)
        elif base_url.startswith("http://"):
            ws_base = base_url.replace("http://", "ws://", 1)
        else:
            # Fallback to configured HOST
            host = settings.HOST
            if "://" in host:
                protocol = "wss" if host.startswith("https") else "ws"
                host = host.split("://")[1]
                ws_base = f"{protocol}://{host}"
            else:
                ws_base = f"wss://{host}"
        
        # Remove trailing slash if present
        ws_base = ws_base.rstrip("/")
        return f"{ws_base}/ws/vobiz/{stream_id}"
    except Exception as e:
        logger.warning(f"Could not derive WebSocket URL from request: {e}, using configured HOST")
        # Fallback to configured HOST
        host = settings.HOST
        # If HOST contains protocol, strip it and determine protocol
        if "://" in host:
            protocol = "wss" if host.startswith("https") else "ws"
            host = host.split("://")[1]
        else:
            protocol = "wss"  # Default to secure WebSocket
        
        return f"{protocol}://{host}/ws/vobiz/{stream_id}"

def determine_call_direction(data: Dict[str, Any]) -> Tuple[str, str]:
    """
    Determine if a call is inbound or outbound based on webhook data.
    
    Args:
        data: Webhook payload from Vobiz
        
    Returns:
        tuple: (direction, phone_number) where direction is "inbound" or "outbound"
               and phone_number is the caller's number (for inbound) or called number (for outbound)
    """
    # First, check if Vobiz explicitly sends a Direction field
    direction = data.get("Direction") or data.get("direction") or data.get("CallDirection")
    
    from_number = data.get("From") or data.get("from") or ""
    to_number = data.get("To") or data.get("to") or ""
    our_number = settings.VOBIZ_PHONE_NUMBER or ""
    
    # Normalize numbers for comparison (remove + and spaces)
    def normalize_number(num: str) -> str:
        return num.replace("+", "").replace(" ", "").replace("-", "")
    
    from_normalized = normalize_number(from_number)
    to_normalized = normalize_number(to_number)
    our_normalized = normalize_number(our_number) if our_number else ""
    
    # If explicit direction is provided, use it
    if direction:
        direction_lower = direction.lower()
        if direction_lower in ["inbound", "in"]:
            return ("inbound", from_number)
        elif direction_lower in ["outbound", "out"]:
            return ("outbound", to_number)
    
    # Otherwise, infer from From/To numbers
    # Inbound: To matches our number (someone calling us)
    # Outbound: From matches our number (we're calling someone)
    if our_normalized:
        if to_normalized == our_normalized:
            # Someone is calling our number
            return ("inbound", from_number)
        elif from_normalized == our_normalized:
            # We're calling someone
            return ("outbound", to_number)
    
    # Fallback: if To matches our number, assume inbound; otherwise outbound
    if our_normalized and to_normalized == our_normalized:
        return ("inbound", from_number)
    else:
        # Default to outbound if we can't determine (safer for outbound calls)
        return ("outbound", to_number if to_number else from_number)

async def make_vobiz_call_api(to_number: str, from_number: str, answer_url: str):
    """Make an outbound call using Vobiz's REST API."""
    auth_id = settings.VOBIZ_AUTH_ID
    auth_token = settings.VOBIZ_AUTH_TOKEN
    
    if not auth_id or not auth_token:
        raise ValueError("Vobiz credentials not configured")

    headers = {
        "Content-Type": "application/json",
        "X-Auth-ID": auth_id,
        "X-Auth-Token": auth_token,
    }

    data = {
        "to": to_number,
        "from": from_number,
        "answer_url": answer_url,
        "answer_method": "POST",
    }

    url = f"https://api.vobiz.ai/api/v1/Account/{auth_id}/Call/"
    
    session = await get_global_session()
    async with session.post(url, headers=headers, json=data) as response:
        if response.status != 201:
            text = await response.text()
            logger.error(f"Vobiz API error: {response.status} - {text}")
            raise Exception(f"Vobiz API failed: {text}")
        return await response.json()

async def run_inbound_pipeline(websocket: WebSocket, stream_id: str, call_data: Dict[str, Any]):
    """Run the Pipecat pipeline for Vobiz inbound calls with optimized real-time performance."""
    logger.info(f"Starting INBOUND Vobiz pipeline for stream_id={stream_id}")
    
    # Track call start time for duration calculation
    call_start_time = datetime.utcnow()
    
    # Use global session for connection pooling
    session = await get_global_session()
    
    # Load prompt
    # Check if there is a specific prompt for the called number
    to_number = call_data.get("phone_number") or call_data.get("data", {}).get("To") or call_data.get("data", {}).get("to")
    
    prompt_content = None
    if to_number and to_number in AGENT_CONFIG:
        logger.info(f"Using specific prompt for number: {to_number}")
        prompt_content = AGENT_CONFIG[to_number]
    
    if not prompt_content:
        # Fallback to default inbound prompt
        prompt_content = load_prompt_from_file("inbound_prompt.md")
    
    system_prompt = prompt_content

    # Initialize services
    llm_service = OpenAILLMService(api_key=settings.OPENAI_API_KEY)
    stt_service = SarvamSTTService(
        api_key=settings.SARVAM_API_KEY,
        model="saarika:v2.5",
    )
    tts_service = SarvamTTSService(
        api_key=settings.SARVAM_API_KEY,
        voice_id=settings.SARVAM_VOICE_ID,
        model="bulbul:v2",
        aiohttp_session=session,
        sample_rate=8000, # Vobiz/Plivo usually expects 8kHz
        params=SarvamTTSService.InputParams(
            language=Language.HI, 
            output_audio_codec="linear16",
            enable_preprocessing=True
        )
    )

    # Set up context with inbound prompt
    initial_system_message = {
        "role": "system",
        "content": system_prompt
    }
    context = OpenAILLMContext(messages=[initial_system_message])
    context_aggregator = llm_service.create_context_aggregator(context)

    # Transport & Serializer
    # Vobiz uses Plivo-compatible XML and WebSocket framing
    serializer = PlivoFrameSerializer(
        stream_id=stream_id,
        call_id=call_data.get("call_uuid", ""),
        auth_id=settings.VOBIZ_AUTH_ID,
        auth_token=settings.VOBIZ_AUTH_TOKEN,
        params=PlivoFrameSerializer.InputParams(
            plivo_sample_rate=8000,
            auto_hang_up=True
        )
    )

    # VAD Parameters optimized for Smart Turn Detection
    vad_params = VADParams(
        start_secs=0.1,  # Lower for better short utterance detection
        stop_secs=0.2,   # Optimized for Smart Turn Detection
    )
    vad_analyzer = SileroVADAnalyzer(params=vad_params)
    
    # Smart Turn Detection: Uses ML model to detect when user finishes speaking
    turn_analyzer = LocalSmartTurnAnalyzerV3()
    
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False, # Crucial for telephony
            vad_analyzer=vad_analyzer,
            turn_analyzer=turn_analyzer,
            serializer=serializer,
        ),
    )

    # Initialize processors
    processors = [
        transport.input(),
        stt_service,
        context_aggregator.user(),
        llm_service,
        tts_service,
        transport.output(),
        context_aggregator.assistant(),
    ]
    
    # Build pipeline
    pipeline = Pipeline(processors)

    # Create observers for monitoring and optimization
    observers = []
    latency_observer = None
    if LATENCY_OBSERVER_AVAILABLE and UserBotLatencyLogObserver:
        latency_observer = UserBotLatencyLogObserver()
        observers.append(latency_observer)
        logger.info(f"Latency monitoring enabled for stream {stream_id}")

    task = PipelineTask(
        pipeline=pipeline,
        params=PipelineParams(
            audio_in_sample_rate=8000,
            audio_out_sample_rate=8000,
            enable_metrics=True,
            enable_usage_metrics=True,
            allow_interruptions=True,
        ),
        observers=observers if observers else None,
    )

    # Event hooks
    @transport.event_handler("on_client_connected")
    async def _on_connect(trans, client):
        logger.info(f"Inbound Vobiz client connected on stream {stream_id}")
        inbound_welcome = "नमस्ते! मैं स्वास्थ्य AI से बोल रहा हूँ। मैं आपकी कैसे मदद कर सकता हूँ?"
        await task.queue_frames([TTSSpeakFrame(inbound_welcome)])

    @transport.event_handler("on_client_disconnected")
    async def _on_disconnect(trans, client):
        logger.info(f"Inbound Vobiz client disconnected stream {stream_id}")
        await task.cancel()

    runner = PipelineRunner()
    try:
        await runner.run(task)
    except asyncio.CancelledError:
        logger.info(f"Inbound Vobiz pipeline cancelled for stream {stream_id}")
    except Exception as e:
        logger.exception(f"Inbound Vobiz pipeline error for stream {stream_id}: {e}")
        raise
    finally:
        logger.info(f"Cleaning up inbound Vobiz pipeline for stream {stream_id}")
        try:
            # Send interruption frame to stop any ongoing TTS
            await task.queue_frames([StartInterruptionFrame()])
        except Exception as e:
            logger.warning(f"Error sending interruption frame: {e}")
        
        # Calculate call duration
        call_end_time = datetime.utcnow()
        call_duration_seconds = (call_end_time - call_start_time).total_seconds()
        
        # Update call data with duration and end time
        call_data["status"] = "ended"
        call_data["duration_seconds"] = call_duration_seconds
        call_data["start_time"] = call_start_time.isoformat() + "Z"
        call_data["end_time"] = call_end_time.isoformat() + "Z"
        
        # Get call info before removing from VOBIZ_CALLS
        call_info = VOBIZ_CALLS.get(stream_id, {}).copy()
        VOBIZ_CALLS.pop(stream_id, None)
        
        # Send webhook with transcript, metrics, and call info
        call_id = call_data.get("call_uuid", stream_id)
        try:
            await send_call_webhook(
                stream_id=stream_id,
                call_id=call_id,
                context=context,
                task=task,
                call_info=call_info,
                latency_observer=latency_observer
            )
        except Exception as e:
            logger.warning(f"Error sending webhook (non-fatal): {e}")
        
        # Close websocket gracefully
        try:
            await websocket.close()
        except Exception as e:
            logger.debug(f"Error closing websocket (may already be closed): {e}")
        
        logger.info(f"Inbound Vobiz pipeline closed for stream {stream_id}")


async def run_outbound_pipeline(websocket: WebSocket, stream_id: str, call_data: Dict[str, Any]):
    """Run the Pipecat pipeline for Vobiz outbound calls with optimized real-time performance."""
    logger.info(f"Starting OUTBOUND Vobiz pipeline for stream_id={stream_id}")
    
    # Track call start time for duration calculation
    call_start_time = datetime.utcnow()
    
    # Use global session for connection pooling
    session = await get_global_session()
    
    # Load prompt
    # Check if there is a specific prompt for the called number
    to_number = call_data.get("phone_number") or call_data.get("data", {}).get("To") or call_data.get("data", {}).get("to")
    
    prompt_content = None
    if to_number and to_number in AGENT_CONFIG:
        logger.info(f"Using specific prompt for number: {to_number}")
        prompt_content = AGENT_CONFIG[to_number]
    
    if not prompt_content:
        # Fallback to default outbound prompt
        prompt_content = load_prompt_from_file("outbound_prompt.md")
    
    # Fetch patient analysis result if available
    # Try both with and without + prefix
    patient_issues = ""
    analysis_result = None
    
    # Try exact match first
    if to_number and to_number in ANALYZE_TRANSCRIPT_RESULTS:
        analysis_result = ANALYZE_TRANSCRIPT_RESULTS[to_number]
    # Try without + prefix
    elif to_number and to_number.startswith("+") and to_number[1:] in ANALYZE_TRANSCRIPT_RESULTS:
        analysis_result = ANALYZE_TRANSCRIPT_RESULTS[to_number[1:]]
    # Try with + prefix
    elif to_number and not to_number.startswith("+") and f"+{to_number}" in ANALYZE_TRANSCRIPT_RESULTS:
        analysis_result = ANALYZE_TRANSCRIPT_RESULTS[f"+{to_number}"]
    
    if analysis_result:
        logger.info(f"Found analysis result for phone number: {to_number}")
        patient_issues = format_patient_issues_for_prompt(analysis_result)
        
        if patient_issues:
            # Inject patient issues into the prompt
            patient_context = f"""
## 📋 मरीज की पिछली स्वास्थ्य जानकारी (Patient's Previous Health Information)

आपको इस मरीज की पिछली स्वास्थ्य जानकारी मिली है। कृपया इस जानकारी का उपयोग करके मरीज से बात करें और उनकी वर्तमान स्थिति के बारे में पूछें।

{patient_issues}

**महत्वपूर्ण:** 
- इस जानकारी का उपयोग करके मरीज से उनकी वर्तमान स्थिति के बारे में पूछें
- पिछली समस्याओं में कोई सुधार हुआ है या नहीं, यह जानें
- नए लक्षण या समस्याएं हैं या नहीं, यह पूछें
- मरीज को उनकी समस्याओं के बारे में सलाह दें और मदद करें

---
"""
            # Append patient context to the prompt
            system_prompt = prompt_content + patient_context
        else:
            system_prompt = prompt_content
    else:
        system_prompt = prompt_content
        if to_number:
            logger.info(f"No analysis result found for phone number: {to_number}")

    # Initialize services
    llm_service = OpenAILLMService(api_key=settings.OPENAI_API_KEY)
    stt_service = SarvamSTTService(
        api_key=settings.SARVAM_API_KEY,
        model="saarika:v2.5",
    )
    tts_service = SarvamTTSService(
        api_key=settings.SARVAM_API_KEY,
        voice_id=settings.SARVAM_VOICE_ID,
        model="bulbul:v2",
        aiohttp_session=session,
        sample_rate=8000, # Vobiz/Plivo usually expects 8kHz
        params=SarvamTTSService.InputParams(
            language=Language.HI, 
            output_audio_codec="linear16",
            enable_preprocessing=True
        )
    )

    # Set up context with outbound prompt
    initial_system_message = {
        "role": "system",
        "content": system_prompt
    }
    context = OpenAILLMContext(messages=[initial_system_message])
    context_aggregator = llm_service.create_context_aggregator(context)

    # Transport & Serializer
    # Vobiz uses Plivo-compatible XML and WebSocket framing
    serializer = PlivoFrameSerializer(
        stream_id=stream_id,
        call_id=call_data.get("call_uuid", ""),
        auth_id=settings.VOBIZ_AUTH_ID,
        auth_token=settings.VOBIZ_AUTH_TOKEN,
        params=PlivoFrameSerializer.InputParams(
            plivo_sample_rate=8000,
            auto_hang_up=True
        )
    )

    # VAD Parameters optimized for Smart Turn Detection
    vad_params = VADParams(
        start_secs=0.1,  # Lower for better short utterance detection
        stop_secs=0.2,   # Optimized for Smart Turn Detection
    )
    vad_analyzer = SileroVADAnalyzer(params=vad_params)
    
    # Smart Turn Detection: Uses ML model to detect when user finishes speaking
    turn_analyzer = LocalSmartTurnAnalyzerV3()
    
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False, # Crucial for telephony
            vad_analyzer=vad_analyzer,
            turn_analyzer=turn_analyzer,
            serializer=serializer,
        ),
    )

    # Initialize processors
    processors = [
        transport.input(),
        stt_service,
        context_aggregator.user(),
        llm_service,
        tts_service,
        transport.output(),
        context_aggregator.assistant(),
    ]
    
    # Build pipeline
    pipeline = Pipeline(processors)

    # Create observers for monitoring and optimization
    observers = []
    latency_observer = None
    if LATENCY_OBSERVER_AVAILABLE and UserBotLatencyLogObserver:
        latency_observer = UserBotLatencyLogObserver()
        observers.append(latency_observer)
        logger.info(f"Latency monitoring enabled for stream {stream_id}")

    task = PipelineTask(
        pipeline=pipeline,
        params=PipelineParams(
            audio_in_sample_rate=8000,
            audio_out_sample_rate=8000,
            enable_metrics=True,
            enable_usage_metrics=True,
            allow_interruptions=True,
        ),
        observers=observers if observers else None,
    )

    # Event hooks
    @transport.event_handler("on_client_connected")
    async def _on_connect(trans, client):
        logger.info(f"Outbound Vobiz client connected on stream {stream_id}")
        outbound_welcome = "नमस्ते! मैं स्वास्थ्य AI से बोल रहा हूँ। क्या यह बात करने का सही समय है?"
        await task.queue_frames([TTSSpeakFrame(outbound_welcome)])

    @transport.event_handler("on_client_disconnected")
    async def _on_disconnect(trans, client):
        logger.info(f"Outbound Vobiz client disconnected stream {stream_id}")
        await task.cancel()

    runner = PipelineRunner()
    try:
        await runner.run(task)
    except asyncio.CancelledError:
        logger.info(f"Outbound Vobiz pipeline cancelled for stream {stream_id}")
    except Exception as e:
        logger.exception(f"Outbound Vobiz pipeline error for stream {stream_id}: {e}")
        raise
    finally:
        logger.info(f"Cleaning up outbound Vobiz pipeline for stream {stream_id}")
        try:
            # Send interruption frame to stop any ongoing TTS
            await task.queue_frames([StartInterruptionFrame()])
        except Exception as e:
            logger.warning(f"Error sending interruption frame: {e}")
        
        # Calculate call duration
        call_end_time = datetime.utcnow()
        call_duration_seconds = (call_end_time - call_start_time).total_seconds()
        
        # Update call data with duration and end time
        call_data["status"] = "ended"
        call_data["duration_seconds"] = call_duration_seconds
        call_data["start_time"] = call_start_time.isoformat() + "Z"
        call_data["end_time"] = call_end_time.isoformat() + "Z"
        
        # Get call info before removing from VOBIZ_CALLS
        call_info = VOBIZ_CALLS.get(stream_id, {}).copy()
        VOBIZ_CALLS.pop(stream_id, None)
        
        # Send webhook with transcript, metrics, and call info
        call_id = call_data.get("call_uuid", stream_id)
        try:
            await send_call_webhook(
                stream_id=stream_id,
                call_id=call_id,
                context=context,
                task=task,
                call_info=call_info,
                latency_observer=latency_observer
            )
        except Exception as e:
            logger.warning(f"Error sending webhook (non-fatal): {e}")
        
        # Close websocket gracefully
        try:
            await websocket.close()
        except Exception as e:
            logger.debug(f"Error closing websocket (may already be closed): {e}")
        
        logger.info(f"Outbound Vobiz pipeline closed for stream {stream_id}")


async def ws_vobiz_endpoint(stream_id: str, websocket: WebSocket):
    """WebSocket endpoint handler for Vobiz calls."""
    await websocket.accept()
    
    # Get call data if available
    call_data = VOBIZ_CALLS.get(stream_id, {})
    call_uuid = call_data.get("call_uuid", stream_id)
    
    logger.info(f"WebSocket connection received stream_id={stream_id}, call_uuid={call_uuid}")

    # Determine call direction from stored call metadata
    direction = call_data.get("direction", "inbound")
    
    # Store call meta
    VOBIZ_CALLS[stream_id] = {**call_data, "call_uuid": call_uuid, "status": "active"}

    try:
        # Route to appropriate pipeline based on direction
        if direction == "outbound":
            await run_outbound_pipeline(websocket, stream_id=stream_id, call_data=call_data)
        else:
            await run_inbound_pipeline(websocket, stream_id=stream_id, call_data=call_data)
    except WebSocketDisconnect:
        logger.info(f"WebSocket disconnected for stream {stream_id}")
    except Exception as e:
        logger.exception(f"WebSocket handling error for stream {stream_id}: {e}")
    finally:
        VOBIZ_CALLS.pop(stream_id, None)


@vobiz_router.post("/outbound")
async def vobiz_outbound(payload: Dict[str, Any], request: Request):
    """Initiate an outbound call via Vobiz."""
    to_number = payload.get("to")
    from_number = payload.get("from") or settings.VOBIZ_PHONE_NUMBER
    
    if not to_number:
        raise HTTPException(status_code=400, detail="Missing 'to' number")
    if not from_number:
        raise HTTPException(status_code=400, detail="Missing 'from' number (and VOBIZ_PHONE_NUMBER not set)")

    # Construct answer URL (this webhook)
    # We need the public URL of this server
    # Assuming settings.HOST is the public domain/IP
    protocol = "https" if "localhost" not in settings.HOST else "http"
    host = settings.HOST
    answer_url = f"{protocol}://{host}/vobiz/answer"
    
    try:
        result = await make_vobiz_call_api(to_number, from_number, answer_url)
        call_uuid = result.get("request_uuid") or result.get("call_uuid")
        
        return JSONResponse({
            "status": "initiated",
            "call_uuid": call_uuid,
            "to": to_number
        })
    except Exception as e:
        logger.exception("Failed to initiate Vobiz call")
        raise HTTPException(status_code=500, detail=str(e))


@vobiz_router.post("/inbound")
async def vobiz_inbound(payload: Dict[str, Any], request: Request):
    """
    Initiate a call via Vobiz that uses the inbound prompt.
    
    This endpoint makes an outbound call but uses the inbound prompt behavior,
    which is useful for testing or making calls that behave like inbound calls.
    
    Request body:
    {
        "to": "+919876543210",  # Required: Phone number to call
        "from": "+911234567890"  # Optional: Caller ID (defaults to VOBIZ_PHONE_NUMBER)
    }
    """
    to_number = payload.get("to")
    from_number = payload.get("from") or settings.VOBIZ_PHONE_NUMBER
    
    if not to_number:
        raise HTTPException(status_code=400, detail="Missing 'to' number")
    if not from_number:
        raise HTTPException(status_code=400, detail="Missing 'from' number (and VOBIZ_PHONE_NUMBER not set)")

    # Construct answer URL with a special parameter to indicate inbound prompt
    # We'll use a query parameter to mark this as an inbound-prompt call
    protocol = "https" if "localhost" not in settings.HOST else "http"
    host = settings.HOST
    # Add query parameter to indicate this should use inbound prompt
    answer_url = f"{protocol}://{host}/vobiz/answer?use_inbound_prompt=true"
    
    try:
        result = await make_vobiz_call_api(to_number, from_number, answer_url)
        call_uuid = result.get("request_uuid") or result.get("call_uuid")
        
        # Pre-store call info with inbound direction so it uses inbound prompt
        # We'll use the call_uuid to match it when the answer webhook comes in
        if call_uuid:
            # Store a temporary entry keyed by call_uuid
            # This will be matched in the answer endpoint
            temp_stream_id = f"temp_{call_uuid}"
            VOBIZ_CALLS[temp_stream_id] = {
                "call_uuid": call_uuid,
                "phone_number": to_number,
                "from": from_number,
                "to": to_number,
                "direction": "inbound",  # Force inbound direction to use inbound prompt
                "status": "initiating",
                "use_inbound_prompt": True,
                "created_at": datetime.utcnow().isoformat()
            }
            logger.info(f"Stored inbound-prompt call info for call_uuid={call_uuid}")
        
        return JSONResponse({
            "status": "initiated",
            "call_uuid": call_uuid,
            "to": to_number,
            "from": from_number,
            "prompt_type": "inbound",
            "message": "Call initiated with inbound prompt"
        })
    except Exception as e:
        logger.exception("Failed to initiate inbound-prompt call")
        raise HTTPException(status_code=500, detail=str(e))


@vobiz_router.api_route("/answer", methods=["GET", "POST"])
async def vobiz_answer(request: Request):
    """Handle Vobiz answer webhook for both inbound and outbound calls.
    
    This is the main endpoint that handles both inbound and outbound calls.
    It automatically detects the call direction from the webhook payload.
    
    According to Vobiz docs: Must respond within 10 seconds with valid XML.
    """
    start_time = datetime.utcnow()
    
    # Log all incoming requests for debugging
    logger.info(f"Vobiz answer webhook called - Method: {request.method}, URL: {request.url}")
    logger.info(f"Headers: {dict(request.headers)}")
    logger.info(f"Client: {request.client.host if request.client else 'unknown'}")
    
    # Vobiz might send data as form or JSON depending on configuration
    # Usually POST with form data for webhooks, but GET might be used for verification
    data = {}
    
    try:
        if request.method == "POST":
            try:
                # Try form data first (most common for Vobiz)
                form_data = await request.form()
                data = dict(form_data)
                logger.info(f"Received form data: {data}")
            except Exception as e:
                logger.debug(f"Could not parse form data: {e}")
                try:
                    # Try JSON
                    if request.headers.get("content-type", "").startswith("application/json"):
                        data = await request.json()
                        logger.info(f"Received JSON data: {data}")
                except Exception as e2:
                    logger.warning(f"Could not parse request data: {e2}")
        elif request.method == "GET":
            # GET requests might be used for verification or might have query params
            data = dict(request.query_params)
            logger.info(f"Received GET request with query params: {data}")
            # If no data, return a simple response to verify endpoint is accessible
            if not data:
                logger.info("GET request with no data - returning test response")
                return HTMLResponse(
                    content='<?xml version="1.0" encoding="UTF-8"?><Response><Say>Endpoint is accessible</Say></Response>',
                    media_type="application/xml"
                )

        # Extract phone numbers from webhook payload
        from_number = data.get("From") or data.get("from") or ""
        to_number = data.get("To") or data.get("to") or ""
        call_status = data.get("CallStatus") or data.get("call_status") or ""
        
        # Log raw data for debugging
        logger.info(f"Raw webhook data: {data}")
        logger.info(f"CallStatus: {call_status}")
        
        # Check if this is an inbound-prompt call (from /vobiz/inbound endpoint)
        use_inbound_prompt = request.query_params.get("use_inbound_prompt") == "true"
        
        # Determine direction and phone number using helper function
        direction, _ = determine_call_direction(data)
        # Note: We'll use "to" number as phone_number for webhook storage (as requested)
        
        call_uuid = data.get("CallUUID") or data.get("call_uuid") or data.get("CallSid") or str(uuid.uuid4())
        stream_id = str(uuid.uuid4())
        
        # Check if we have pre-stored call info for this call_uuid (from /vobiz/inbound)
        pre_stored_call = None
        temp_stream_id = f"temp_{call_uuid}"
        if temp_stream_id in VOBIZ_CALLS:
            pre_stored_call = VOBIZ_CALLS[temp_stream_id]
            logger.info(f"Found pre-stored call info for call_uuid={call_uuid}, using inbound prompt")
            # Remove the temporary entry
            VOBIZ_CALLS.pop(temp_stream_id, None)
            # Override direction to inbound to use inbound prompt
            direction = "inbound"
            use_inbound_prompt = True
            # Use pre-stored phone numbers if available (preserves "to" number from /vobiz/inbound)
            if pre_stored_call.get("to"):
                to_number = pre_stored_call.get("to")
            if pre_stored_call.get("from"):
                from_number = pre_stored_call.get("from")
        
        # If use_inbound_prompt query param is set, force inbound direction
        if use_inbound_prompt:
            direction = "inbound"
            logger.info(f"Using inbound prompt for call {call_uuid} (from query parameter)")
        
        # Store call info - always use "to" number as phone_number for webhook storage
        # This ensures webhook uses "to" number as primary identifier (as requested)
        VOBIZ_CALLS[stream_id] = {
            "call_uuid": call_uuid,
            "status": "connecting",
            "phone_number": to_number,  # Always use "to" number as primary phone number
            "from": from_number,
            "to": to_number,
            "direction": direction,
            "call_status": call_status,
            "data": dict(data),
            "received_at": datetime.utcnow().isoformat(),
            "use_inbound_prompt": use_inbound_prompt or (pre_stored_call is not None)
        }
        
        # Log with phone_number for clarity
        phone_number = to_number  # Use "to" as phone_number for logging
        
        logger.info(f"Vobiz answer webhook processed - direction: {direction}, phone: {phone_number}, from: {from_number}, to: {to_number}, call_uuid: {call_uuid}, stream_id: {stream_id}")
        
        # Construct WebSocket URL
        ws_url = get_websocket_url(request, stream_id)
        logger.info(f"WebSocket URL: {ws_url}")
        
        # Generate XML response
        # According to Plivo/Vobiz format, the Stream tag should contain the WebSocket URL
        # Vobiz requires valid XML response within 10 seconds
        xml_content = f'''<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-mulaw;rate=8000">
        {ws_url}
    </Stream>
</Response>'''

        # Calculate response time
        response_time = (datetime.utcnow() - start_time).total_seconds()
        logger.info(f"Returning XML response for call {call_uuid} (response time: {response_time:.3f}s)")
        
        if response_time > 5:
            logger.warning(f"Slow response time: {response_time:.3f}s (Vobiz requires < 10s)")
        
        return HTMLResponse(
            content=xml_content, 
            media_type="application/xml",
            headers={
                "X-Response-Time": f"{response_time:.3f}s",
                "X-Call-UUID": call_uuid,
                "X-Stream-ID": stream_id
            }
        )
    except Exception as e:
        # Log error but still return valid XML to prevent call failure
        logger.exception(f"Error processing answer webhook: {e}")
        error_xml = '''<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Say>An error occurred. Please try again later.</Say>
    <Hangup/>
</Response>'''
        return HTMLResponse(content=error_xml, media_type="application/xml")


@vobiz_router.api_route("/answer/{phone_number:path}", methods=["GET", "POST"])
async def vobiz_answer_with_phone(phone_number: str, request: Request):
    """Handle Vobiz answer webhook with phone number in path (for outbound calls).
    
    This endpoint accepts phone numbers in the URL path and delegates to the main handler.
    The phone number in the path is logged but the actual phone number is extracted from the webhook payload.
    """
    # Log that we received a request with phone number in path
    logger.info(f"Vobiz answer webhook called with phone number in path: {phone_number}")
    # Delegate to the main handler (which extracts phone number from webhook payload)
    return await vobiz_answer(request)


@vobiz_router.api_route("/hangup", methods=["GET", "POST"])
async def vobiz_hangup(request: Request):
    """Handle Vobiz hangup callback when a call ends."""
    try:
        if request.method == "POST":
            try:
                # Try form data first
                form_data = await request.form()
                data = dict(form_data)
            except Exception:
                # Try JSON
                if request.headers.get("content-type", "").startswith("application/json"):
                    data = await request.json()
                else:
                    data = {}
        else:
            data = dict(request.query_params)
        
        logger.info(f"Vobiz hangup callback received: {data}")
        
        # Extract call information
        call_uuid = data.get("CallUUID") or data.get("call_uuid") or data.get("CallSid")
        from_number = data.get("From") or data.get("from") or ""
        to_number = data.get("To") or data.get("to") or ""
        call_duration = data.get("CallDuration") or data.get("call_duration")
        hangup_cause = data.get("HangupCause") or data.get("hangup_cause") or data.get("CallStatus")
        
        # Find and update call in VOBIZ_CALLS if it exists
        if call_uuid:
            for stream_id, call_info in VOBIZ_CALLS.items():
                if call_info.get("call_uuid") == call_uuid:
                    call_info["status"] = "ended"
                    call_info["hangup_cause"] = hangup_cause
                    call_info["call_duration"] = call_duration
                    call_info["hangup_received_at"] = datetime.utcnow().isoformat()
                    logger.info(f"Updated call {call_uuid} (stream_id: {stream_id}) with hangup info")
                    break
        
        # Return empty response (Vobiz expects XML)
        return HTMLResponse("<Response></Response>", media_type="application/xml")
    except Exception as e:
        logger.exception(f"Error processing hangup callback: {e}")
        return HTMLResponse("<Response></Response>", media_type="application/xml")


@vobiz_router.api_route("/recording-finished", methods=["GET", "POST"])
async def vobiz_recording_finished(request: Request):
    """Handle recording finished callback."""
    try:
        if request.method == "POST":
            data = await request.form()
            logger.info(f"Recording finished: {dict(data)}")
        else:
            data = dict(request.query_params)
            logger.info(f"Recording finished (GET): {data}")
    except Exception as e:
        logger.warning(f"Error processing recording finished callback: {e}")
        data = {}
    
    return HTMLResponse("<Response></Response>", media_type="application/xml")


@vobiz_router.get("/test")
async def test_vobiz_endpoint(request: Request):
    """Test endpoint to verify Vobiz webhook is accessible."""
    logger.info(f"Test endpoint called from {request.client.host if request.client else 'unknown'}")
    return JSONResponse({
        "status": "ok",
        "message": "Vobiz webhook endpoint is accessible",
        "timestamp": datetime.utcnow().isoformat(),
        "answer_url": f"{request.base_url}vobiz/answer"
    })


@vobiz_router.post("/test-answer")
async def test_answer_endpoint(request: Request):
    """
    Test endpoint to simulate Vobiz answer webhook.
    Useful for testing the answer endpoint without making actual calls.
    Call this endpoint with curl to test the answer URL.
    """
    logger.info(f"Test answer endpoint called - this is a simple test endpoint")
    
    # Return test XML response
    xml_content = '''<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Say>Test endpoint is working correctly</Say>
</Response>'''
    
    return HTMLResponse(content=xml_content, media_type="application/xml")


@vobiz_router.get("/diagnostics")
async def vobiz_diagnostics(request: Request):
    """
    Comprehensive diagnostics endpoint to check Vobiz configuration and connectivity.
    """
    diagnostics = {
        "timestamp": datetime.utcnow().isoformat(),
        "server_info": {
            "host": settings.HOST,
            "answer_url": f"{request.base_url}vobiz/answer",
            "websocket_base": get_websocket_url(request, "test-stream-id").replace("/ws/vobiz/test-stream-id", ""),
        },
        "vobiz_config": {
            "auth_id_configured": bool(settings.VOBIZ_AUTH_ID),
            "auth_token_configured": bool(settings.VOBIZ_AUTH_TOKEN),
            "phone_number": settings.VOBIZ_PHONE_NUMBER or "Not set",
        },
        "recent_webhooks": {
            "total_calls": len(VOBIZ_CALLS),
            "active_calls": len([c for c in VOBIZ_CALLS.values() if c.get("status") == "active"]),
            "recent": list(VOBIZ_CALLS.values())[-5:] if VOBIZ_CALLS else []
        },
        "connectivity_tests": {
            "answer_endpoint": f"{request.base_url}vobiz/answer",
            "test_endpoint": f"{request.base_url}vobiz/test",
            "status_endpoint": f"{request.base_url}vobiz/status",
        },
        "recommendations": []
    }
    
    # Add recommendations
    if not settings.VOBIZ_AUTH_ID or not settings.VOBIZ_AUTH_TOKEN:
        diagnostics["recommendations"].append("Configure VOBIZ_AUTH_ID and VOBIZ_AUTH_TOKEN")
    
    if "ngrok" in settings.HOST and "ngrok-free" in settings.HOST:
        diagnostics["recommendations"].append(
            "Using ngrok free tier - ensure tunnel is active and consider ngrok paid tier for production"
        )
    
    if not diagnostics["recent_webhooks"]["total_calls"]:
        diagnostics["recommendations"].append(
            "No webhooks received yet - verify Answer URL in Vobiz dashboard matches the answer_url above"
        )
    
    return JSONResponse(diagnostics)


@vobiz_router.get("/status")
async def vobiz_status(request: Request):
    """Get current Vobiz configuration status and recent calls."""
    auth_id = settings.VOBIZ_AUTH_ID
    auth_token = settings.VOBIZ_AUTH_TOKEN
    phone_number = settings.VOBIZ_PHONE_NUMBER
    
    # Determine public URL
    protocol = "https" if "localhost" not in settings.HOST else "http"
    host = settings.HOST
    if "://" in host:
        protocol = host.split("://")[0]
        host = host.split("://")[1]
    
    base_url = f"{protocol}://{host}"
    answer_url = f"{base_url}/vobiz/answer"
    ws_base = f"wss://{host}" if protocol == "https" else f"ws://{host}"
    
    status = {
        "configured": bool(auth_id and auth_token),
        "auth_id": auth_id if auth_id else "Not set",
        "phone_number": phone_number if phone_number else "Not set (will auto-fetch)",
        "host": settings.HOST,
        "answer_url": answer_url,
        "websocket_base": ws_base,
        "active_calls": len([c for c in VOBIZ_CALLS.values() if c.get("status") == "active"]),
        "total_calls_tracked": len(VOBIZ_CALLS),
        "recent_calls": list(VOBIZ_CALLS.values())[-5:] if VOBIZ_CALLS else []
    }
    
    return JSONResponse(status)


@vobiz_router.get("/webhook-log")
async def webhook_log():
    """Get recent webhook calls for debugging."""
    # Return recent calls with their data
    recent_calls = []
    for stream_id, call_data in list(VOBIZ_CALLS.items())[-10:]:
        recent_calls.append({
            "stream_id": stream_id,
            "call_uuid": call_data.get("call_uuid"),
            "status": call_data.get("status"),
            "direction": call_data.get("direction"),
            "phone_number": call_data.get("phone_number"),
            "from": call_data.get("from"),
            "to": call_data.get("to"),
            "received_at": call_data.get("received_at"),
            "webhook_data": call_data.get("data", {})
        })
    
    return JSONResponse({
        "total_calls": len(VOBIZ_CALLS),
        "recent_calls": recent_calls
    })


class InboundConfig(BaseModel):
    phone_number: str
    prompt: str


@vobiz_router.post("/config/inbound")
async def config_inbound_agent(config: InboundConfig):
    """Configure the inbound agent for a specific phone number."""
    try:
        # Update config
        AGENT_CONFIG[config.phone_number] = config.prompt
        save_agent_config()
        
        # Also update default if it's the first one or requested (optional logic)
        # For now, just saving specific mapping
        
        return JSONResponse({
            "status": "success", 
            "message": f"Inbound prompt updated for {config.phone_number}",
            "config": config.dict()
        })
    except Exception as e:
        logger.error(f"Failed to update inbound config: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to update config: {str(e)}")


async def fetch_first_phone_number(auth_id: str, auth_token: str) -> Optional[str]:
    """
    Fetch the first phone number from Vobiz account.
    
    Args:
        auth_id: Vobiz Auth ID
        auth_token: Vobiz Auth Token
        
    Returns:
        First phone number (e164 format) or None if not found
    """
    headers = {
        "X-Auth-ID": auth_id,
        "X-Auth-Token": auth_token,
    }
    
    session = await get_global_session()
    
    # First, try to get account details to find the correct account_id
    account_id = auth_id
    try:
        account_url = f"https://api.vobiz.ai/api/v1/Account/{auth_id}/"
        async with session.get(account_url, headers=headers) as resp:
            if resp.status == 200:
                account_data = await resp.json()
                # Check if account has an account_id field that's different from auth_id
                if "account_id" in account_data:
                    account_id = account_data.get("account_id")
                    logger.info(f"Found account_id: {account_id} (auth_id: {auth_id})")
    except Exception as e:
        logger.debug(f"Could not fetch account details, using auth_id as account_id: {e}")
    
    # Try the official Vobiz API endpoints for phone numbers
    # According to Vobiz docs: /v1/Account/{auth_id}/PhoneNumber/
    urls_to_try = [
        f"https://api.vobiz.ai/api/v1/Account/{account_id}/PhoneNumber/",
        f"https://api.vobiz.ai/api/v1/account/{account_id}/PhoneNumber/",
        f"https://api.vobiz.ai/api/v1/Account/{account_id}/numbers",
        f"https://api.vobiz.ai/api/v1/account/{account_id}/numbers",
    ]
    
    for url in urls_to_try:
        try:
            async with session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    # Try different response formats
                    numbers = data.get("objects", []) or data.get("items", []) or data.get("numbers", [])
                    if numbers and len(numbers) > 0:
                        first_number_obj = numbers[0]
                        # Try different field names for phone number
                        first_number = (
                            first_number_obj.get("e164") or 
                            first_number_obj.get("number") or
                            first_number_obj.get("phone_number") or
                            first_number_obj.get("phoneNumber")
                        )
                        if first_number:
                            logger.info(f"Fetched first phone number: {first_number}")
                            return first_number
                    else:
                        logger.warning(f"No phone numbers found in account (tried {url})")
                        continue
                elif resp.status == 403:
                    # Try next URL if we get 403
                    logger.debug(f"Got 403 with {url}, trying next URL...")
                    continue
                else:
                    text = await resp.text()
                    logger.debug(f"Failed to fetch phone numbers from {url}: {resp.status} - {text}")
                    continue
        except Exception as e:
            logger.debug(f"Error with {url}: {e}, trying next URL...")
            continue
    
    # If all endpoints fail, try the legacy IncomingPhoneNumber endpoint as fallback
    try:
        legacy_url = f"https://api.vobiz.ai/api/v1/Account/{auth_id}/IncomingPhoneNumber/"
        async with session.get(legacy_url, headers=headers) as resp:
            if resp.status == 200:
                data = await resp.json()
                numbers = data.get("objects", [])
                if numbers and len(numbers) > 0:
                    first_number_obj = numbers[0]
                    # Try different field names
                    first_number = (
                        first_number_obj.get("e164") or 
                        first_number_obj.get("number") or
                        first_number_obj.get("phone_number")
                    )
                    if first_number:
                        logger.info(f"Fetched first phone number from legacy endpoint: {first_number}")
                        return first_number
    except Exception as e:
        logger.debug(f"Legacy endpoint also failed: {e}")
    
    return None


@vobiz_router.post("/setup")
async def setup_vobiz_application(request: Request):
    """
    Auto-configure Vobiz Application and Phone Number.
    1. Fetches the first phone number from account.
    2. Creates/Updates 'SwasthyaAI' Application with current webhook URL.
    3. Links the first phone number to this Application.
    """
    auth_id = settings.VOBIZ_AUTH_ID
    auth_token = settings.VOBIZ_AUTH_TOKEN
    
    if not auth_id or not auth_token:
        raise HTTPException(status_code=500, detail="Vobiz credentials not configured")
    
    # Fetch first phone number from account
    phone_number = await fetch_first_phone_number(auth_id, auth_token)
    if not phone_number:
        # Fallback to configured number if available
        phone_number = settings.VOBIZ_PHONE_NUMBER
        if not phone_number:
            raise HTTPException(status_code=500, detail="No phone numbers found in account and VOBIZ_PHONE_NUMBER not configured")
        logger.info(f"Using configured phone number: {phone_number}")
    else:
        logger.info(f"Using fetched phone number: {phone_number}")

    # Determine public URL
    protocol = "https" if "localhost" not in settings.HOST else "http"
    host = settings.HOST
    # If host has protocol, strip it
    if "://" in host:
        protocol = host.split("://")[0]
        host = host.split("://")[1]
        
    base_url = f"{protocol}://{host}"
    answer_url = f"{base_url}/vobiz/answer"
    
    logger.info(f"Configuring Vobiz with Answer URL: {answer_url}")
    
    session = await get_global_session()
    headers = {
        "X-Auth-ID": auth_id,
        "X-Auth-Token": auth_token,
        "Content-Type": "application/json"
    }
    
    try:
        # 1. Check/Create Application using official Vobiz API
        # Reference: https://www.docs.vobiz.ai/applications/create-application
        app_id = None
        apps_url = f"https://api.vobiz.ai/api/v1/Account/{auth_id}/Application/"
        
        # First, check if application already exists
        async with session.get(apps_url, headers=headers) as resp:
            if resp.status == 200:
                data = await resp.json()
                apps = data.get("objects", [])
                for app in apps:
                    if app.get("app_name") == "SwasthyaAI":
                        app_id = app.get("app_id")
                        logger.info(f"Found existing application 'SwasthyaAI' with ID: {app_id}")
                        break
        
        if app_id:
            # Update existing application
            # Using POST method to update (Vobiz API pattern)
            logger.info(f"Updating existing application: {app_id}")
            update_url = f"{apps_url}{app_id}/"
            update_payload = {
                "app_name": "SwasthyaAI",
                "answer_url": answer_url,
                "answer_method": "POST"
            }
            async with session.post(update_url, headers=headers, json=update_payload) as resp:
                if resp.status >= 400:
                    text = await resp.text()
                    logger.error(f"Failed to update application: {resp.status} - {text}")
                    raise Exception(f"Failed to update application: {text}")
                logger.info(f"Application {app_id} updated successfully")
        else:
            # Create new application using official API format
            # Required fields: app_name, answer_url
            # Optional: answer_method (defaults to POST)
            logger.info("Creating new application 'SwasthyaAI' using Vobiz API")
            create_payload = {
                "app_name": "SwasthyaAI",
                "answer_url": answer_url,
                "answer_method": "POST"
            }
            async with session.post(apps_url, headers=headers, json=create_payload) as resp:
                if resp.status == 201:
                    # Success response: 201 Created
                    data = await resp.json()
                    app_id = data.get("app_id")
                    if not app_id:
                        # Try alternative field names
                        app_id = data.get("appId") or data.get("id")
                    if app_id:
                        logger.info(f"Application created successfully with ID: {app_id}")
                    else:
                        logger.warning(f"Application created but app_id not found in response: {data}")
                        raise Exception("Failed to extract app_id from create response")
                elif resp.status >= 400:
                    # Error response format from API
                    try:
                        error_data = await resp.json()
                        error_msg = error_data.get("error", "Unknown error")
                        error_details = error_data.get("details", {})
                        error_text = f"{error_msg}"
                        if error_details:
                            error_text += f" - Details: {error_details}"
                        logger.error(f"Failed to create application: {resp.status} - {error_text}")
                        raise Exception(f"Failed to create application: {error_text}")
                    except Exception:
                        text = await resp.text()
                        logger.error(f"Failed to create application: {resp.status} - {text}")
                        raise Exception(f"Failed to create application: {text}")
                else:
                    # Unexpected status code
                    text = await resp.text()
                    logger.error(f"Unexpected status code when creating application: {resp.status} - {text}")
                    raise Exception(f"Unexpected response when creating application: {resp.status}")
        
        if not app_id:
            raise Exception("Failed to get App ID after create/update operation")
            
        # 2. Link Phone Number to Application
        # According to Vobiz docs: POST /v1/Account/{auth_id}/PhoneNumber/{number_id}/
        if phone_number:
            number_id = None
            number_obj = None
            
            # Try different API endpoints to find the phone number
            phone_number_urls = [
                f"https://api.vobiz.ai/api/v1/Account/{auth_id}/PhoneNumber/",
                f"https://api.vobiz.ai/api/v1/account/{auth_id}/PhoneNumber/",
                f"https://api.vobiz.ai/api/v1/Account/{auth_id}/IncomingPhoneNumber/",
            ]
            
            for numbers_url in phone_number_urls:
                try:
                    async with session.get(numbers_url, headers=headers) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            numbers = data.get("objects", []) or data.get("items", []) or data.get("numbers", [])
                            for num in numbers:
                                # Check exact match or with/without +
                                n = num.get("number") or num.get("e164") or num.get("phone_number") or ""
                                # Normalize for comparison
                                def normalize_num(n_str: str) -> str:
                                    return n_str.replace("+", "").replace(" ", "").replace("-", "")
                                
                                if normalize_num(n) == normalize_num(phone_number):
                                    number_id = num.get("number_id") or num.get("id") or num.get("phone_number_id")
                                    number_obj = num
                                    break
                            
                            if number_id:
                                break
                except Exception as e:
                    logger.debug(f"Error fetching numbers from {numbers_url}: {e}")
                    continue
            
            if number_id:
                logger.info(f"Found phone number {phone_number} with ID: {number_id}")
                # Update phone number to link to application
                # Try different update endpoints
                update_urls = [
                    f"https://api.vobiz.ai/api/v1/Account/{auth_id}/PhoneNumber/{number_id}/",
                    f"https://api.vobiz.ai/api/v1/account/{auth_id}/PhoneNumber/{number_id}/",
                    f"https://api.vobiz.ai/api/v1/Account/{auth_id}/IncomingPhoneNumber/{number_id}/",
                ]
                
                linked = False
                for update_url in update_urls:
                    try:
                        async with session.post(update_url, headers=headers, json={
                            "app_id": app_id
                        }) as resp:
                            if resp.status in [200, 201, 204]:
                                logger.info(f"Successfully linked number {phone_number} (ID: {number_id}) to App {app_id}")
                                linked = True
                                break
                            elif resp.status >= 400:
                                text = await resp.text()
                                logger.debug(f"Failed to link number via {update_url}: {resp.status} - {text}")
                                continue
                    except Exception as e:
                        logger.debug(f"Error linking number via {update_url}: {e}")
                        continue
                
                if not linked:
                    logger.warning(f"Could not link phone number {phone_number} to application. Please link manually in Vobiz dashboard.")
            else:
                logger.warning(f"Phone number {phone_number} not found in Vobiz account. Please verify the number exists.")
        
        # Verify the configuration by checking if we can access the answer URL
        # (This is just a check, not a requirement)
        verification_info = {
            "answer_url_configured": answer_url,
            "note": "Please verify this URL is publicly accessible and returns valid XML"
        }
        
        return JSONResponse({
            "status": "success",
            "message": "Vobiz configured successfully",
            "app_id": app_id,
            "phone_number": phone_number,
            "answer_url": answer_url,
            "verification": verification_info,
            "next_steps": [
                "1. Verify in Vobiz dashboard that the Application 'SwasthyaAI' has the correct answer_url",
                "2. Verify that your phone number is linked to this Application",
                "3. Test the answer URL: curl -X POST " + answer_url,
                "4. Make a test call to your phone number",
                "5. Check /vobiz/webhook-log to see if webhooks are being received"
            ]
        })
        
    except Exception as e:
        logger.exception("Vobiz setup failed")
        raise HTTPException(status_code=500, detail=str(e))

