"""
Admin API routes for authentication and dashboard.
"""

import os
import jwt
from datetime import datetime, timedelta
from typing import Dict, Any
from fastapi import APIRouter, HTTPException, Depends, Header, BackgroundTasks
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel

from services.database_service import DatabaseService

admin_router = APIRouter(prefix="/admin", tags=["admin"])
security = HTTPBearer()

# JWT Secret (should be in environment variable in production)
JWT_SECRET = os.environ.get("JWT_SECRET", "your-secret-key-change-in-production")
JWT_ALGORITHM = "HS256"
JWT_EXPIRATION_HOURS = 24


class LoginRequest(BaseModel):
    """Login request model."""
    email: str
    password: str


class LoginResponse(BaseModel):
    """Login response model."""
    token: str
    user: Dict[str, Any]


def create_access_token(data: dict) -> str:
    """Create JWT access token."""
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(hours=JWT_EXPIRATION_HOURS)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)
    return encoded_jwt


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)) -> Dict[str, Any]:
    """Verify JWT token."""
    try:
        token = credentials.credentials
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


@admin_router.post("/login", response_model=LoginResponse)
async def login(request: LoginRequest):
    """Admin login endpoint."""
    user = DatabaseService.authenticate_admin(request.email, request.password)
    
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    
    # Create JWT token
    token_data = {
        "sub": str(user["id"]),
        "email": user["email"]
    }
    token = create_access_token(token_data)
    
    return LoginResponse(
        token=token,
        user={
            "id": user["id"],
            "email": user["email"]
        }
    )


@admin_router.get("/analytics")
async def get_analytics(payload: Dict[str, Any] = Depends(verify_token)):
    """Get dashboard analytics."""
    analytics = DatabaseService.get_analytics()
    return analytics


@admin_router.get("/reports")
async def get_reports(
    limit: int = 50,
    offset: int = 0,
    phone_number: str = None,
    payload: Dict[str, Any] = Depends(verify_token)
):
    """Get reports with pagination support."""
    try:
        # Validate pagination parameters
        limit = min(max(1, limit), 200)  # Clamp between 1 and 200
        offset = max(0, offset)
        
        result = DatabaseService.get_reports(limit=limit, offset=offset, phone_number=phone_number)
        return result
    except Exception as e:
        import traceback
        error_detail = f"Error fetching reports: {str(e)}\n{traceback.format_exc()}"
        raise HTTPException(status_code=500, detail=error_detail)


@admin_router.post("/reports/sync")
async def sync_reports(payload: Dict[str, Any] = Depends(verify_token)):
    """Sync report files from filesystem to database."""
    from pathlib import Path
    from api.routes import RESULTS_FOLDER
    
    try:
        result = DatabaseService.sync_reports_from_filesystem(str(RESULTS_FOLDER))
        return result
    except Exception as e:
        import traceback
        error_detail = f"Error syncing reports: {str(e)}\n{traceback.format_exc()}"
        raise HTTPException(status_code=500, detail=error_detail)


@admin_router.get("/report/{phone_number}")
async def get_report_content(
    phone_number: str,
    report_id: int = None,
    payload: Dict[str, Any] = Depends(verify_token)
):
    """Get report content for a phone number from database (fast retrieval). Returns JSON data."""
    import json
    try:
        report = DatabaseService.get_report_content(phone_number, report_id)
        
        if not report:
            raise HTTPException(status_code=404, detail="Report not found")
        
        # If content is missing, try to read from file as fallback
        if not report.get('content'):
            from pathlib import Path
            from api.routes import RESULTS_FOLDER
            
            file_path = RESULTS_FOLDER / report['filename']
            if file_path.exists():
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        content = f.read()
                    # Update database with content for future requests
                    DatabaseService.save_report(
                        report['phone_number'],
                        report['filename'],
                        str(file_path),
                        content
                    )
                    report['content'] = content
                except Exception:
                    pass
        
        if not report.get('content'):
            raise HTTPException(status_code=404, detail="Report content not found")
        
        # Parse JSON content
        try:
            # Try to parse as JSON
            json_data = json.loads(report['content'])
        except json.JSONDecodeError:
            # If it's not valid JSON (e.g., old markdown format), return as-is
            # This handles backward compatibility with old markdown reports
            json_data = {"raw_content": report['content'], "format": "legacy_markdown"}
        
        return {
            "data": json_data,
            "filename": report['filename'],
            "phone_number": report['phone_number'],
            "created_at": report['created_at'].isoformat() if report.get('created_at') else None
        }
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        error_detail = f"Error fetching report content: {str(e)}\n{traceback.format_exc()}"
        raise HTTPException(status_code=500, detail=error_detail)


class UpdateAnalysisRequest(BaseModel):
    """Request model for updating analysis result."""
    analysis_data: Dict[str, Any]


@admin_router.get("/analysis-results")
async def get_all_analysis_results(payload: Dict[str, Any] = Depends(verify_token)):
    """Get all analysis results."""
    results = DatabaseService.get_all_analysis_results()
    return {"results": results}


@admin_router.get("/analysis-result/{phone_number}")
async def get_analysis_result(phone_number: str, call_id: str = None, payload: Dict[str, Any] = Depends(verify_token)):
    """Get analysis result for a phone number."""
    result = DatabaseService.get_analysis_result(phone_number, call_id)
    if not result:
        raise HTTPException(status_code=404, detail="Analysis result not found")
    return result


@admin_router.put("/analysis-result/{result_id}")
async def update_analysis_result(result_id: int, request: UpdateAnalysisRequest, payload: Dict[str, Any] = Depends(verify_token), background_tasks: BackgroundTasks = None):
    """Update analysis result (admin edit) and trigger outbound call."""
    from fastapi import BackgroundTasks
    import httpx
    
    user_id = payload.get("sub")
    try:
        user_id_int = int(user_id) if user_id else None
    except (ValueError, TypeError):
        user_id_int = None
    
    # Get the analysis result to get phone number
    result = DatabaseService.get_analysis_result_by_id(result_id)
    if not result:
        raise HTTPException(status_code=404, detail="Analysis result not found")
    
    phone_number = result.get('phone_number')
    if not phone_number:
        raise HTTPException(status_code=400, detail="Phone number not found in analysis result")
    
    # Update the analysis result
    success = DatabaseService.update_analysis_result(result_id, request.analysis_data, user_id_int)
    if not success:
        raise HTTPException(status_code=404, detail="Analysis result not found")
    
    # Store analysis data for outbound call (so it's available when call starts)
    # Store in both formats (with and without +) to ensure it's found
    from api.routes import ANALYZE_TRANSCRIPT_RESULTS
    ANALYZE_TRANSCRIPT_RESULTS[phone_number] = request.analysis_data
    # Also store with + prefix if not present
    if not phone_number.startswith("+"):
        ANALYZE_TRANSCRIPT_RESULTS[f"+{phone_number}"] = request.analysis_data
    else:
        ANALYZE_TRANSCRIPT_RESULTS[phone_number[1:]] = request.analysis_data
    
    # Trigger outbound call in background
    if background_tasks:
        background_tasks.add_task(trigger_outbound_call_with_analysis, phone_number, request.analysis_data)
    
    return {
        "success": True, 
        "message": "Analysis result updated successfully. Outbound call initiated.",
        "phone_number": phone_number
    }


async def trigger_outbound_call_with_analysis(phone_number: str, analysis_data: Dict[str, Any]):
    """Trigger outbound call via Vobiz API with analysis data."""
    import httpx
    from loguru import logger
    
    # Vobiz API credentials (from user's curl command)
    AUTH_ID = "MA_JQHZTFIX"
    AUTH_TOKEN = "Ob8uOQUfU8nu2tu8J5Beg8IBHFaMg0CiTyE4wfL1iUDVk0fUse6ukQLeRYPX9fVD"
    FROM_NUMBER = "+918071387176"  # Fixed from number
    
    # Format phone number (ensure it has + prefix for API, but use without + for URL path)
    to_number = phone_number
    if not to_number.startswith("+"):
        to_number = f"+{to_number}"
    
    # Remove + from phone_number for URL path (as shown in curl example)
    phone_number_for_url = phone_number.replace("+", "")
    
    # Construct answer URL with patient phone number in path
    # Using the ngrok URL from the curl example
    answer_url = f"https://selfrestrained-joanne-oxidable.ngrok-free.dev/vobiz/answer/{phone_number_for_url}"
    
    # Vobiz API endpoint
    api_url = f"https://api.vobiz.ai/api/v1/Account/{AUTH_ID}/Call/"
    
    headers = {
        "X-Auth-ID": AUTH_ID,
        "X-Auth-Token": AUTH_TOKEN,
        "Content-Type": "application/json"
    }
    
    payload = {
        "from": FROM_NUMBER,
        "to": to_number,
        "answer_url": answer_url,
        "answer_method": "POST"
    }
    
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(api_url, headers=headers, json=payload)
            response.raise_for_status()
            result = response.json()
            
            call_uuid = result.get("request_uuid") or result.get("call_uuid")
            logger.info(f"Outbound call initiated for {phone_number}, call_uuid: {call_uuid}, answer_url: {answer_url}")
            
            return {
                "success": True,
                "call_uuid": call_uuid,
                "phone_number": phone_number
            }
    except httpx.HTTPStatusError as e:
        logger.error(f"Vobiz API error: {e.response.status_code} - {e.response.text}")
        raise
    except Exception as e:
        logger.error(f"Error triggering outbound call: {e}")
        raise

