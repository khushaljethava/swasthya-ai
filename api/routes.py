"""API route handlers."""

import json
import os
import random
import re
import string
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, Any

import httpx
from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from langchain_core.messages import HumanMessage

from config import settings
from models import TranscriptRequest, PDFUploadResponse, MobileNumberRequest
from services.pdf_service import PDFService
from services.lancedb_service import LanceDBService
from agents import create_supervisor_workflow

# Initialize router
router = APIRouter()

# Initialize services
pdf_service = PDFService()
lancedb_service = LanceDBService()

# Initialize supervisor workflow (lazy)
_supervisor_app = None

# Global dictionary to store analyze_transcript results
# Key: phone_number (str), Value: result JSON (Dict[str, Any])
ANALYZE_TRANSCRIPT_RESULTS: Dict[str, Dict[str, Any]] = {}

# ANALYZE_TRANSCRIPT_RESULTS.update()
# Results folder path
RESULTS_FOLDER = Path("results")
RESULTS_FOLDER.mkdir(exist_ok=True)


def get_supervisor_app():
    """Lazy initialization of supervisor workflow."""
    global _supervisor_app
    if _supervisor_app is None:
        _supervisor_app = create_supervisor_workflow()
    return _supervisor_app


@router.post("/analyze_transcript")
async def analyze_transcript(req: MobileNumberRequest) -> Dict[str, Any]:
    """
    Analyze a patient transcript using the supervisor workflow.
    
    Fetches transcript data from webhook endpoint using mobile number,
    then analyzes it using the supervisor workflow.
    
    The supervisor will coordinate all clinical agents to generate a comprehensive report.
    Returns a structured JSON report matching the specified format.
    """
    mobile_number = req.mobile_number
    
    # Fetch transcript data from webhook endpoint
    webhook_url = f"http://localhost:3001/webhook/data/{mobile_number}"
    
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                webhook_url,
                headers={"accept": "application/json"}
            )
            response.raise_for_status()
            webhook_data = response.json()
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=f"Failed to fetch transcript data: {e.response.text}"
        )
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=503,
            detail=f"Failed to connect to webhook service: {str(e)}"
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Unexpected error fetching transcript: {str(e)}"
        )
    
    # Extract transcript, userid, and location from response
    if webhook_data.get("status") != "success":
        raise HTTPException(
            status_code=404,
            detail="Transcript data not found for the given mobile number"
        )
    
    data = webhook_data.get("data", {})
    transcript_data = data.get("transcript", {})
    transcript = transcript_data.get("full_text", "")
    
    if not transcript:
        raise HTTPException(
            status_code=404,
            detail="No transcript found in the response"
        )
    
    # Extract userid (phone number)
    userid = webhook_data.get("phone_number") or data.get("phone_number") or mobile_number
    
    # Extract location (check multiple possible locations in the response)
    location = (
        data.get("location") or 
        data.get("call_info", {}).get("location") or 
        ""
    )

    # Construct the user message for the supervisor
    user_message = f"""
Analyze this patient transcript in Hindi and provide a comprehensive medical report following the exact JSON structure.

Patient Transcript (Hindi):
{transcript}

IMPORTANT: 
- Coordinate all agents to extract detailed information
- Ensure report_formatting_agent receives the original transcript for input_summary
- Generate the final report in the exact JSON structure with all required fields
- Preserve Hindi text in symptoms, triage explanations, differential diagnosis, and patient recommendations
"""
    if location:
        user_message += f"\nPatient Location: {location}"

    try:
        # Invoke the supervisor workflow
        supervisor_app = get_supervisor_app()
        result = supervisor_app.invoke({
            "messages": [HumanMessage(content=user_message)]
        })

        # Extract the final message from the supervisor
        messages = result.get("messages", [])
        final_message = messages[-1] if messages else None
        
        if not final_message:
            raise HTTPException(
                status_code=500,
                detail="No response from supervisor workflow"
            )
        
        # Extract content from the final message
        content = final_message.content if hasattr(final_message, 'content') else str(final_message)
        
        # Try to extract JSON from the response (handle markdown code blocks if present)
        try:
            # Remove markdown code blocks if present
            json_match = re.search(r'```(?:json)?\s*(\{.*\})\s*```', content, re.DOTALL)
            if json_match:
                content = json_match.group(1)
            else:
                # Try to find JSON object directly
                json_match = re.search(r'\{.*\}', content, re.DOTALL)
                if json_match:
                    content = json_match.group(0)
            
            parsed_response = json.loads(content)
            
            # Ensure required fields are set
            _enrich_response(parsed_response, userid, transcript)
            
            # Save result to global dictionary with phone number as key
            ANALYZE_TRANSCRIPT_RESULTS[mobile_number] = parsed_response
            
            # Save to database
            try:
                from services.database_service import DatabaseService
                call_id = data.get("call_id") or data.get("stream_id")
                DatabaseService.save_analysis_result(mobile_number, call_id, parsed_response)
            except Exception as db_error:
                # Log but don't fail the request
                print(f"Warning: Failed to save analysis result to database: {db_error}")
            
            return parsed_response
            
        except (json.JSONDecodeError, AttributeError, KeyError) as e:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to parse supervisor response as JSON: {str(e)}. Response: {content[:500]}"
            )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Supervisor workflow failed: {str(e)}"
        )


def _enrich_response(response: Dict[str, Any], userid: str, transcript: str) -> None:
    """
    Enrich response with required metadata fields.
    
    Args:
        response: Response dictionary to enrich
        userid: User ID
        transcript: Original transcript text
    """
    # Ensure patient_id is set from userid
    if "patient_id" not in response or not response.get("patient_id"):
        response["patient_id"] = userid
    
    # Ensure pseudo_id is generated if not present
    if "pseudo_id" not in response or not response.get("pseudo_id"):
        pseudo_id = "anon_" + ''.join(random.choices(string.ascii_lowercase + string.digits, k=5))
        response["pseudo_id"] = pseudo_id
    
    # Ensure language is set
    response["language"] = settings.DEFAULT_LANGUAGE
    
    # Ensure consent_status is set
    if "consent_status" not in response:
        response["consent_status"] = settings.DEFAULT_CONSENT_STATUS
    
    # Ensure input_summary has transcript_excerpt
    if "input_summary" not in response:
        response["input_summary"] = {}
    
    if "transcript_excerpt" not in response["input_summary"]:
        # Extract key excerpt (first 200 characters or so)
        excerpt = transcript[:200] + "..." if len(transcript) > 200 else transcript
        response["input_summary"]["transcript_excerpt"] = excerpt
    
    if "call_date" not in response["input_summary"]:
        # Set current timestamp with IST timezone
        response["input_summary"]["call_date"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S+05:30")
    
    if "transcript_tokens" not in response["input_summary"]:
        # Approximate token count
        response["input_summary"]["transcript_tokens"] = len(transcript) // settings.TOKEN_CHAR_RATIO
    
    # Ensure report_meta is set
    if "report_meta" not in response:
        response["report_meta"] = {}
    
    if "created_at" not in response["report_meta"]:
        response["report_meta"]["created_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S+05:30")
    
    if "generated_by" not in response["report_meta"]:
        response["report_meta"]["generated_by"] = "supervisor-agent-v1.2"
    
    if "audit_log_id" not in response["report_meta"]:
        audit_id = "audit_" + ''.join(random.choices(string.ascii_lowercase + string.digits, k=5))
        response["report_meta"]["audit_log_id"] = audit_id


def format_patient_issues_for_prompt(result: Dict[str, Any]) -> str:
    """
    Format patient issues from analyze_transcript result for use in outbound call prompt.
    
    Args:
        result: The result dictionary from analyze_transcript
    
    Returns:
        Formatted string with patient issues in Hindi
    """
    issues = []
    
    # Extract symptoms
    symptoms = result.get('symptoms', [])
    if symptoms:
        symptom_list = []
        for symptom in symptoms:
            symptom_text = f"{symptom.get('name', '')}"
            if symptom.get('duration_days'):
                symptom_text += f" ({symptom.get('duration_days')} दिन से)"
            if symptom.get('severity'):
                symptom_text += f" - {symptom.get('severity')}"
            symptom_list.append(symptom_text)
        if symptom_list:
            issues.append(f"**लक्षण:** {', '.join(symptom_list)}")
    
    # Extract triage level and explanation
    triage = result.get('triage', {})
    if triage.get('level') and triage.get('explanation'):
        issues.append(f"**ट्रायज स्तर:** {triage.get('level')}")
        issues.append(f"**विवरण:** {triage.get('explanation')}")
    
    # Extract differential diagnosis
    diff_diagnosis = result.get('differential_diagnosis', [])
    if diff_diagnosis:
        diagnosis_list = []
        for diag in diff_diagnosis[:3]:  # Limit to top 3
            diag_text = diag.get('condition', '')
            if diag.get('confidence'):
                diag_text += f" (संभावना: {diag.get('confidence')})"
            diagnosis_list.append(diag_text)
        if diagnosis_list:
            issues.append(f"**संभावित निदान:** {', '.join(diagnosis_list)}")
    
    # Extract recommendations
    recommendations = result.get('recommendations', {})
    if recommendations.get('patient_recommendations'):
        rec_list = recommendations['patient_recommendations'][:3]  # Limit to top 3
        if rec_list:
            issues.append(f"**सुझाव:** {'; '.join(rec_list)}")
    
    if not issues:
        return ""
    
    return "\n".join(issues)


def _format_result_as_markdown(result: Dict[str, Any], phone_number: str) -> str:
    """
    Format the analyze_transcript result JSON as a readable Markdown document.
    
    Args:
        result: The result dictionary from analyze_transcript
        phone_number: Phone number for the report header
    
    Returns:
        Formatted Markdown string
    """
    md_lines = []
    
    # Header
    md_lines.append(f"# Clinical Report - Phone: {phone_number}")
    md_lines.append("")
    md_lines.append(f"**Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    md_lines.append("")
    
    # Patient Information
    md_lines.append("## Patient Information")
    md_lines.append("")
    md_lines.append(f"- **Patient ID:** {result.get('patient_id', 'N/A')}")
    md_lines.append(f"- **Pseudo ID:** {result.get('pseudo_id', 'N/A')}")
    md_lines.append(f"- **Language:** {result.get('language', 'N/A')}")
    md_lines.append(f"- **Consent Status:** {result.get('consent_status', 'N/A')}")
    md_lines.append("")
    
    # Input Summary
    input_summary = result.get('input_summary', {})
    if input_summary:
        md_lines.append("## Input Summary")
        md_lines.append("")
        if 'call_date' in input_summary:
            md_lines.append(f"- **Call Date:** {input_summary['call_date']}")
        if 'transcript_excerpt' in input_summary:
            md_lines.append(f"- **Transcript Excerpt:** {input_summary['transcript_excerpt']}")
        if 'transcript_tokens' in input_summary:
            md_lines.append(f"- **Transcript Tokens:** {input_summary['transcript_tokens']}")
        md_lines.append("")
    
    # Symptoms
    symptoms = result.get('symptoms', [])
    if symptoms:
        md_lines.append("## Symptoms")
        md_lines.append("")
        for i, symptom in enumerate(symptoms, 1):
            md_lines.append(f"### Symptom {i}")
            md_lines.append(f"- **Name:** {symptom.get('name', 'N/A')}")
            if symptom.get('duration_days') is not None:
                md_lines.append(f"- **Duration:** {symptom.get('duration_days')} days")
            if symptom.get('onset_description'):
                md_lines.append(f"- **Onset:** {symptom.get('onset_description')}")
            if symptom.get('severity'):
                md_lines.append(f"- **Severity:** {symptom.get('severity')}")
            if symptom.get('type'):
                md_lines.append(f"- **Type:** {symptom.get('type')}")
            if symptom.get('source'):
                md_lines.append(f"- **Source:** {symptom.get('source')}")
            md_lines.append("")
    
    # Past Medical History
    past_medical = result.get('past_medical_history', {})
    if past_medical:
        md_lines.append("## Past Medical History")
        md_lines.append("")
        reported = past_medical.get('reported_by_patient', {})
        if reported:
            md_lines.append("### Reported by Patient")
            md_lines.append(f"- **Diabetes:** {reported.get('diabetes', False)}")
            md_lines.append(f"- **Hypertension:** {reported.get('hypertension', False)}")
            if reported.get('medications'):
                md_lines.append(f"- **Medications:** {', '.join(reported['medications'])}")
            if reported.get('allergies'):
                md_lines.append(f"- **Allergies:** {', '.join(reported['allergies'])}")
            if reported.get('prior_infections'):
                md_lines.append(f"- **Prior Infections:** {', '.join(reported['prior_infections'])}")
        md_lines.append("")
    
    # Vitals
    vitals = result.get('vitals_reported', {})
    if vitals and any(vitals.values()):
        md_lines.append("## Vitals Reported")
        md_lines.append("")
        if vitals.get('temperature_f') is not None:
            md_lines.append(f"- **Temperature:** {vitals['temperature_f']}°F")
        if vitals.get('spo2_percent') is not None:
            md_lines.append(f"- **SpO2:** {vitals['spo2_percent']}%")
        if vitals.get('heart_rate') is not None:
            md_lines.append(f"- **Heart Rate:** {vitals['heart_rate']} bpm")
        md_lines.append("")
    
    # Risk Scores
    risk_scores = result.get('risk_scores', {})
    if risk_scores:
        md_lines.append("## Risk Scores")
        md_lines.append("")
        if risk_scores.get('sepsis_risk_score') is not None:
            md_lines.append(f"- **Sepsis Risk Score:** {risk_scores['sepsis_risk_score']}")
        if risk_scores.get('cardiac_flag') is not None:
            md_lines.append(f"- **Cardiac Flag:** {risk_scores['cardiac_flag']}")
        if risk_scores.get('dehydration_risk'):
            md_lines.append(f"- **Dehydration Risk:** {risk_scores['dehydration_risk']}")
        md_lines.append("")
    
    # Red Flags
    red_flags = result.get('red_flags', [])
    if red_flags:
        md_lines.append("## Red Flags")
        md_lines.append("")
        for flag in red_flags:
            md_lines.append(f"- {flag}")
        md_lines.append("")
    
    # Triage
    triage = result.get('triage', {})
    if triage:
        md_lines.append("## Triage Assessment")
        md_lines.append("")
        if triage.get('level'):
            md_lines.append(f"- **Level:** {triage['level']}")
        if triage.get('explanation'):
            md_lines.append(f"- **Explanation:** {triage['explanation']}")
        if triage.get('recommended_action_window'):
            md_lines.append(f"- **Recommended Action Window:** {triage['recommended_action_window']}")
        if triage.get('override_reason'):
            md_lines.append(f"- **Override Reason:** {triage['override_reason']}")
        md_lines.append("")
    
    # Differential Diagnosis
    diff_diagnosis = result.get('differential_diagnosis', [])
    if diff_diagnosis:
        md_lines.append("## Differential Diagnosis")
        md_lines.append("")
        for i, diagnosis in enumerate(diff_diagnosis, 1):
            md_lines.append(f"### {i}. {diagnosis.get('condition', 'N/A')}")
            if diagnosis.get('confidence') is not None:
                md_lines.append(f"- **Confidence:** {diagnosis['confidence']}")
            if diagnosis.get('rationale'):
                md_lines.append(f"- **Rationale:** {diagnosis['rationale']}")
            md_lines.append("")
    
    # Recommendations
    recommendations = result.get('recommendations', {})
    if recommendations:
        md_lines.append("## Recommendations")
        md_lines.append("")
        if recommendations.get('patient_recommendations'):
            md_lines.append("### Patient Recommendations")
            for rec in recommendations['patient_recommendations']:
                md_lines.append(f"- {rec}")
            md_lines.append("")
        if recommendations.get('provider_recommendations'):
            md_lines.append("### Provider Recommendations")
            for rec in recommendations['provider_recommendations']:
                md_lines.append(f"- {rec}")
            md_lines.append("")
        if recommendations.get('medications'):
            md_lines.append("### Medications")
            for med in recommendations['medications']:
                md_lines.append(f"- {med}")
            md_lines.append("")
        if recommendations.get('follow_up'):
            md_lines.append("### Follow-up")
            md_lines.append(f"- {recommendations['follow_up']}")
            md_lines.append("")
    
    # Report Metadata
    report_meta = result.get('report_meta', {})
    if report_meta:
        md_lines.append("## Report Metadata")
        md_lines.append("")
        if report_meta.get('created_at'):
            md_lines.append(f"- **Created At:** {report_meta['created_at']}")
        if report_meta.get('generated_by'):
            md_lines.append(f"- **Generated By:** {report_meta['generated_by']}")
        if report_meta.get('audit_log_id'):
            md_lines.append(f"- **Audit Log ID:** {report_meta['audit_log_id']}")
        md_lines.append("")
    
    return "\n".join(md_lines)


@router.post("/export_report")
async def export_report(req: MobileNumberRequest) -> Dict[str, Any]:
    """
    Export analyze_transcript result as a JSON file.
    
    Fetches the result from ANALYZE_TRANSCRIPT_RESULTS dictionary,
    formats it as JSON, and saves it to the results folder and database.
    
    Returns:
        Dictionary with success status, file path, and message
    """
    phone_number = req.mobile_number
    
    # Check if result exists in global dictionary
    if phone_number not in ANALYZE_TRANSCRIPT_RESULTS:
        raise HTTPException(
            status_code=404,
            detail=f"No analysis result found for phone number: {phone_number}"
        )
    
    result = ANALYZE_TRANSCRIPT_RESULTS[phone_number]
    
    try:
        # Format result as JSON
        json_content = json.dumps(result, indent=2, ensure_ascii=False)
        
        # Generate filename with timestamp
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{phone_number}_{timestamp}.json"
        file_path = RESULTS_FOLDER / filename
        
        # Save to file
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(json_content)
        
        # Save to database with JSON content
        try:
            from services.database_service import DatabaseService
            DatabaseService.save_report(phone_number, filename, str(file_path), json_content)
        except Exception as db_error:
            # Log error but don't fail the request
            print(f"Warning: Failed to save report to database: {db_error}")
        
        return {
            "success": True,
            "message": f"Report exported successfully for phone number: {phone_number}",
            "file_path": str(file_path),
            "filename": filename,
            "phone_number": phone_number
        }
        
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to export report: {str(e)}"
        )


@router.post("/upload_pdf", response_model=PDFUploadResponse)
async def upload_pdf(
    file: UploadFile = File(...),
    source: str = Form(default="uploaded_pdf"),
    chunk_size: int = Form(default=None),
    overlap: int = Form(default=None)
) -> PDFUploadResponse:
    """
    Upload a PDF file for RAG (Retrieval Augmented Generation).
    
    The PDF will be processed, chunked, embedded, and stored in LanceDB.
    
    Parameters:
    - file: PDF file to upload
    - source: Source identifier for the document (default: "uploaded_pdf")
    - chunk_size: Number of words per chunk (default: from settings)
    - overlap: Number of overlapping words between chunks (default: from settings)
    
    Returns:
    - success: Whether the upload was successful
    - message: Status message
    - document_id: Unique identifier for the document
    - chunks_added: Number of chunks added to the database
    """
    # Validate file type
    if not file.filename.endswith('.pdf'):
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are supported"
        )
    
    try:
        # Read PDF file
        pdf_bytes = await file.read()
        
        # Extract text from PDF
        text = pdf_service.extract_text_from_pdf(pdf_bytes)
        
        if not text or len(text.strip()) < settings.MIN_PDF_TEXT_LENGTH:
            raise HTTPException(
                status_code=400,
                detail="PDF appears to be empty or contains no extractable text"
            )
        
        # Chunk the text
        chunks = pdf_service.chunk_text(
            text, 
            chunk_size=chunk_size or settings.DEFAULT_CHUNK_SIZE,
            overlap=overlap or settings.DEFAULT_CHUNK_OVERLAP
        )
        
        if not chunks:
            raise HTTPException(
                status_code=400,
                detail="Failed to create text chunks from PDF"
            )
        
        # Create embeddings and prepare data
        data = pdf_service.create_embeddings_for_chunks(chunks, source=source)
        
        # Store in LanceDB
        chunks_added = lancedb_service.store_embeddings(data)
        
        # Generate document ID
        document_id = str(uuid.uuid4())
        
        return PDFUploadResponse(
            success=True,
            message=f"Successfully processed PDF: {file.filename}. Added {chunks_added} chunks to RAG database.",
            document_id=document_id,
            chunks_added=chunks_added
        )
        
    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to process PDF: {str(e)}"
        )

