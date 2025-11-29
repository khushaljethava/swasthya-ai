"""
FastAPI webhook receiver for call end events.

This endpoint receives webhook POST requests when calls end, containing:
- Transcript data
- Call metrics
- Usage metrics
- Latency metrics
- Call information
"""

from datetime import datetime
from typing import Dict, Any, Optional
from fastapi import FastAPI, Request, HTTPException, BackgroundTasks
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
import json
import httpx

# Global dictionary to store webhook data by phone number
webhook_data_store: Dict[str, Dict[str, Any]] = {}

# Import database service
try:
    from services.database_service import DatabaseService
    DB_AVAILABLE = True
except ImportError:
    logger.warning("Database service not available, webhook data will only be stored in memory")
    DB_AVAILABLE = False

# Initialize FastAPI app
app = FastAPI(
    title="Call Webhook Receiver",
    description="Receives webhook POST requests when calls end",
    version="1.0.0"
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:3000/"],  # React dev server
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
async def root():
    """Health check endpoint."""
    return {
        "status": "ok",
        "service": "Call Webhook Receiver",
        "timestamp": datetime.utcnow().isoformat() + "Z"
    }


async def trigger_analysis(phone_number: str):
    """Background task to trigger transcript analysis."""
    try:
        analysis_url = "http://localhost:8000/analyze_transcript"
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                analysis_url,
                json={"mobile_number": phone_number},
                headers={"accept": "application/json"}
            )
            if response.status_code == 200:
                logger.info(f"Successfully triggered analysis for {phone_number}")
            else:
                logger.warning(f"Analysis trigger returned status {response.status_code} for {phone_number}")
    except Exception as e:
        logger.error(f"Error triggering analysis for {phone_number}: {e}")


@app.post("/webhook")
async def receive_webhook(request: Request, background_tasks: BackgroundTasks):
    """
    Receive webhook POST request with call data.
    
    Expected payload structure:
    {
        "stream_id": str,
        "call_id": str,
        "call_info": {
            "from": str,
            "to": str,
            "direction": str,
            "status": str,
            "websocket_url": str
        },
        "transcript": {
            "full_text": str,
            "message_count": int,
            "messages": list
        },
        "metrics": dict,
        "usage_metrics": dict,
        "latency_metrics": dict,
        "timestamp": str
    }
    """
    try:
        # Parse JSON payload
        payload = await request.json()
        print(payload)
        # Extract key information
        stream_id = payload.get("stream_id", "unknown")
        call_id = payload.get("call_id", "unknown")
        call_info = payload.get("call_info", {})
        transcript = payload.get("transcript", {})
        metrics = payload.get("metrics", {})
        usage_metrics = payload.get("usage_metrics", {})
        latency_metrics = payload.get("latency_metrics", {})
        timestamp = payload.get("timestamp", datetime.utcnow().isoformat() + "Z")
        
        # Log received webhook
        logger.info(f"Received webhook for call_id={call_id}, stream_id={stream_id}")
        logger.info(f"Call direction: {call_info.get('direction', 'unknown')}")
        logger.info(f"From: {call_info.get('from', 'unknown')} To: {call_info.get('to', 'unknown')}")
        logger.info(f"Transcript message count: {transcript.get('message_count', 0)}")
        
        # Log transcript (truncated for readability)
        full_text = transcript.get("full_text", "")
        if full_text:
            transcript_preview = full_text[:200] + "..." if len(full_text) > 200 else full_text
            logger.info(f"Transcript preview: {transcript_preview}")
        
        # Log metrics if available
        if metrics:
            logger.info(f"Metrics: {json.dumps(metrics, indent=2)}")
        if usage_metrics:
            logger.info(f"Usage metrics: {json.dumps(usage_metrics, indent=2)}")
        if latency_metrics:
            logger.info(f"Latency metrics: {json.dumps(latency_metrics, indent=2)}")
        
        # Save webhook data to global dict with phone number as key
        # Use "to" phone number as primary identifier (as requested)
        phone_number = call_info.get("to", "unknown")
        if phone_number == "unknown":
            # Fallback to "from" if "to" is not available
            phone_number = call_info.get("from", "unknown")
        
        # Also check if phone_number is provided at root level of payload
        if phone_number == "unknown" and "phone_number" in payload:
            phone_number = payload.get("phone_number", "unknown")
        
        if phone_number != "unknown":
            webhook_data_store[phone_number] = payload
            logger.info(f"Saved webhook data for phone number: {phone_number}")
            
            # Save to database if available
            if DB_AVAILABLE:
                try:
                    call_record_data = {
                        'phone_number': phone_number,
                        'call_id': call_id,
                        'stream_id': stream_id,
                        'direction': call_info.get('direction', 'unknown'),
                        'status': call_info.get('status', 'completed'),
                        'from': call_info.get('from'),
                        'to': call_info.get('to'),
                        'transcript': transcript
                    }
                    DatabaseService.upsert_call_record(call_record_data)
                    logger.info(f"Saved call record to database for phone: {phone_number}")
                    
                    # Auto-trigger analysis in background
                    try:
                        background_tasks.add_task(trigger_analysis, phone_number)
                    except Exception as bg_error:
                        logger.warning(f"Failed to trigger background analysis: {bg_error}")
                except Exception as db_error:
                    logger.error(f"Failed to save call record to database: {db_error}")
        else:
            logger.warning("Could not extract phone number from call_info, data not saved")
        
        # Return success response
        return JSONResponse(
            status_code=200,
            content={
                "status": "success",
                "message": "Webhook received successfully",
                "call_id": call_id,
                "stream_id": stream_id,
                "received_at": datetime.utcnow().isoformat() + "Z"
            }
        )
        
    except json.JSONDecodeError as e:
        logger.error(f"Invalid JSON in webhook payload: {e}")
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {str(e)}")
    except Exception as e:
        logger.exception(f"Error processing webhook: {e}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


@app.post("/webhook/raw")
async def receive_webhook_raw(request: Request, background_tasks: BackgroundTasks):
    """
    Receive webhook POST request with nested data structure and store it.
    
    Expected payload structure:
    {
        "status": "success",
        "phone_number": str,
        "data": {
            "stream_id": str,
            "call_id": str,
            "call_info": {...},
            "transcript": {...},
            ...
        }
    }
    """
    try:
        payload = await request.json()
        logger.info(f"Received raw webhook: {json.dumps(payload, indent=2)}")
        
        # Extract nested data structure
        call_data = payload.get("data", payload)  # Use nested data if available, otherwise use root
        phone_number = payload.get("phone_number")  # Try root level first
        
        # Extract key information from nested structure
        stream_id = call_data.get("stream_id", "unknown")
        call_id = call_data.get("call_id", "unknown")
        call_info = call_data.get("call_info", {})
        transcript = call_data.get("transcript", {})
        metrics = call_data.get("metrics", {})
        usage_metrics = call_data.get("usage_metrics", {})
        latency_metrics = call_data.get("latency_metrics", {})
        timestamp = call_data.get("timestamp", datetime.utcnow().isoformat() + "Z")
        
        # If phone_number not at root, extract from call_info
        # Use "to" phone number as primary identifier (as requested)
        if not phone_number or phone_number == "unknown":
            phone_number = call_info.get("to", "unknown")
            if phone_number == "unknown":
                # Fallback to "from" if "to" is not available
                phone_number = call_info.get("from", "unknown")
        
        # Log received webhook
        logger.info(f"Received raw webhook for call_id={call_id}, stream_id={stream_id}")
        logger.info(f"Call direction: {call_info.get('direction', 'unknown')}")
        logger.info(f"From: {call_info.get('from', 'unknown')} To: {call_info.get('to', 'unknown')}")
        logger.info(f"Transcript message count: {transcript.get('message_count', 0)}")
        
        # Log transcript (truncated for readability)
        full_text = transcript.get("full_text", "")
        if full_text:
            transcript_preview = full_text[:200] + "..." if len(full_text) > 200 else full_text
            logger.info(f"Transcript preview: {transcript_preview}")
        
        # Store webhook data
        if phone_number != "unknown":
            webhook_data_store[phone_number] = call_data  # Store the actual call data, not the wrapper
            logger.info(f"Saved webhook data for phone number: {phone_number}")
            
            # Save to database if available
            if DB_AVAILABLE:
                try:
                    call_record_data = {
                        'phone_number': phone_number,
                        'call_id': call_id,
                        'stream_id': stream_id,
                        'direction': call_info.get('direction', 'unknown'),
                        'status': call_info.get('status', 'completed'),
                        'from': call_info.get('from'),
                        'to': call_info.get('to'),
                        'transcript': transcript
                    }
                    DatabaseService.upsert_call_record(call_record_data)
                    logger.info(f"Saved call record to database for phone: {phone_number}")
                    
                    # Auto-trigger analysis in background
                    try:
                        background_tasks.add_task(trigger_analysis, phone_number)
                    except Exception as bg_error:
                        logger.warning(f"Failed to trigger background analysis: {bg_error}")
                except Exception as db_error:
                    logger.error(f"Failed to save call record to database: {db_error}")
        else:
            logger.warning("Could not extract phone number from payload, data not saved")
        
        return JSONResponse(
            status_code=200,
            content={
                "status": "success",
                "message": "Webhook received and stored successfully",
                "call_id": call_id,
                "stream_id": stream_id,
                "phone_number": phone_number,
                "received_at": datetime.utcnow().isoformat() + "Z"
            }
        )
    except Exception as e:
        logger.exception(f"Error processing raw webhook: {e}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


@app.get("/webhook/data/{phone_number}")
async def get_webhook_data(phone_number: str):
    """
    Fetch webhook data for a specific phone number.
    
    Args:
        phone_number: The phone number to fetch webhook data for
        
    Returns:
        JSON response containing the webhook data for the phone number
    """
    try:
        if phone_number not in webhook_data_store:
            raise HTTPException(
                status_code=404,
                detail=f"No webhook data found for phone number: {phone_number}"
            )
        
        data = webhook_data_store[phone_number]
        logger.info(f"Retrieved webhook data for phone number: {phone_number}")
        
        return JSONResponse(
            status_code=200,
            content={
                "status": "success",
                "phone_number": phone_number,
                "data": data,
                "retrieved_at": datetime.utcnow().isoformat() + "Z"
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error retrieving webhook data: {e}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


@app.get("/webhook/data")
async def list_all_webhook_data():
    """
    List all phone numbers that have webhook data stored.
    
    Returns:
        JSON response containing list of phone numbers with stored data
    """
    try:
        phone_numbers = list(webhook_data_store.keys())
        logger.info(f"Retrieved list of {len(phone_numbers)} phone numbers with webhook data")
        
        return JSONResponse(
            status_code=200,
            content={
                "status": "success",
                "count": len(phone_numbers),
                "phone_numbers": phone_numbers,
                "retrieved_at": datetime.utcnow().isoformat() + "Z"
            }
        )
    except Exception as e:
        logger.exception(f"Error listing webhook data: {e}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)

